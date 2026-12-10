import os

# Core security & metadata store
SECRET_KEY = os.environ["SUPERSET_SECRET_KEY"]
SQLALCHEMY_DATABASE_URI = os.environ["SUPERSET_DATABASE_URI"]

# Redis cache
REDIS_HOST = os.environ.get("REDIS_HOST", "superset-redis")
REDIS_PORT = int(os.environ.get("REDIS_PORT", "6379"))

CACHE_CONFIG = {
    "CACHE_TYPE": "RedisCache",
    "CACHE_DEFAULT_TIMEOUT": 300,
    "CACHE_KEY_PREFIX": "superset_",
    "CACHE_REDIS_HOST": REDIS_HOST,
    "CACHE_REDIS_PORT": REDIS_PORT,
    "CACHE_REDIS_DB": 1,
}
DATA_CACHE_CONFIG = {
    **CACHE_CONFIG,
    "CACHE_KEY_PREFIX": "superset_data_",
    "CACHE_REDIS_DB": 2,
}

# SQL Lab & query safety guardrails
SQL_MAX_ROW = int(os.environ.get("SUPERSET_SQL_MAX_ROW", "50000"))
DEFAULT_SQLLAB_LIMIT = 1000
SQLLAB_TIMEOUT = int(os.environ.get("SUPERSET_SQLLAB_TIMEOUT", "60"))
SUPERSET_WEBSERVER_TIMEOUT = 90
PREVENT_UNSAFE_DB_CONNECTIONS = True

# Feature flags: enable Dashboard RBAC & Embedded SDK readiness
FEATURE_FLAGS = {
    "DASHBOARD_RBAC": True,
    "EMBEDDED_SUPERSET": True,
    "ENABLE_TEMPLATE_PROCESSING": False,
}

# Native Superset MCP Service configuration (ADR-0001 & ADR-0003)
# Production enforces per-user JWT authentication inheriting RBAC + RLS.
SUPERSET_WEBSERVER_ADDRESS = os.environ.get("SUPERSET_WEBSERVER_ADDRESS", "http://localhost:8088")
MCP_AUTH_ENABLED = os.environ.get("SUPERSET_MCP_AUTH_ENABLED", "true").lower() == "true"
MCP_JWT_ALGORITHM = os.environ.get("SUPERSET_MCP_JWT_ALGORITHM", "HS256")
MCP_JWT_SECRET = os.environ.get("SUPERSET_MCP_JWT_SECRET", SECRET_KEY)
MCP_TOOL_WORKERS = int(os.environ.get("SUPERSET_MCP_TOOL_WORKERS", "4"))
MCP_METADATA_TOOL_WORKERS = int(os.environ.get("SUPERSET_MCP_METADATA_TOOL_WORKERS", "8"))

# Optional local dev single-user override ONLY when explicitly opted in
if not MCP_AUTH_ENABLED and os.environ.get("SUPERSET_MCP_DEV_USERNAME"):
    MCP_DEV_USERNAME = os.environ["SUPERSET_MCP_DEV_USERNAME"]
