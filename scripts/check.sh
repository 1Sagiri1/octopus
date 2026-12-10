#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

echo "==> [1/5] Backend Ruff Lint & Format Check"
(cd "$ROOT_DIR/backend" && uv run ruff check app tests && uv run ruff format --check app tests)

echo "==> [2/5] Backend Pytest Suite"
(cd "$ROOT_DIR/backend" && uv run pytest -v)

echo "==> [3/5] Backend Alembic Migration Smoke"
(
  cd "$ROOT_DIR/backend"
  TMP_DB="$(mktemp -t octopus_alembic_XXXXXX.db)"
  trap 'rm -f "$TMP_DB"' EXIT
  OCTOPUS_DATABASE_URL="sqlite:///$TMP_DB" uv run alembic upgrade head
)

echo "==> [4/5] Frontend TypeScript & Vite Build"
(cd "$ROOT_DIR/frontend" && pnpm build)

echo "==> [5/5] Docker Compose Config Validation"
if command -v docker >/dev/null 2>&1; then
  docker compose -f "$ROOT_DIR/deploy/docker-compose.yml" --profile demo-mysql config --quiet
else
  echo "docker not installed; skipping compose config check"
fi

echo "==> ALL CHECKS PASSED"
