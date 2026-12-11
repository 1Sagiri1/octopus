# Apache Superset 6.1+ Runtime Gotchas (Verified on Live Image)

Only non-obvious runtime behaviors verified directly inside `apache/superset:latest` (6.1.0):

1. **Virtualenv at `/app/.venv` managed by `uv`**: System `pip install` does not enter Superset's runtime. Always install drivers/extras via:
   `uv pip install --python /app/.venv/bin/python ...`
2. **Lean image omits Postgres, MySQL, Redis, and FastMCP**: Install `psycopg2-binary`, `pymysql`, `redis`, and `fastmcp>=3.1.0,<4.0` in [deploy/superset/Dockerfile](../deploy/superset/Dockerfile).
3. **`mysql://` UI URIs require PyMySQL shim**: Superset's MySQL connection form generates `mysql://` (expecting `MySQLdb`). Keep `pymysql.install_as_MySQLdb()` at the top of [deploy/superset/superset_config.py](../deploy/superset/superset_config.py).
4. **All write REST APIs require CSRF + session cookie**: `POST`/`PUT`/`PATCH`/`DELETE /api/v1/*` return `400: The CSRF token is missing` unless preceded in the **same HTTP session** by `GET /api/v1/security/csrf_token/` and sent with `X-CSRFToken` + `Referer`.
5. **MCP charts omit `query_context`**: Charts created by `superset.mcp_service`'s `generate_chart` save `params` without `query_context`, causing `GET /api/v1/chart/{id}/data/` to return `400`. Probe query health via `POST /api/v1/chart/data` with `row_limit=1` instead.
6. **Superset MCP JWT + `g.user` activation**:
   - Start with `/app/.venv/bin/superset mcp run --host 0.0.0.0 --port 5008` (not `python -m superset.mcp_service`, which skips the auth factory).
   - Set `MCP_JWT_ALGORITHM = "HS256"` explicitly when using symmetric `MCP_JWT_SECRET` (otherwise Superset defaults to `RS256` and ignores the secret).
   - Streamable HTTP responses may emit `notifications/message` SSE frames before the final JSON-RPC `result` frame; always scan for the frame containing `"result"` or `"error"`.
7. **Multi-tenant MCP `g.user` & `DASHBOARD_RBAC` `RoleInfo` bug**:
   - Superset 6.1.0's default `JWTVerifier` verifies the Bearer token but does not populate Flask `g.user` from JWT claims without `MCP_AUTH_FACTORY`. Octopus installs `_octopus_mcp_auth_factory` in [deploy/superset/superset_config.py](../deploy/superset/superset_config.py) to resolve `g.user` per request (fail-closed, zero shared admin fallback).
   - Upstream 6.1.0 bug: `superset/mcp_service/dashboard/schemas.py` calls `RoleInfo.model_validate(role, from_attributes=True)` when `DASHBOARD_RBAC` roles are bound to a dashboard, crashing because `Role.permissions` holds `PermissionView` ORM instances instead of `str`. `_install_role_info_serializer_fix()` patches `RoleInfo.model_validate` cleanly in config without forking Superset.
   - Note on `sql_lab`: Superset separates `can_execute_sql_query on SQLLab` into the `sql_lab` role rather than `Alpha`, so `BI_Admin` merges `Alpha` + `sql_lab` minus User/Role admin views.
8. **Lean image omits compiled `zh` frontend/backend translations**: `apache/superset:latest` includes `zh/LC_MESSAGES/messages.po` but neither `messages.mo` nor `messages.json`, causing the React UI (chart menus, filter bar, etc.) to fall back to English even with `BABEL_DEFAULT_LOCALE = "zh"`. Compile both `messages.mo` (via `pybabel compile`) and Jed 1.x `messages.json` in [deploy/superset/Dockerfile](../deploy/superset/Dockerfile).
