# Phase 0：技术调研与架构设计报告（Apache Superset 6.x + dbt MCP-First BI 平台）

> **项目代号**：Octopus  
> **架构定位**：基于 Apache Superset 6.1+ 原生引擎与 dbt 数仓元数据的 **MCP-First** 企业 BI 治理与 AI 辅助看板平台  
> **关联内部文档**：领域词汇表 `GLOSSARY.md`、架构决策记录 `docs/adr/0001`–`0007`（默认本地忽略）

---

## 0. 核心架构共识摘要（已确认决策）

在进入细节前，先明确经多轮架构评审锁定的 7 项核心原则：

1. **Superset 6.x 全新部署 + 渐进式外挂（ADR-0001）**：锁定 Apache Superset 6.1+ 稳定线，直接复用内置 FastMCP 服务（`superset/mcp_service`）、原生 Explore/Dashboard 编辑器与 RBAC/RLS；MVP 阶段业务人员直接复用 Superset 原生看板界面，Phase 5 再按需用 Embedded SDK 封装定制门户；**不 Fork Superset**。
2. **MCP-First，去重型内置 AI 聊天工作台（ADR-0004）**：不在 Octopus 系统内硬套重型 LLM 聊天界面、API Key 托管与对话状态机。BI 管理员在常用 MCP 客户端（Cursor / Claude Desktop / 企业通用 Agent）中同时挂载 **Superset 原生 MCP Server** 与 **Octopus dbt & Governance MCP Server（远程 Streamable HTTP）** 完成自然语言搭建与迭代。
3. **Superset 原生对象为唯一运行时真相（ADR-0002）**：Chart `params` 与 Dashboard `position_json`/`json_metadata` 以 Superset 为准，确保 AI 迭代与人工拖拽/样式微调双向兼容；Octopus 数据库仅存 dbt 元数据、映射、发布版本快照与审计日志。
4. **每用户身份透传，零共享超级账号（ADR-0003）**：所有 REST API / MCP 调用均携带当前管理员的个人 Superset API Key / JWT（生产对接企业 OIDC/SSO），严格继承 Superset RBAC 与 RLS。
5. **dbt 不可变元数据快照与权威合并（ADR-0005）**：每次同步写入不可变 **Metadata Snapshot**，校验通过后原子切换活跃指针；多源合并按 `catalog.json > manifest.json > schema.yml`（物理结构）与 `manifest.json > schema.yml`（血缘与编译目标）分层仲裁。
6. **受控单向回写 Superset 字段中文描述（ADR-0006）**：建立 `Data Model ↔ Physical Dataset` 1:1 映射后，受控回写模型 `description` 与字段中文 `verbose_name`/`description`（跳过人工锁定字段，绝不改 SQL/表结构）。
7. **模块化单体后端 + 独立 PostgreSQL（ADR-0007）**：Octopus 后端以单个 Python/FastAPI 模块化单体交付，独享 PostgreSQL 存储（与 Superset 元数据库物理隔离），前端为轻量 React + TypeScript + Ant Design 治理与数仓控制台。

---

## 1. Superset 现有能力与本项目需求的功能对照表

| 需求模块 | 具体能力 | Superset 6.1+ 原生支持 | 复用策略 | 需自研 / 扩展补齐 |
| --- | --- | --- | --- | --- |
| **数据源与 SQL** | MySQL / PostgreSQL / ClickHouse 连接、SQL Lab、查询超时与行数限制 | **原生完整支持**（ClickHouse 使用官方 `clickhouse-connect` 驱动） | **直接复用** | 仅补充只读账号规范校验与发布前 SQL 探活 |
| **Dataset 管理** | Physical Dataset、Virtual Dataset、字段类型、计算列与指标 | **原生完整支持** | **直接复用** | 自研 dbt `Data Model` 与 `Physical Dataset` 1:1 映射、**Ad-hoc Dataset** SQL 血缘解析与非标准口径标记、受控中文描述回写 |
| **图表可视化** | 折线/柱状/堆叠/面积/饼/环形/散点/双 Y 轴/漏斗/指标卡/表格/热力图 | **原生 ECharts Plugins 覆盖全部 12 类** | **直接复用** | 严禁 AI 生成任意 JS；仅通过 Superset 原生图表类型与 `form_data` 参数创建 |
| **人工可视化编辑** | Explore 改图、Dashboard 拖拽网格布局、原生筛选器（Native Filters） | **原生完整支持** | **直接复用** | 不重复造图表与画布编辑器；保证 AI 增量更新前读取 Superset 最新配置 |
| **AI 辅助建图/建看板** | 查数、建 Dataset、预览/生成/修改图表、组合 Dashboard、配置筛选器 | **原生 `superset/mcp_service` 覆盖主链路** | **直接复用 Superset MCP** | 自研 **Octopus dbt & Governance MCP Server** 补齐数仓业务语义、分层复用引导、血缘追溯与发布体检 |
| **dbt 数仓元数据与血缘** | Git/ZIP 导入、YAML/manifest/catalog 解析、自定义分层、主题、上下游 DAG | **无原生支持** | — | **核心自研模块**（`dbt_connector` + `metadata_catalog` + 数仓浏览器 UI） |
| **看板生命周期治理** | 草稿/发布/下线三态、发布前体检、版本历史、原子回滚、**Metadata Drift** 告警 | 原生仅支持 `published: true/false` 布尔值，无版本回滚与 dbt 体检 | **基于原生 `published` 与 REST API 增强** | **核心自研模块**（`governance`：`Draft/Published/Offline`、`Dashboard Release`、`Pre-publish Check`、仅告警不自动下线的漂移监控） |
| **权限与隔离** | 用户、RBAC、RLS 行级权限、字段/数据集权限、看板授权、导出控制 | **原生完整支持**（后端强控制） | **直接复用** | MVP 制定标准三角色模板（Super Admin / BI Admin / Business Viewer）；AI/MCP 全程每用户身份透传 |
| **业务人员门户** | 查看已授权已发布看板、筛选、明细、放大、授权导出、收藏/搜索 | **原生 Dashboard 列表与看板页已具备核心能力** | **MVP 直接复用原生 UI + 严格 RBAC 角色** | Phase 5 再按需通过 Superset Embedded SDK（`/api/v1/security/guest_token/`）封装定制化企业门户 |
| **操作审计** | Superset 原生操作日志 (`logs` 表) | 原生覆盖 Superset 内部事件 | 复用 + 补充 | Octopus 侧单独记录 dbt 同步记录、Dataset 映射变更、MCP 工具调用与看板发布/回滚审计 |

