import httpx
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app.core.auth import AuthenticatedUser, get_current_user, verify_superset_bearer_token
from app.core.config import get_settings

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])


class LoginIn(BaseModel):
    username: str = Field(min_length=1, max_length=128)
    password: str = Field(min_length=1, max_length=256)
    provider: str = Field(default="db", pattern="^(db|ldap)$")
    superset_url: str | None = None


@router.post("/login")
def login_via_superset(payload: LoginIn):
    """Authenticate against Superset and return the user's personal JWT + resolved RBAC tier."""
    settings = get_settings()
    base_url = (payload.superset_url or settings.superset_base_url).rstrip("/")
    try:
        with httpx.Client(timeout=15.0) as client:
            resp = client.post(
                f"{base_url}/api/v1/security/login",
                json={
                    "username": payload.username,
                    "password": payload.password,
                    "provider": payload.provider,
                    "refresh": True,
                },
            )
    except httpx.HTTPError as exc:
        raise HTTPException(
            status_code=502, detail=f"Cannot reach Superset auth endpoint at {base_url}: {exc}"
        ) from exc

    if resp.status_code in (401, 403):
        raise HTTPException(status_code=401, detail="Invalid Superset username or password.")
    if resp.status_code >= 400:
        raise HTTPException(
            status_code=resp.status_code,
            detail=f"Superset login failed ({resp.status_code}): {resp.text[:300]}",
        )

    body = resp.json()
    access_token = str(body.get("access_token") or "")
    if not access_token:
        raise HTTPException(status_code=502, detail="Superset login did not return access_token.")

    user = verify_superset_bearer_token(access_token, superset_base_url=base_url)
    return {
        "access_token": access_token,
        "refresh_token": body.get("refresh_token"),
        "superset_url": base_url,
        "user": {
            "username": user.username,
            "email": user.email,
            "roles": sorted(user.roles),
            "role_tier": user.role_tier,
            "is_super_admin": user.is_super_admin,
            "is_bi_admin": user.is_bi_admin,
        },
    }


@router.get("/me")
def get_me(user: AuthenticatedUser = Depends(get_current_user)):
    settings = get_settings()
    return {
        "auth_enabled": settings.auth_enabled,
        "username": user.username,
        "email": user.email,
        "roles": sorted(user.roles),
        "role_tier": user.role_tier,
        "is_super_admin": user.is_super_admin,
        "is_bi_admin": user.is_bi_admin,
    }
