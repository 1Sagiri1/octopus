import os
from datetime import timedelta

import pymysql

# Make standard `mysql://` URIs created in Superset's MySQL UI form use PyMySQL cleanly
pymysql.install_as_MySQLdb()

# Core security & metadata store
SECRET_KEY = os.environ["SUPERSET_SECRET_KEY"]
SQLALCHEMY_DATABASE_URI = os.environ["SUPERSET_DATABASE_URI"]
JWT_ACCESS_TOKEN_EXPIRES = timedelta(days=int(os.environ.get("SUPERSET_JWT_EXPIRES_DAYS", "7")))

# Default UI language: Simplified Chinese (with English toggle)
BABEL_DEFAULT_LOCALE = os.environ.get("SUPERSET_DEFAULT_LOCALE", "zh")
LANGUAGES = {
    "zh": {"flag": "cn", "name": "简体中文"},
    "en": {"flag": "us", "name": "English"},
}

# Branding (override via env vars for custom company logo without forking)
APP_NAME = os.environ.get("SUPERSET_APP_NAME", "Superset")
APP_ICON = os.environ.get("SUPERSET_APP_ICON", "/static/assets/images/superset-logo-horiz.png")
LOGO_TOOLTIP = os.environ.get("SUPERSET_LOGO_TOOLTIP", APP_NAME)
LOGO_TARGET_PATH = os.environ.get("SUPERSET_LOGO_TARGET_PATH", "/dashboard/list/")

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
SUPERSET_WEBSERVER_ADDRESS = os.environ.get("SUPERSET_WEBSERVER_ADDRESS", "http://localhost:8088")
WEBDRIVER_BASEURL = SUPERSET_WEBSERVER_ADDRESS + "/"
WEBDRIVER_BASEURL_USER_FRIENDLY = WEBDRIVER_BASEURL

MCP_AUTH_ENABLED = os.environ.get("SUPERSET_MCP_AUTH_ENABLED", "true").lower() == "true"
MCP_JWT_ALGORITHM = os.environ.get("SUPERSET_MCP_JWT_ALGORITHM", "HS256")
MCP_JWT_SECRET = os.environ.get("SUPERSET_MCP_JWT_SECRET", SECRET_KEY)
MCP_TOOL_WORKERS = int(os.environ.get("SUPERSET_MCP_TOOL_WORKERS", "4"))
MCP_METADATA_TOOL_WORKERS = int(os.environ.get("SUPERSET_MCP_METADATA_TOOL_WORKERS", "8"))


def _install_per_user_jwt_resolver() -> None:
    """Resolve Flask g.user per MCP request from the verified FastMCP JWT claims (ADR-0003).

    Supports both Superset /api/v1/security/login JWTs (where `sub` is numeric User.id)
    and username-based JWTs (where `sub` or `username` is User.username). Fails closed
    when no valid user is found — never falls back to a shared admin account.
    """
    from flask import g
    from flask_appbuilder.security.sqla.models import Group, PermissionView, Role, User
    from sqlalchemy.orm import selectinload

    from superset.extensions import db
    from superset.mcp_service import auth as mcp_auth

    if getattr(mcp_auth, "_octopus_per_user_patched", False):
        return

    original_get_user = mcp_auth.get_user_from_request

    def _per_user_get_user_from_request():
        if hasattr(g, "user") and g.user:
            return g.user

        from fastmcp.server.dependencies import get_access_token

        access_token = get_access_token()
        if access_token is not None:
            claims = getattr(access_token, "claims", None) or {}
            sub = claims.get("username") or claims.get("preferred_username") or claims.get("sub")
            if sub is None or not str(sub).strip():
                raise ValueError("Verified JWT is missing subject ('sub' / 'username') claim.")
            sub_str = str(sub).strip()

            query = db.session.query(User).options(
                selectinload(User.roles)
                .selectinload(Role.permissions)
                .selectinload(PermissionView.permission),
                selectinload(User.roles)
                .selectinload(Role.permissions)
                .selectinload(PermissionView.view_menu),
                selectinload(User.groups)
                .selectinload(Group.roles)
                .selectinload(Role.permissions)
                .selectinload(PermissionView.permission),
                selectinload(User.groups)
                .selectinload(Group.roles)
                .selectinload(Role.permissions)
                .selectinload(PermissionView.view_menu),
            )
            user = None
            if sub_str.isdigit():
                user = query.filter(User.id == int(sub_str)).first()
            if user is None:
                user = query.filter(User.username == sub_str).first()
            if user is None or not user.is_active:
                raise ValueError(
                    f"Authenticated JWT subject '{sub_str}' does not map to an active Superset user."
                )
            return user

        return original_get_user()

    mcp_auth.get_user_from_request = _per_user_get_user_from_request
    mcp_auth._octopus_per_user_patched = True


def _install_role_info_serializer_fix() -> None:
    """Fix Superset 6.1.0 RoleInfo.model_validate crash when DASHBOARD_RBAC roles exist.

    Superset 6.1.0's mcp_service/dashboard/schemas.py passes FAB Role ORM objects into
    `RoleInfo.model_validate(role, from_attributes=True)`, where `Role.permissions` is a
    list of `PermissionView` ORM instances rather than `list[str]`. That triggers either
    a Pydantic `ValidationError` or a SQLAlchemy `DetachedInstanceError` on `list_dashboards`
    and `get_dashboard_info` whenever any visible dashboard has RBAC roles assigned.
    """
    from flask_appbuilder.security.sqla.models import Role

    from superset.mcp_service.system.schemas import RoleInfo

    if getattr(RoleInfo, "_octopus_role_validate_patched", False):
        return

    original_model_validate = RoleInfo.model_validate.__func__

    @classmethod
    def _safe_role_model_validate(cls, obj, *args, **kwargs):
        if isinstance(obj, Role):
            return cls(
                id=getattr(obj, "id", None),
                name=getattr(obj, "name", None),
                permissions=None,
            )
        return original_model_validate(cls, obj, *args, **kwargs)

    RoleInfo.model_validate = _safe_role_model_validate
    RoleInfo._octopus_role_validate_patched = True


def _octopus_mcp_auth_factory(flask_app):
    """Create Superset's default JWTVerifier and bind per-user JWT->g.user resolution."""
    from superset.mcp_service.mcp_config import create_default_mcp_auth_factory

    verifier = create_default_mcp_auth_factory(flask_app)
    if verifier is not None:
        _install_per_user_jwt_resolver()
    _install_role_info_serializer_fix()
    return verifier


if MCP_AUTH_ENABLED:
    MCP_AUTH_FACTORY = _octopus_mcp_auth_factory
elif os.environ.get("SUPERSET_MCP_DEV_USERNAME"):
    MCP_DEV_USERNAME = os.environ["SUPERSET_MCP_DEV_USERNAME"]
