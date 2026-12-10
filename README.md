# Octopus — AI-Assisted Enterprise BI & dbt Metadata Governance Platform

基于 **Apache Superset 6.1+**、**MySQL 数仓**与 **dbt** 的 **MCP-First** 企业 BI 元数据与治理平台。

- 架构与调研文档：[docs/phase-0-architecture.md](docs/phase-0-architecture.md)
- 双 MCP 客户端接入与 AI 看板开发规范：[docs/mcp-client-guide.md](docs/mcp-client-guide.md)

## 快速启动（Phase 1 + Phase 2）

### 1. 启动 Superset 6.1+（含 `pymysql` 与原生 MCP）与数据库

```bash
# 如需脱网本地体验，追加 --profile demo-mysql 同时拉起带样例数据的 MySQL 8.4 只读数仓
docker compose -f deploy/docker-compose.yml --profile demo-mysql up -d
```

- Superset Web UI：`http://localhost:8088`（默认连接 MySQL URI：`mysql+pymysql://bi_readonly:bi_readonly_pass@demo-mysql:3306/warehouse?charset=utf8mb4`）
- Superset 原生 MCP：`http://localhost:5008/mcp`
- Octopus PostgreSQL：`localhost:5433`

### 2. 启动 Octopus 后端（REST API + 远程 Streamable HTTP dbt MCP `/mcp`）

```bash
cd backend
uv sync
# 本地只读目录扫描需显式配置允许父目录白名单
OCTOPUS_ALLOWED_LOCAL_ROOTS=$(pwd)/tests/fixtures \
  uv run uvicorn app.main:app --reload --port 8000
```

运行全部自动化测试与代码检查（含 MySQL dbt 解析、本地目录安全扫描、Superset 映射与锁定回写、Streamable HTTP MCP 鉴权与审计）：

```bash
cd backend
uv run ruff check app tests
uv run pytest -v
```

### 3. 启动前端控制台（React + TypeScript + Ant Design 5）

```bash
cd frontend
pnpm install
pnpm dev
```

打开 `http://localhost:5173`：
1. 新建 MySQL dbt 项目，填入路径 `<repo>/backend/tests/fixtures/sample_dbt_mysql`（或公司服务器本地 dbt 目录），点击**「立即扫描同步」**；
2. 在**「Superset 映射与回写」**页填入个人 Superset Token，执行自动匹配与受控中文描述回写；
3. 在**「MCP 接入」**页生成个人 Token，一键复制双 MCP JSON 配置到 Cursor / Claude Desktop 开始 AI 辅助看板搭建。
