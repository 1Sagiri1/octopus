"""Add local_path column to dbt_projects

Revision ID: 0002_add_project_local_path
Revises: 0001_initial_schema
Create Date: 2026-12-10
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0002_add_project_local_path"
down_revision: str | None = "0001_initial_schema"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    cols = {c["name"] for c in inspector.get_columns("dbt_projects")}
    if "local_path" not in cols:
        op.add_column("dbt_projects", sa.Column("local_path", sa.String(1024), nullable=True))


def downgrade() -> None:
    op.drop_column("dbt_projects", "local_path")
