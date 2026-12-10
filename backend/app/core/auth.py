import hashlib
import time
from dataclasses import dataclass

import httpx
from fastapi import Depends, Header, HTTPException

from app.core.config import get_settings

_CACHE_TTL_SECONDS = 60.0
_IDENTITY_CACHE: dict[str, tuple[float, "AuthenticatedUser"]] = {}


@dataclass(frozen=True)
class AuthenticatedUser:
    username: str
    email: str
    roles: frozenset[str]
    access_token: str

    @property
    def is_super_admin(self) -> bool:
        allowed = {
            r.strip().lower() for r in get_settings().super_admin_roles.split(",") if r.strip()
        }
        return any(r.lower() in allowed for r in self.roles)

    @property
    def is_bi_admin(self) -> bool:
        allowed = {r.strip().lower() for r in get_settings().bi_admin_roles.split(",") if r.strip()}
        return self.is_super_admin or any(r.lower() in allowed for r in self.roles)

    @property
    def role_tier(self) -> str:
        if self.is_super_admin:
            return "super_admin"
        if self.is_bi_admin:
            return "bi_admin"
        return "viewer"


def clear_identity_cache() -> None:
    _IDENTITY_CACHE.clear()


def verify_superset_bearer_token(
    token: str,
    *,
    superset_base_url: str | None = None,
    transport: httpx.BaseTransport | None = None,
) -> AuthenticatedUser:
    """Validate a per-user Superset Bearer JWT via /api/v1/me/roles/."""
    clean_token = token.strip()
    if not clean_token:
        raise HTTPException(status_code=401, detail="Missing Authorization Bearer token.")

    cache_key = hashlib.sha256(clean_token.encode("utf-8")).hexdigest()
    now = time.monotonic()
    cached = _IDENTITY_CACHE.get(cache_key)
    if cached and cached[0] > now and transport is None:
        return cached[1]

    base_url = (superset_base_url or get_settings().superset_base_url).rstrip("/")
    try:
        with httpx.Client(timeout=10.0, transport=transport) as client:
            resp = client.get(
                f"{base_url}/api/v1/me/roles/",
                headers={"Authorization": f"Bearer {clean_token}", "Accept": "application/json"},
            )
    except httpx.HTTPError as exc:
        raise HTTPException(
            status_code=502, detail=f"Failed to verify identity with Superset: {exc}"
        ) from exc

    if resp.status_code == 401:
        raise HTTPException(status_code=401, detail="Invalid or expired Superset access token.")
    if resp.status_code >= 400:
        raise HTTPException(
            status_code=401, detail=f"Superset identity verification failed ({resp.status_code})."
        )

    result = (resp.json() or {}).get("result") or {}
    username = str(result.get("username") or "").strip()
    if not username or result.get("isActive") is False:
        raise HTTPException(status_code=401, detail="Inactive or unrecognized Superset user.")

    raw_roles = result.get("roles") or {}
    role_names = (
        frozenset(str(k) for k in raw_roles) if isinstance(raw_roles, dict) else frozenset()
    )
    user = AuthenticatedUser(
        username=username,
        email=str(result.get("email") or ""),
        roles=role_names,
        access_token=clean_token,
    )
    if transport is None:
        _IDENTITY_CACHE[cache_key] = (now + _CACHE_TTL_SECONDS, user)
    return user


def _extract_bearer(
    authorization: str | None = Header(default=None, alias="Authorization"),
    x_superset_token: str | None = Header(default=None, alias="X-Superset-Token"),
) -> str:
    if authorization and authorization.lower().startswith("bearer "):
        return authorization[7:].strip()
    if x_superset_token and x_superset_token.strip():
        return x_superset_token.strip()
    return ""


def get_current_user(
    authorization: str | None = Header(default=None, alias="Authorization"),
    x_superset_token: str | None = Header(default=None, alias="X-Superset-Token"),
    x_superset_url: str | None = Header(default=None, alias="X-Superset-Url"),
) -> AuthenticatedUser:
    settings = get_settings()
    token = _extract_bearer(authorization, x_superset_token)
    if not settings.auth_enabled and not token:
        return AuthenticatedUser(
            username="dev_admin",
            email="dev@local",
            roles=frozenset({"Admin"}),
            access_token="",
        )
    if not token:
        raise HTTPException(
            status_code=401,
            detail="Authentication required. Sign in via /api/v1/auth/login or pass Authorization: Bearer <superset-jwt>.",
        )
    return verify_superset_bearer_token(token, superset_base_url=x_superset_url)


def require_bi_admin(user: AuthenticatedUser = Depends(get_current_user)) -> AuthenticatedUser:
    if not user.is_bi_admin:
        raise HTTPException(
            status_code=403,
            detail=(
                f"Access denied for user '{user.username}' (roles={sorted(user.roles)}). "
                "BI Admin or Super Admin role is required."
            ),
        )
    return user


def require_super_admin(user: AuthenticatedUser = Depends(get_current_user)) -> AuthenticatedUser:
    if not user.is_super_admin:
        raise HTTPException(
            status_code=403,
            detail=(
                f"Access denied for user '{user.username}' (roles={sorted(user.roles)}). "
                "Super Admin role is required."
            ),
        )
    return user
