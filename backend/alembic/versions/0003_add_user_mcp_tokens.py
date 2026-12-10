"""Add user_mcp_tokens table for per-user MCP authentication

Revision ID: 0003_add_user_mcp_tokens
Revises: 0002_add_project_local_path
Create Date: 2026-12-10
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0003_add_user_mcp_tokens"
down_revision: str | None = "0002_add_project_local_path"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if "user_mcp_tokens" not in inspector.get_table_names():
        op.create_table(
            "user_mcp_tokens",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("name", sa.String(128), nullable=False),
            sa.Column("superset_username", sa.String(128), nullable=False),
            sa.Column("token_prefix", sa.String(24), nullable=False),
            sa.Column("token_hash", sa.String(64), nullable=False, unique=True),
            sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
            sa.Column("last_used_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        )
        op.create_index("ix_user_mcp_tokens_username", "user_mcp_tokens", ["superset_username"])
        op.create_index("ix_user_mcp_tokens_hash", "user_mcp_tokens", ["token_hash"], unique=True)


def downgrade() -> None:
    op.drop_table("user_mcp_tokens")
