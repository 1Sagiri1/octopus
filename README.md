# Octopus — AI-Assisted Enterprise BI & dbt Metadata Governance Platform

基于 **Apache Superset 6.1+**、**MySQL 数仓**与 **dbt** 的 **MCP-First** 企业 BI 元数据与治理平台。

- 架构与调研文档：[docs/phase-0-architecture.md](docs/phase-0-architecture.md)
- 双 MCP 客户端接入与 AI 看板开发规范：[docs/mcp-client-guide.md](docs/mcp-client-guide.md)
- Superset 6.1+ 运行时排坑手册：[docs/superset-6-gotchas.md](docs/superset-6-gotchas.md)

## 快速启动

### 1. 启动 Superset 6.1+（含 `pymysql` 与多租户原生 MCP）与数据库

```bash
# 仅启动基础设施与样例 MySQL 数仓（开发模式）
docker compose -f deploy/docker-compose.yml --profile demo-mysql up -d

# 或全栈一键部署（含 Octopus FastAPI + Nginx 前端，启用三角色 RBAC）
docker compose -f deploy/docker-compose.yml --profile demo-mysql --profile fullstack up -d --build
```

- Superset Web UI：`http://localhost:8088`（默认连接 MySQL URI：`mysql+pymysql://bi_readonly:bi_readonly_pass@demo-mysql:3306/warehouse?charset=utf8mb4`）
- Superset 原生 MCP：`http://localhost:5008/mcp`（按调用方 JWT 自动解析个人 `g.user` 权限，零共享超管兜底）
- Octopus PostgreSQL：`localhost:5433`（全栈模式下前端入口 `http://localhost:5173`，后端 API `http://localhost:8000`）

初始化三角色演示账号（幂等执行，创建 `BI_Admin` / `Business_Viewer` 及演示账号 `bi_admin`/`bi_admin123`、`viewer_demo`/`viewer123`）：

```bash
docker exec octopus-superset-app /app/.venv/bin/python /app/pythonpath/bootstrap_roles.py
```

### 2. 本地开发启动 Octopus 后端与前端

```bash
cd backend && uv sync
# 生产/联调三角色权限时设置 OCTOPUS_AUTH_ENABLED=true
OCTOPUS_ALLOWED_LOCAL_ROOTS=$(pwd)/tests/fixtures \
  uv run uvicorn app.main:app --reload --port 8000

cd ../frontend && pnpm install && pnpm dev
```

### 3. 一键全栈自检（Lint / 单测 / Alembic 迁移 / 前端构建 / Compose 校验）

```bash
./scripts/check.sh

# 如 Superset 容器已运行，可追加实时冒烟测试
cd backend && OCTOPUS_LIVE_SUPERSET_URL=http://localhost:8088 uv run pytest -m live_superset -v
```

打开 `http://localhost:5173`：
1. 点击右上角**「登录 Superset」**按角色进入控制台（`admin` 超管 / `bi_admin` BI 管理员 / `viewer_demo` 仅可见业务看板门户）；
2. 在**「dbt 数仓浏览」**支持文件上传、服务器只读目录扫描与只读 Git 仓库同步；
3. 在**「Superset 映射与回写」**执行自动匹配、受控中文描述回写与 DB-vs-dbt 字段漂移巡检；
4. 在**「看板治理」**执行发布前 6 项体检、发布/下线状态流转、不可变快照回滚与元数据漂移监控；
5. 在**「MCP 接入」**生成个人 Token，一键复制双 MCP JSON 配置到 Antigravity / Cursor / Claude Desktop 开始 AI 辅助看板搭建。
