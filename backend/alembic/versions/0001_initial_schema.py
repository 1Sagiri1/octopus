"""Initial Octopus metadata and governance schema

Revision ID: 0001_initial_schema
Revises:
Create Date: 2026-12-10
"""

from collections.abc import Sequence

from alembic import op

from app.core.database import Base
from app.models import entities  # noqa: F401

revision: str = "0001_initial_schema"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    bind = op.get_bind()
    Base.metadata.create_all(bind=bind)

    if bind.dialect.name == "postgresql":
        op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")
        op.execute(
            "CREATE INDEX IF NOT EXISTS ix_dbt_models_name_trgm "
            "ON dbt_models USING gin (name gin_trgm_ops)"
        )
        op.execute(
            "CREATE INDEX IF NOT EXISTS ix_dbt_models_desc_trgm "
            "ON dbt_models USING gin (description gin_trgm_ops)"
        )
        op.execute(
            "CREATE INDEX IF NOT EXISTS ix_dbt_columns_desc_trgm "
            "ON dbt_columns USING gin (description gin_trgm_ops)"
        )


def downgrade() -> None:
    bind = op.get_bind()
    Base.metadata.drop_all(bind=bind)