---

## 2. Superset MCP Server 能力评估与自研边界

基于 Apache Superset 6.1+ 源码目录 `superset/mcp_service/`（基于 FastMCP，以独立进程运行，通过 `docker compose --profile mcp` 启动，直接复用 Superset 内部 DAO/Command 与 `@mcp_auth_hook`）：

### 2.1 Superset 原生 MCP 已覆盖能力

| 类别 | 已验证工具（以实际部署的 6.1+ 镜像为准，Phase 1/2 需拉列表实测） | 核心特性与约束 |
| --- | --- | --- |
| **元数据发现** | `list_databases`, `list_datasets`, `get_dataset_info`, `list_charts`, `list_dashboards`, `get_dashboard_info`, `get_instance_info`, `health_check` | 统一 1-based 分页（`page`, `page_size`），由独立 `MCP_METADATA_TOOL_WORKERS` 线程池服务，不与重查询互相阻塞 |
| **SQL 与数据集查询** | `execute_sql`, `save_sql_query`, `query_dataset`, `create_virtual_dataset`（及物理数据集工具视小版本核验） | 强制走 Superset RBAC 与 RLS；重查询受 `MCP_TOOL_WORKERS` 并发限流；错误中间件自动脱敏连接串 |
| **图表生成与迭代** | `generate_chart`, `update_chart`, `get_chart_data`, `get_chart_sql`, `get_chart_preview` | **Preview-first 机制**：`generate_chart` 默认 `save_chart=False`，先预览再持久化，避免垃圾图表污染库 |
| **看板编排与筛选** | `generate_dashboard`, `add_chart_to_existing_dashboard`, `update_dashboard`, `apply_dashboard_filters` | 自动尊重 `managed_externally: true` 保护标记；支持调整标题、布局与原生筛选器 |
| **安全与治理辅助** | `list_rls_filters` | 生产模式强制 JWT / User API Key（`Authorization: Bearer ...`），支持细粒度 Scope（如 `superset:chart:write`），内置默认 25K Token 响应预算拦截 |

### 2.2 Superset MCP 无法完成、必须由 Octopus 自研的能力

1. **企业 dbt 语义检索与分层引导**：Superset MCP 不认识 dbt 的 `Warehouse Layer`（ODS/DWD/DWS/ADS）、中文业务描述、测试规则、业务主题与上下游数仓血缘。
2. **`Data Model ↔ Superset Dataset` 映射解析与歧义裁决**：将中文业务诉求精准落到已验证的 `Physical Dataset ID`，避免 AI 重复创建临时 SQL 或误查 ODS。
3. **跨看板/跨图表血缘追溯**：包含对 **Ad-hoc Dataset**（自定义 SQL）的 `sqlglot` AST 表级引用提取。
4. **看板发布前体检（Pre-publish Check）与版本快照回滚（Dashboard Release）**：Superset MCP 不管理 `Offline` 语义、不校验 dbt 字段漂移、不保留可回滚的发布版本包。
5. **批量元数据同步与回写**：Git/ZIP 解析、不可变快照切换、将 dbt 中文描述回写到 Superset Dataset 字段。
6. **精确复杂网格布局微调兜底**：当复杂多行多列布局超出 MCP `generate_dashboard` 模板能力时，管理员可直接在 Superset 原生拖拽编辑器调整，或由 Octopus REST 桥接层读写 `position_json`。

---

## 3. REST API 与 MCP 的职责划分建议

遵循 **「AI 交互走 MCP，系统同步与确定性治理走 REST API」** 的清晰边界：

| 维度 | Superset MCP Server | Octopus dbt & Governance MCP Server | Superset REST API v1 (`/api/v1/*`) |
| --- | --- | --- | --- |
| **调用方** | BI 管理员的外部 MCP 客户端（Cursor / Claude / Agent） | BI 管理员的外部 MCP 客户端 | Octopus FastAPI 后端 (`superset_bridge` / `governance`) |
| **传输与鉴权** | Streamable HTTP + 管理员个人 Superset API Key / JWT | Streamable HTTP + 个人 Bearer Token（映射到 Superset 身份） | HTTPS + 透传当前用户 Bearer JWT |
| **核心职责** | 1. 探索 Dataset 结构与查询探查<br>2. 执行只读 SQL (`execute_sql`)<br>3. 预览/创建/增量更新图表 (`generate_chart`, `update_chart`)<br>4. 组合/更新看板与筛选器 (`generate_dashboard`, `update_dashboard`) | 1. 检索 dbt 模型/字段/业务主题/分层 (`search_dbt_models`)<br>2. 读取模型详情、中文注释与测试 (`get_model_detail`)<br>3. 查询上下游血缘 (`get_model_lineage`)<br>4. 反查已绑定的 Superset Dataset (`resolve_superset_dataset`)<br>5. 触发看板发布前体检 (`run_prepublish_check`)<br>6. 登记 Ad-hoc 口径备注 (`annotate_dataset_lineage`) | 1. 拉取全量 Database/Dataset 列表供自动映射 (`GET /api/v1/database/`, `GET /api/v1/dataset/`)<br>2. 按需创建 Physical Dataset (`POST /api/v1/dataset/`)<br>3. 受控回写模型/字段中文描述 (`PUT /api/v1/dataset/{id}`)<br>4. 抓取/还原 Dashboard 与 Charts 发布快照 (`GET/PUT /api/v1/dashboard/{id}`, `GET/PUT /api/v1/chart/{id}`, `POST /api/v1/chart/data`)<br>5. 切换发布状态与巡检状态 (`PUT /api/v1/dashboard/{id}` `published`)<br>6. Phase 5 签发嵌入式访客令牌 (`POST /api/v1/security/guest_token/`) |
| **明确不做** | 不存 dbt 元数据、不做发布版本管理 | 不直接代理执行数仓 SQL、不直接创建/覆盖 Superset 图表（避免职责重叠） | 不直接暴露给 LLM 自行拼装复杂 OpenAPI 参数 |

