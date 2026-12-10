import hashlib
import secrets
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.auth import AuthenticatedUser, require_bi_admin
from app.core.config import get_settings
from app.core.database import get_db
from app.models.entities import AuditLog, UserMcpToken

router = APIRouter(
    prefix="/api/v1/mcp",
    tags=["mcp-tokens"],
    dependencies=[Depends(require_bi_admin)],
)


def hash_mcp_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


class McpTokenCreateIn(BaseModel):
    name: str = Field(min_length=1, max_length=128)
    superset_username: str = Field(min_length=1, max_length=128)


class McpTokenOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    superset_username: str
    token_prefix: str
    is_active: bool
    last_used_at: datetime | None
    created_at: datetime


class McpTokenCreatedOut(McpTokenOut):
    token: str
    client_config_snippet: dict[str, Any]


def build_dual_mcp_client_config(octopus_token: str = "<YOUR_OCTOPUS_MCP_TOKEN>") -> dict[str, Any]:
    settings = get_settings()
    return {
        "mcpServers": {
            "octopus-dbt": {
                "url": f"{settings.public_base_url.rstrip('/')}/mcp",
                "headers": {
                    "Authorization": f"Bearer {octopus_token}",
                },
            },
            "superset": {
                "url": settings.superset_mcp_url,
                "headers": {
                    "Authorization": "Bearer <YOUR_SUPERSET_API_KEY_OR_JWT>",
                },
            },
        }
    }


@router.get("/client-config")
def get_client_config_template():
    settings = get_settings()
    return {
        "octopus_mcp_url": f"{settings.public_base_url.rstrip('/')}/mcp",
        "superset_mcp_url": settings.superset_mcp_url,
        "superset_base_url": settings.superset_base_url,
        "client_config_snippet": build_dual_mcp_client_config(),
    }


@router.get("/tokens", response_model=list[McpTokenOut])
def list_tokens(
    db: Session = Depends(get_db),
    user: AuthenticatedUser = Depends(require_bi_admin),
):
    stmt = select(UserMcpToken).order_by(UserMcpToken.id.desc())
    if not user.is_super_admin:
        stmt = stmt.where(UserMcpToken.superset_username == user.username)
    rows = list(db.scalars(stmt).all())
    return [McpTokenOut.model_validate(r) for r in rows]


@router.post("/tokens", response_model=McpTokenCreatedOut, status_code=status.HTTP_201_CREATED)
def create_token(
    payload: McpTokenCreateIn,
    db: Session = Depends(get_db),
    user: AuthenticatedUser = Depends(require_bi_admin),
):
    target_username = payload.superset_username.strip()
    if not user.is_super_admin and target_username != user.username:
        raise HTTPException(
            status_code=403,
            detail="BI Admins can only create MCP tokens for their own Superset username.",
        )
    raw_token = f"oct_{secrets.token_urlsafe(32)}"
    row = UserMcpToken(
        name=payload.name.strip(),
        superset_username=target_username,
        token_prefix=raw_token[:12],
        token_hash=hash_mcp_token(raw_token),
        is_active=True,
    )
    db.add(row)
    db.flush()
    db.add(
        AuditLog(
            actor=row.superset_username,
            action="mcp_token_created",
            target_type="user_mcp_token",
            target_id=str(row.id),
            detail_json={"name": row.name, "token_prefix": row.token_prefix},
        )
    )
    db.commit()
    db.refresh(row)

    out = McpTokenOut.model_validate(row).model_dump()
    return McpTokenCreatedOut(
        **out,
        token=raw_token,
        client_config_snippet=build_dual_mcp_client_config(raw_token),
    )


@router.delete("/tokens/{token_id}", status_code=status.HTTP_204_NO_CONTENT)
def revoke_token(
    token_id: int,
    db: Session = Depends(get_db),
    user: AuthenticatedUser = Depends(require_bi_admin),
):
    row = db.get(UserMcpToken, token_id)
    if not row:
        raise HTTPException(status_code=404, detail=f"MCP token {token_id} not found")
    if not user.is_super_admin and row.superset_username != user.username:
        raise HTTPException(
            status_code=403,
            detail="BI Admins can only revoke their own MCP tokens.",
        )
    row.is_active = False
    db.add(
        AuditLog(
            actor=row.superset_username,
            action="mcp_token_revoked",
            target_type="user_mcp_token",
            target_id=str(row.id),
            detail_json={"name": row.name},
        )
    )
    db.commit()
