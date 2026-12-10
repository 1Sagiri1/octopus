# Octopus Agent Guide

## Before Changing Domain, Architecture, or Superset Integration
- Check local gitignored design docs if present: `GLOSSARY.md` (canonical terms) and `docs/adr/` (ADRs 0001–0007).
- Read `docs/superset-6-gotchas.md` before modifying `deploy/superset/` or Superset REST/MCP code.
- Core invariants: MySQL is the sole primary warehouse dialect; never use a shared superadmin account (always propagate per-user identity); never auto-offline a `Published` dashboard on dbt `Metadata Drift` (alert-only).

## Verification Commands
- Full offline gate (lint, format, pytest, Alembic `0001 -> head`, frontend build, compose check): `./scripts/check.sh`
- Live Superset smoke test (requires running containers): `cd backend && OCTOPUS_LIVE_SUPERSET_URL=http://localhost:8088 uv run pytest -m live_superset -v`
- Superset MCP quick probe: `cd backend && uv run python scripts/mcp_probe.py --tool list_dashboards`