---

## 4. dbt YAML、`manifest.json`、`catalog.json` 与 `run_results.json` 解析方案

### 4.1 四类文件的角色定位与版本规范

| 文件 | dbt 官方 Schema | 权威信息 | 局限性 |
| --- | --- | --- | --- |
| **`manifest.json`** | `v12`（兼容 v10–v12） | 编译后完整的 `nodes`、`sources`、`metrics`、`exposures`、`groups`、`parent_map`/`child_map`、`database/schema/alias`、`config`、`tags`、`meta`、`compiled_code` | 不一定包含真实库表物理列类型（未在 YAML 声明的列缺失） |
| **`catalog.json`** | `v1` | 来自数仓 `information_schema` / 系统表的**真实物理表/视图结构**：`columns[].name`、`type`、`index`、`comment` 及 `stats`（行数/字节数） | 不含血缘、不含业务描述（除非数仓开启 `persist_docs`）、需执行过 `dbt docs generate` |
| **`schema.yml` / `dbt_project.yml`** | dbt YAML v2 | 人工编写的最新模型/字段中文 `description`、`tests`（`unique`, `not_null`, `accepted_values`, `relationships`）、`tags`、`meta`、`sources` | 静态文件无法展开 Jinja 宏、自定义 `generate_schema_name` 或动态 `alias` |
| **`run_results.json`** | `v6`（可选） | 最近一次执行状态（`success`/`error`/`fail`/`warn`）、耗时、失败测试数 | 仅反映最近一次运行状态，不含结构定义 |

### 4.2 统一合并流水线与冲突仲裁规则（ADR-0005）

```mermaid
flowchart LR
    A["输入源: Git / ZIP / 单文件"] --> B["安全校验层: 体积/扩展名/Zip-Slip/safe_load"]
    B --> C1["Manifest 解析器 (v10-v12)"]
    B --> C2["Catalog 解析器 (v1)"]
    B --> C3["YAML + SQL ref() 兜底解析器"]
    B --> C4["RunResults 解析器 (v6, 可选)"]
    C1 --> D["统一标准化合并引擎"]
    C2 --> D
    C3 --> D
    C4 --> D
    D --> E["规则引擎: Warehouse Layer + Business Domain 分类"]
    E --> F["写入不可变 Metadata Snapshot"]
    F --> G{"校验通过?"}
    G -- "是" --> H["原子切换 active_snapshot_id + 触发 Drift 检测"]
    G -- "否" --> I["保留旧快照 + 记录 parse_errors 供排查"]
```

**字段级合并优先级**：
1. **表/列物理存在性与真实数据类型**：`catalog.json` > `manifest.json` > `schema.yml`。仅存在于 `catalog.json` 但未在 YAML 写文档的列会补齐入库，并标记 `doc_coverage = missing`，直接驱动文档覆盖率统计。
2. **血缘 DAG（`upstream`/`downstream`）与目标库表坐标（`database/schema/alias`）**：`manifest.json`（直接读取 `parent_map` / `child_map` 与 `depends_on.nodes`）> `schema.yml` + 轻量 `sqlglot`/正则 `ref()`/`source()` 静态提取（仅当用户未上传 `manifest.json` 时的降级路径，并在页面标示 `lineage_confidence = heuristic`）。
3. **业务描述、`tags`、`meta`、`tests`**：以 `manifest.json` 为主，如本次单独上传了更新的 `schema.yml` 则以最新导入源覆盖对应文本，并在列/模型级记录 `source_origin` 与 `synced_at`。
4. **测试语义提取**：从 `manifest.json` 的 `test.*` 节点（或 YAML `data_tests`/`tests`）自动推导出字段的 `is_primary_key_like`（同时具备 `unique` + `not_null`）与 `is_nullable`（存在 `not_null` 则为 `false`）。

---

## 5. Git、SSH/服务器目录、文件导入三种 dbt 接入方案对比

所有接入方式在完成文件拉取后，统一产出一个只读临时目录并交给**同一套解析入库管线**（`dbt_connector.pipeline`）：

| 对比维度 | 方式 A：Git 仓库只读接入 | 方式 B：服务器目录 / SSH 只读接入 | 方式 C：Web 文件 / ZIP 导入 |
| --- | --- | --- | --- |
| **实现机制** | 只读 Deploy Key / PAT（加密存储）+ `git clone --depth 1 --branch <branch>` 或增量 `git fetch`，记录 `commit_hash` | 优先只读卷挂载（Docker/K8s RO Volume）；若走 SFTP/SSH，仅允许 SFTP 协议白名单路径拉取，**禁用任意 Shell 执行** | 前端上传单文件或 ZIP 包，服务端解压前逐项校验相对路径防 Zip Slip、限制解压总大小与文件数 |
| **主要优点** | 版本可追溯（精准 Commit Hash）、支持定时增量对比、天然只读、最贴合研发流程 | 可直接读取公司调度机 `target/manifest.json` 与 `catalog.json`（Git 通常不提交 `target/`） | 零网络/密钥配置，5 分钟完成 POC 验证，适合跨网段或强隔离环境 |
| **主要缺点** | 多数团队 `.gitignore` 排除了 `target/manifest.json`，纯拉 Git 可能缺少编译产物（需配合 CI 归档或 Webhook 上传） | 跨机房网络与安全审批成本高，配置不当有目录越权风险 | 依赖人工或 CI 脚本定期推送，易出现文档滞后 |
| **安全控制重点** | 仅申请 Read-Only Token，严禁 `git push`；Token 密文存储且永不进日志/MCP | 严格 chroot / 白名单前缀校验，禁止 `ssh exec` 任意命令 | 文件后缀白名单（`.yml/.yaml/.json/.sql/.md/.zip`）、防 YAML bomb 与 ZIP bomb |
| **落地节奏建议** | **Phase 1 交付**（拉取源码与 YAML，或读取指定产物分支） | **Phase 6 生产阶段按需交付**（更推荐由公司 dbt CI/CD 跑完后直接调用 Octopus Upload API 推送 `manifest.json` + `catalog.json`，比 SSH 拉取更安全） | **Phase 1 优先交付**（最快跑通 MVP 闭环，同时复用同一接口供 CI/CD 自动推送） |

