"""Add portal_favorites table for Business BI Portal

Revision ID: 0004_add_portal_favorites
Revises: 0003_add_user_mcp_tokens
Create Date: 2026-12-10
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0004_add_portal_favorites"
down_revision: str | None = "0003_add_user_mcp_tokens"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if "portal_favorites" not in inspector.get_table_names():
        op.create_table(
            "portal_favorites",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("username", sa.String(128), nullable=False),
            sa.Column("superset_dashboard_id", sa.Integer(), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.UniqueConstraint("username", "superset_dashboard_id", name="uq_portal_fav_user_dash"),
        )
        op.create_index("ix_portal_favorites_username", "portal_favorites", ["username"])


def downgrade() -> None:
    op.drop_table("portal_favorites")
