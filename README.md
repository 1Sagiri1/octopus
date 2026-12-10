# Octopus — AI-Assisted Enterprise BI & dbt Metadata Governance Platform

基于 **Apache Superset 6.1+** 与 **dbt** 的 **MCP-First** 企业 BI 元数据与治理平台。

完整架构与技术调研见 [docs/phase-0-architecture.md](docs/phase-0-architecture.md)。

## Phase 1 快速启动（dbt 元数据接入与数仓浏览器 POC）

### 1. 启动后端（FastAPI）

默认使用本地 SQLite 即可直接体验；生产/联调可先启动 PostgreSQL：

```bash
# 可选：启动带 pg_trgm 的 PostgreSQL 16
docker compose -f deploy/docker-compose.phase1.yml up -d
cp deploy/.env.example backend/.env

# 安装依赖并启动 API（若需使用「服务器本地只读目录扫描」，设置允许的白名单父目录）
cd backend
uv sync
OCTOPUS_ALLOWED_LOCAL_ROOTS=/path/to/your/dbt-root uv run uvicorn app.main:app --reload --port 8000
```

运行自动化测试（包含真实 `dbt-clickhouse` 样例产物、血缘与安全边界测试）：

```bash
cd backend
uv run pytest -v
uv run ruff check app tests
```

### 2. 启动前端控制台（React + TypeScript + Ant Design 5）

```bash
cd frontend
pnpm install
pnpm dev
```

浏览器打开 `http://localhost:5173`，新建项目后可直接拖入 `backend/tests/fixtures/sample_dbt_clickhouse/` 下的 `manifest.json`、`catalog.json`、`run_results.json`、`schema.yml`（或打包为 ZIP）验证分层、中文业务文档与血缘。