> **工程建议**：强烈推荐为「方式 C（文件/ZIP 导入）」同时提供一个带 Token 鉴权的 **CI Push Webhook API**（`POST /api/v1/dbt/projects/{id}/artifacts/upload`）。这样公司 dbt 调度任务（Airflow / DolphinScheduler / GitLab CI）每次 `dbt build && dbt docs generate` 后直接 `curl` 推送 `manifest.json` + `catalog.json` + `run_results.json`，既避开 SSH 安全风险，又能拿到最新编译产物。

---

## 6. dbt 数仓分层、模型、字段和血缘的数据结构设计

Octopus 使用独立 PostgreSQL 存储，核心表按「不可变快照 + 规则配置 + 映射治理」分层设计：

### 6.1 核心实体关系（ER 图）

```mermaid
erDiagram
    dbt_projects ||--o{ dbt_snapshots : "owns"
    dbt_projects ||--o{ dbt_layer_rules : "configures"
    dbt_projects ||--o{ dbt_domain_rules : "configures"
    dbt_snapshots ||--o{ dbt_models : "contains"
    dbt_snapshots ||--o{ dbt_sources : "contains"
    dbt_snapshots ||--o{ dbt_lineage_edges : "contains"
    dbt_models ||--o{ dbt_columns : "has"
    dbt_models ||--o| dataset_mappings : "maps 1:1 to Physical Dataset"
    dashboard_governance ||--o{ dashboard_releases : "versions"
    dashboard_governance ||--o{ dashboard_model_refs : "traces"
```

### 6.2 关键表结构要点（PostgreSQL）

1. **`dbt_projects`**：项目配置
   - `id`, `name`, `adapter_type`（`clickhouse` / `mysql` / `postgres`）, `superset_database_id`（绑定的目标 Superset 数据库连接 ID）, `connector_type`（`git` / `upload` / `local_ro`）, `connector_config_encrypted`（Fernet/KMS 加密的 Git URL/分支/子目录/只读 Token）, `active_snapshot_id`, `sync_cron`, `created_at`
2. **`dbt_snapshots`**：不可变元数据快照（**Metadata Snapshot**）
   - `id`, `project_id`, `trigger_type`（`manual_upload` / `ci_push` / `git_sync`）, `git_commit_hash`, `dbt_version`, `manifest_schema_version`, `has_manifest`, `has_catalog`, `has_run_results`, `status`（`parsing` / `ready` / `failed`）, `stats_json`（模型数、字段数、各分层计数、文档覆盖率）, `parse_errors_json`, `created_by`, `created_at`
3. **`dbt_layer_rules`** / **`dbt_domain_rules`**：可配置分层与业务主题规则链
   - `id`, `project_id`, `name`（如 `ADS` / `DWS` / `DWD` / `ODS`）, `description`, `match_type`（`manual_override` / `meta_key` / `tag` / `path_regex` / `name_regex`）, `match_pattern`, `rule_order`（匹配优先级）, `reuse_priority`（AI 推荐权重，如 ADS=100, DWS=80, DWD=50, ODS=10）
4. **`dbt_models`**：数仓模型（**Data Model**）
   - `id`, `snapshot_id`, `unique_id`（如 `model.warehouse.dws_warehouse_product_turnover_days_rolling30d_di`）, `name`, `database_name`, `schema_name`, `alias`, `relation_fqn`（按方言归一化的标准库表键）, `materialized`, `warehouse_layer`, `reuse_priority`, `business_domain`, `description`, `original_file_path`, `tags_json`, `meta_json`, `last_run_status`, `last_run_at`, `source_origin`, `search_tsv`（PostgreSQL 全文检索索引列 + `pg_trgm` 索引支持中文子串/模糊检索）
5. **`dbt_columns`**：字段元数据
   - `id`, `model_id`, `name`, `ordinal_position`, `data_type`（优先 `catalog.json`）, `description`, `tests_json`, `tags_json`, `meta_json`, `is_pk_like`, `is_nullable`, `is_sensitive`（标记敏感字段，供安全策略校验）, `source_origin`
6. **`dbt_sources`**：Source 定义
   - `id`, `snapshot_id`, `unique_id`, `source_name`, `table_name`, `database_name`, `schema_name`, `description`, `freshness_json`, `columns_json`
7. **`dbt_lineage_edges`**：有向血缘边（支持递归 CTE 查询任意深度的上下游）
   - `snapshot_id`, `upstream_unique_id`, `downstream_unique_id`, `edge_type`（`ref` / `source` / `exposure` / `metric`）, `confidence`（`manifest_exact` / `sql_heuristic`）
   - 索引：`(snapshot_id, upstream_unique_id)` 与 `(snapshot_id, downstream_unique_id)`，配合 PostgreSQL `WITH RECURSIVE` 毫秒级查询 N 跳上下游血缘，无需额外引入图数据库。

> **中文检索优化说明**：PostgreSQL 默认 `simple` 分词对中文连续词效果有限，第一阶段启用标准扩展 **`pg_trgm`（三元组 GIN 索引）** + 结构化字段过滤（`warehouse_layer`, `business_domain`, `tags`）即可高质量覆盖中文业务词（如「库存周转」「仓库金额」）与英文标识符检索，无需引入向量库或复杂 RAG。

---

## 7. dbt `Data Model` 与 Superset Dataset 的映射方案

### 7.1 方言归一化规则（重点解决 ClickHouse vs PostgreSQL 差异）

| 数据库方言 | dbt `manifest.json` 坐标 | Superset Dataset 坐标 | 归一化匹配键 (`relation_fqn`) |
| --- | --- | --- | --- |
| **ClickHouse** (`dbt-clickhouse` + `clickhouse-connect`) | `database`: 空或默认上下文；`schema`: **ClickHouse 数据库名**；`alias`: 表名 | `database_id`: 对应 CH 连接；`schema`: **ClickHouse 数据库名**；`table_name`: 表名 | `lower(schema) + "." + lower(alias)` |
| **MySQL** | `schema`: MySQL 数据库名；`alias`: 表名 | `database_id`: 对应 MySQL 连接；`schema`: MySQL 数据库名；`table_name`: 表名 | `lower(schema) + "." + lower(alias)` |
| **PostgreSQL** | `database`: DB 名；`schema`: Schema 名；`alias`: 表名 | `database_id`: 对应 PG 连接；`schema`: Schema 名；`table_name`: 表名 | `lower(schema) + "." + lower(alias)`（且校验 Superset 连接目标 DB 一致） |

### 7.2 映射状态机与歧义处理

- **1:1 正式绑定（`Physical Dataset`）**：
  - 自动匹配仅在「所属 `superset_database_id` 唯一 + `relation_fqn` 精确唯一命中 + 非虚拟数据集（`sql IS NULL`）」时自动置为 `auto_matched`（`confidence = 1.0`）。
  - 若出现同名多匹配、大小写/前缀歧义，或 Superset 中尚无对应 Dataset，绝不强制自动绑定，而是进入 **`pending_review` / `ambiguous` / `unmatched` 待处理列表**，供管理员一键「确认绑定」或「按 dbt 模型一键在 Superset 创建 Physical Dataset」。
- **临时自定义 SQL（`Ad-hoc Dataset`）**：
  - 当 AI 或管理员创建了 Superset Virtual Dataset（`sql IS NOT NULL`）时，不占用 1:1 正式映射槽位；Octopus 使用 `sqlglot` 解析其 SQL 引用的上游表，反查 `dbt_models.relation_fqn` 写入 `dashboard_model_refs`（标记 `ref_type = adhoc_sql_ref`），并在治理面板显式提示「非标准口径 / 临时计算」。
- **受控中文描述回写（ADR-0006）**：
  - 映射确认后，管理员可一键或自动同步触发 `PUT /api/v1/dataset/{id}`：
    - 仅更新 Dataset `description` 与列级 `verbose_name` / `description`；
    - 通过本地 `locked_columns_json` 记录管理员在 Superset/Octopus 手动锁定过的列，回写时严格跳过，绝不覆盖人工精细化文案；
    - 绝不修改 `sql`、`table_name`、`schema` 或物理类型。

---

## 8. AI 如何结合 dbt 元数据检索和生成图表（MCP-First 标准工作流）

在 **MCP-First 双 MCP Server** 架构下，BI 管理员在 MCP 客户端（配置好团队统一的 **System Prompt / Skill 规范**）输入业务需求后的标准执行链路如下：

```mermaid
sequenceDiagram
    actor Admin as BI 管理员
    participant Client as MCP 客户端 (Cursor / Claude / Agent)
    participant OctMCP as Octopus dbt & Governance MCP
    participant SupMCP as Superset 原生 MCP Server
    participant SupUI as Superset 原生编辑器

    Admin->>Client: "帮我做一个仓库库存周转分析看板"
    Client->>OctMCP: 1. search_dbt_models(query="仓库 库存 周转")
    OctMCP-->>Client: 按 reuse_priority 排序返回 DWS/ADS 模型 + 不可信数据边界声明
    Client->>OctMCP: 2. get_model_detail(unique_id) + get_model_lineage(unique_id)
    OctMCP-->>Client: 返回字段中文描述、真实类型、测试规则与上下游血缘
    Client->>OctMCP: 3. resolve_superset_dataset(unique_id)
    OctMCP-->>Client: 返回已映射 Physical Dataset ID (或提示缺失指标)
    Note over Client: 若指标缺失，先向管理员澄清，禁止自行编造口径或私自拼 ODS
    Client->>SupMCP: 4. get_dataset_info / query_dataset (仅查元数据与聚合统计，默认不暴露明细行)
    Client->>SupMCP: 5. generate_chart(save_chart=False) 预览校验 -> 确认后 save_chart=True
    Client->>SupMCP: 6. generate_dashboard(title, chart_ids) + update_dashboard / apply_dashboard_filters
    SupMCP-->>Client: 返回草稿 Dashboard 链接
    Admin->>SupUI: 7. 可视化拖拽微调布局 / 样式（Superset 为唯一真相）
    Client->>OctMCP: 8. run_prepublish_check(dashboard_id)
    OctMCP-->>Client: 输出 6 项体检报告，管理员在 Octopus 控制台确认发布
```

### 8.1 Octopus dbt & Governance MCP Server 工具清单

所有工具通过 Streamable HTTP 暴露，强制校验管理员 Bearer Token、写入 `audit_logs`、并在出站层包裹 Prompt Injection 隔离提示与凭据正则脱敏：

1. **`search_dbt_models(query, layer?, business_domain?, limit=10)`**：混合 `pg_trgm` 与关键词检索模型名/描述/字段中文描述，默认按 `reuse_priority DESC, relevance DESC` 排序，优先返回 ADS/DWS 层模型。
2. **`get_model_detail(unique_id)`**：返回模型分层、中文描述、全部字段（名称、真实类型、中文含义、PK/可空性、测试规则）、文档覆盖率与最近运行状态。
3. **`get_model_lineage(unique_id, direction="both", depth=2)`**：返回上下游依赖模型与 Source 节点图。
4. **`list_warehouse_layers(project_id?)` / `list_business_domains(project_id?)`**：让 AI 快速掌握数仓整体分层结构与复用优先级。
5. **`resolve_superset_dataset(unique_id)`**：返回该 `Data Model` 对应的 `superset_dataset_id`、映射状态、字段漂移状态；若未绑定则明确提示管理员先在控制台创建/绑定。
6. **`run_prepublish_check(dashboard_id)`**：以当前用户身份检查指定看板的 6 项发布前置条件，返回结构化体检清单（供 AI 在对话里直接帮管理员排错）。
7. **`annotate_dataset_lineage(superset_dataset_id, note)`**：可选工具，允许 AI 为新建的 **Ad-hoc Dataset** 记录口径说明与参考模型备注。

### 8.2 防幻觉与合规护栏（固化在团队 MCP Skill / Prompt 模板中）

- **复用优先硬规则**：优先检索 `reuse_priority >= 80`（ADS/DWS）模型；如需求指标在现有模型中缺失，必须明确列举缺失字段向管理员确认，**禁止绕过分层直接 JOIN ODS 底层表并伪装成正式口径**。
- **增量修改保护（ADR-0002）**：修改已有图表或看板前，AI 必须先调用 `get_chart_info` / `get_dashboard_info` 读取 Superset 最新状态，再做局部更新，不得覆盖管理员人工样式与布局。
- **数据隐私护栏**：默认仅使用 Schema、dbt 中文文档与聚合统计（计数/极值/基数）做图表设计；避免在公网 LLM 对话中拉取大批量业务明细行。
- **不可信文本隔离**：Octopus MCP 返回的每一段 dbt `description` 均置于明确的数据封装字段，并附注 `untrusted_metadata_notice`，防止 YAML 中混入的异常文本被当作指令执行。

---

## 9. Octopus 平台总体架构设计（原 AI Studio 演进为 MCP-First 治理与元数据平台）

```mermaid
flowchart TB
    subgraph Users["企业用户"]
        SA["超级管理员"]
        BA["BI 管理员"]
        BV["普通业务人员"]
    end

    subgraph AI["AI 辅助搭建入口 (MCP-First)"]
        MCPClient["外部 MCP 客户端 (Cursor / Claude / 企业 Agent)"]
    end

    subgraph Octopus["Octopus 平台 (模块化单体 + 轻量管理台)"]
        Console["React + TS + AntD 治理与数仓控制台"]
        subgraph FastAPI["Octopus FastAPI Backend"]
            M1["dbt_connector (Git/ZIP/CI Push 解析)"]
            M2["metadata_catalog (快照/分层/血缘/检索)"]
            M3["superset_bridge (映射/描述回写/REST 客户端)"]
            M4["governance (发布体检/版本回滚/漂移巡检/审计)"]
            M5["mcp_server (Streamable HTTP dbt & 治理 MCP)"]
        end
        OctDB[("Octopus PostgreSQL (独立元数据库)")]
    end

    subgraph Superset["Apache Superset 6.1+ (独立可升级引擎)"]
        SupUI["Superset 原生 UI (MVP 业务看板 + 管理员拖拽编辑器)"]
        SupAPI["Superset REST API v1"]
        SupMCP["Superset 原生 MCP Server (FastMCP)"]
        SupDB[("Superset Metadata DB")]
    end

    subgraph Warehouse["企业只读数仓与 dbt 工程"]
        DbtRepo["dbt Git 仓库 / CI 产物 (只读)"]
        DW[("ClickHouse / PostgreSQL / MySQL (只读账号)")]
    end

    SA --> Console
    BA --> Console
    BA --> MCPClient
    BA --> SupUI
    BV -- "严格 RBAC/RLS，仅见已发布授权看板" --> SupUI

    Console --> FastAPI
    MCPClient -- "个人 Bearer Token" --> M5
    MCPClient -- "个人 Superset API Key" --> SupMCP

    M1 --> DbtRepo
    FastAPI --> OctDB
    M3 -- "透传用户 JWT" --> SupAPI
    M4 -- "透传用户 JWT" --> SupAPI

    SupUI --> SupDB
    SupAPI --> SupDB
    SupMCP --> SupDB
    Superset -- "只读数据库账号" --> DW
```

**管理控制台（React + TypeScript + Ant Design）精简为 5 个高价值页面**：
1. **dbt 项目与同步管理**：项目配置、连接测试、ZIP/单文件导入、Git 手动/定时同步、同步历史、解析报错明细与文档覆盖率大盘。
2. **数仓浏览器（Data Catalog & Lineage）**：按项目 / **Warehouse Layer** / **Business Domain** 浏览与搜索模型/字段，查看中文描述、测试规则、以及基于 React Flow / ECharts 的上下游血缘 DAG。
3. **Dataset 映射中心**：自动匹配总览、歧义与未匹配待处理队列、一键创建/绑定 Superset Physical Dataset、受控回写中文描述开关与列级锁定管理、**Metadata Drift** 差异对比。
4. **Dashboard 发布与版本治理中心**：三态视图（`Draft` / `Published` / `Offline`）与 `Drifted` 告警标牌、一键运行 6 项 **Pre-publish Check**、发布/下线操作、**Dashboard Release** 历史版本对比与原子回滚、看板→图表→dbt 模型血缘追溯。
5. **系统配置与审计**：分层/主题规则配置、个人 MCP Token 生成与接入指引（一键复制 Cursor/Claude MCP JSON 配置）、用户级审计日志查询。

---

## 10. 需要新增的服务、模块与数据库表清单

### 10.1 部署服务清单（Docker Compose / K8s）

| 服务 | 来源 | 职责 |
| --- | --- | --- |
| `superset-app` + `superset-worker` + `redis` | 官方 Apache Superset 6.1+ 镜像（附加 `clickhouse-connect`） | BI 引擎、SQL Lab、图表/看板编辑器、业务人员原生看板访问、REST API |
| `superset-mcp` | 官方 Superset 6.1+ 镜像（`--profile mcp` 启动 FastMCP 服务） | 对外暴露 Superset 原生 MCP 端点 |
| `superset-db` | PostgreSQL 16 | Superset 原生元数据库（严禁 Octopus 直接读写） |
| `octopus-api` | 自研 Python 3.12 + FastAPI（含 APScheduler / 任务队列与 Streamable HTTP MCP 路由） | dbt 连接器、元数据目录、Superset 桥接、看板治理、dbt MCP Server |
| `octopus-web` | 自研 React 18 + TypeScript + Ant Design 5 + Vite | Octopus 治理与数仓管理控制台 |
| `octopus-db` | PostgreSQL 16（启用 `pg_trgm` 扩展） | Octopus 独立元数据库 |

### 10.2 Octopus 独立数据库新增表清单（共 12 张核心表）

| 模块 | 表名 | 核心用途 |
| --- | --- | --- |
| **dbt 元数据** | `dbt_projects` | dbt 项目接入配置（加密凭据）、方言、绑定 Superset Database ID、`active_snapshot_id` |
| | `dbt_snapshots` | 不可变 **Metadata Snapshot** 记录、Commit Hash、统计指标、解析错误日志 |
| | `dbt_layer_rules` | 自定义 **Warehouse Layer** 规则链与 `reuse_priority` 权重 |
| | `dbt_domain_rules` | 自定义 **Business Domain** 分类规则链 |
| | `dbt_models` | 快照下的 **Data Model** 详情与中文全文/三元组检索索引 |
| | `dbt_columns` | 字段物理类型、中文描述、测试规则、敏感字段标记 |
| | `dbt_sources` | dbt Source 定义与 Freshness 配置 |
| | `dbt_lineage_edges` | 模型/Source 上下游血缘有向边 |
| **Superset 映射** | `dataset_mappings` | `dbt Data Model ↔ Superset Physical Dataset` 1:1 映射、状态、置信度、人工锁定列与回写时间 |
| **看板治理** | `dashboard_governance` | Superset `dashboard_id` 的扩展三态（`draft`/`published`/`offline`）、`drift_status`（`clean`/`drifted`）、当前生效 `release_id` |
| | `dashboard_releases` | 不可变 **Dashboard Release** 快照（Dashboard + Charts JSON、`prepublish_check_report`、绑定 `snapshot_id`） |
| | `dashboard_model_refs` | 看板/图表/Dataset 到 dbt `Data Model` 的血缘关联（区分 `physical_mapping` 与 `adhoc_sql_ref`） |
| **安全与审计** | `user_mcp_tokens` + `audit_logs` | 管理员个人 Octopus MCP Token（哈希存储 + 映射 Superset 用户名）与全量操作/MCP 调用审计日志 |

---

## 11. 项目目录结构建议

```text
Octopus/
├── GLOSSARY.md                     # 领域词汇表（本地 .gitignore）
├── docs/
│   ├── adr/                        # 架构决策记录（本地 .gitignore）
│   ├── phase-0-architecture.md     # 本技术调研与架构设计文档
│   └── mcp-client-guide.md         # BI 管理员 Cursor/Claude 接入双 MCP 指南与 Prompt Skill 模板
├── deploy/
│   ├── docker-compose.yml          # Superset 6.1+ (含 MCP profile) + Octopus 一体化编排
│   ├── superset/
│   │   ├── Dockerfile              # 基于官方镜像安装 clickhouse-connect
│   │   └── superset_config.py      # RBAC、SQL 超时/行数限制、MCP JWT/Worker 配置
│   └── .env.example                # 环境变量模板（严禁提交真实密钥）
├── backend/                        # Octopus Python 3.12 + FastAPI 模块化单体
│   ├── pyproject.toml
│   ├── alembic/                    # PostgreSQL Schema 迁移
│   └── app/
│       ├── main.py                 # FastAPI 入口 + 挂载 REST 与 MCP Streamable HTTP
│       ├── core/                   # 配置、加密(Fernet)、Auth 身份映射、安全校验
│       ├── dbt_connector/          # Git / ZIP / CI Push 接入 + manifest/catalog/YAML/SQL 解析器
│       ├── metadata_catalog/       # 不可变快照服务、分层/主题规则引擎、血缘递归查询、pg_trgm 检索
│       ├── superset_bridge/        # Superset REST API 客户端、方言归一化映射、受控中文回写、sqlglot AST
│       ├── governance/             # 6 项发布前体检、Dashboard Release 快照/回滚、漂移巡检、审计日志
│       └── mcp_server/             # FastMCP Streamable HTTP 服务端 + 出站防注入/脱敏中间件
│   └── tests/                      # 真实 dbt 产物夹具单测 + API/MCP 集成测试
└── frontend/                       # Octopus 轻量治理与数仓控制台 (React + TS + AntD 5)
    ├── package.json
    └── src/
        ├── pages/
        │   ├── dbt-projects/       # dbt 同步、上传、覆盖率与报错
        │   ├── catalog/            # 数仓分层/主题浏览器与血缘 DAG
        │   ├── mappings/           # dbt <-> Superset Dataset 映射与回写中心
        │   ├── governance/         # 看板三态发布、体检报告、版本回滚与漂移告警
        │   └── settings/           # 分层规则、个人 MCP Token 生成、审计日志
        └── api/
```

---

## 12. MVP 最小实施路线（紧扣 14 项闭环验收标准）

由于采纳了 **MCP-First** 与 **Superset 原生 UI 复用**，整体交付周期大幅压缩，优先跑通端到端闭环，不提前堆砌重 UI：

### Phase 1：dbt 元数据接入与数仓浏览器 POC（第 1–2 周）
- 搭建 `octopus-db`（PostgreSQL + `pg_trgm`）与 `backend` 基础框架（Alembic 迁移 + 核心元数据表）。
- 实现 `dbt_connector`：ZIP/单文件上传（含安全校验）+ `manifest.json` / `catalog.json` / `schema.yml` 合并解析 + 不可变 **Metadata Snapshot** 切换。
- 实现自定义 **Warehouse Layer** / **Business Domain** 规则引擎与 PostgreSQL 递归血缘查询。
- 交付轻量前端：上传真实公司 dbt 产物 → 展示分层统计、模型列表、字段中文描述与上下游血缘图。
- **验收**：真实 dbt 项目导入零报错，可准确检索中文描述并查看血缘。

### Phase 2：Superset 6.1+ ClickHouse 联调 + 双 MCP AI 建看板闭环（第 3–4 周）
- 通过 `deploy/docker-compose.yml` 拉起 **Superset 6.1+（含 `clickhouse-connect` 与 `--profile mcp`）**，配置只读 ClickHouse 连接与三套标准 RBAC 角色（Super Admin / BI Admin / Business Viewer）。
- 实现 `superset_bridge`：ClickHouse 方言归一化自动匹配 `Data Model ↔ Physical Dataset`、待确认队列与一键受控回写中文描述。
- 实现 `mcp_server`（Streamable HTTP + 个人 Bearer Token + 出站防注入脱敏），编写团队 **MCP Skill / Prompt 规范**。
- **端到端验证**：BI 管理员在 MCP 客户端同时挂载 `Superset MCP` + `Octopus dbt MCP`，输入自然语言需求 → AI 检索 dbt DWS 模型 → 复用已映射 Dataset → 预览并创建 3–4 张 ECharts 图表 → 组合完整 Dashboard → 管理员在 Superset 原生编辑器拖拽微调 → 切换普通业务账号验证仅可见已发布授权看板、不可见 SQL Lab/编辑入口。

### Phase 3：看板发布治理、版本回滚与 Git 自动同步（第 5–6 周）
- 实现 `governance`：6 项 **Pre-publish Check**、`Draft / Published / Offline` 状态管理、**Dashboard Release** 不可变版本快照与原子回滚、Ad-hoc SQL 血缘提取（`sqlglot`）。
- 补齐 `dbt_connector` 的 **Git 只读拉取 + 定时同步 + CI Artifact Push API**，接入 **Metadata Drift** 告警巡检（仅告警不自动下线）。
- 完善用户级审计日志与个人 MCP Token 管理页面。

### Phase 4（按需演进，MVP 之后）：企业门户与生产级增强
- 对接企业统一 OIDC/SSO 实现全链路零手动 Key 透传。
- 如业务方提出强定制门户诉求，基于 Superset Embedded SDK 建设独立 BI Portal；如非技术管理员需要 Web 内嵌 AI 对话，再以薄前端挂载同一套双 MCP 后端。

---

## 13. 主要技术风险与需要提前验证的问题清单

| 风险项 | 影响等级 | 具体风险描述 | 提前验证动作与缓解方案（Phase 1/2 首周必测） |
| --- | --- | --- | --- |
| **1. Superset 6.1+ 镜像版本与 MCP 工具实测差异** | **高** | Superset MCP 处于快速迭代期，不同小版本（如 6.0 / 6.1 / 7.0rc）中物理 Dataset 创建、Native Filters、`update_dashboard` 参数格式可能存在差异 | Phase 2 第一步启动目标固定 Tag 镜像，用 `tools/list` 导出真实工具清单与 JSON Schema，验证后再锁定镜像版本；任何 MCP 缺失的写能力直接由 `superset_bridge` 调稳定 REST API 兜底 |
| **2. Superset MCP 生产鉴权（Per-User API Key / JWT）实测** | **高** | 文档提及开发态 `MCP_DEV_USERNAME` 与生产 JWT/API Key；需验证 ClickHouse RLS 与 RBAC 在 `execute_sql`、`query_dataset`、`generate_chart` 下是否 100% 生效 | Phase 2 必做越权回归用例：分别用 BI Admin 与受限 Viewer 的 Token 调用 MCP，验证受限用户无法越权查未授权表、无法执行写操作 |
| **3. 公司 dbt 工程是否产出 `manifest.json` / `catalog.json`** | **高** | 若仅同步 Git 源码而无 `manifest.json`，复杂 Jinja 宏与动态 `generate_schema_name` 将导致血缘和表名推断不准 | Phase 1 拿到公司一份真实 dbt 样例产物验证；推动在现有 dbt CI/调度脚本末尾增加一行 `curl` 推送 `target/manifest.json` + `catalog.json` |
| **4. ClickHouse 2 级命名与多库连接映射歧义** | **中** | ClickHouse 无 Schema 层级，且单个 `clickhouse-connect` 连接可能跨多个 ClickHouse 数据库查询，易出现映射错配 | `dbt_projects` 显式绑定目标 `superset_database_id`；严格校验 `(superset_database_id, lower(schema), lower(alias))` 唯一性，有歧义一律进人工确认队列 |
| **5. Superset 原生 `published` 按钮被绕过** | **中** | BI Admin 若直接在 Superset UI 点发布，会跳过 Octopus 的 6 项发布前体检 | 通过 RBAC 收口或团队规范统一从 Octopus 发布；同时 `governance` 定时巡检 Superset `published` 字段，发现绕过发布的看板自动标黄告警 |
| **6. Prompt Injection 与敏感明细泄露** | **中** | dbt YAML 描述直接进 AI 上下文，或 AI 调用 `execute_sql` 拉取敏感明细行发往公网 LLM | Octopus MCP 出站强制数据边界封装与凭证脱敏；在 ClickHouse 只读账号层屏蔽高敏列（PII）；团队 MCP Skill 规范禁止拉取大批量明细行，公网模型下仅允许统计聚合探查 |
| **7. Dashboard 回滚时的孤儿 Chart 或依赖变更** | **中** | 回滚到旧版 `Dashboard Release` 时，若底层 Dataset 已被删或 Chart ID 已删除，直接回写 `position_json` 会导致白屏 | 回滚前先执行预检（验证目标 Release 中的 Dataset 与 Chart 存在性），缺失 Chart 时提示是否重建或中止回滚，且回滚本身生成新 Release 便于二次恢复 |
