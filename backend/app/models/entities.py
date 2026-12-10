from datetime import UTC, datetime
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base


def _utcnow() -> datetime:
    return datetime.now(UTC)


class DbtProject(Base):
    __tablename__ = "dbt_projects"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(128), unique=True, nullable=False)
    description: Mapped[str] = mapped_column(Text, default="", nullable=False)
    adapter_type: Mapped[str] = mapped_column(String(32), default="mysql", nullable=False)
    superset_database_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    connector_type: Mapped[str] = mapped_column(String(32), default="upload", nullable=False)
    local_path: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    connector_config_encrypted: Mapped[str | None] = mapped_column(Text, nullable=True)
    active_snapshot_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey(
            "dbt_snapshots.id", ondelete="SET NULL", use_alter=True, name="fk_active_snapshot"
        ),
        nullable=True,
    )
    sync_cron: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, onupdate=_utcnow, nullable=False
    )

    snapshots: Mapped[list["DbtSnapshot"]] = relationship(
        back_populates="project",
        foreign_keys="DbtSnapshot.project_id",
        cascade="all, delete-orphan",
    )
    layer_rules: Mapped[list["DbtLayerRule"]] = relationship(
        back_populates="project", cascade="all, delete-orphan", order_by="DbtLayerRule.rule_order"
    )
    domain_rules: Mapped[list["DbtDomainRule"]] = relationship(
        back_populates="project", cascade="all, delete-orphan", order_by="DbtDomainRule.rule_order"
    )


class DbtSnapshot(Base):
    __tablename__ = "dbt_snapshots"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    project_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("dbt_projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    trigger_type: Mapped[str] = mapped_column(String(32), default="manual_upload", nullable=False)
    git_commit_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    dbt_version: Mapped[str | None] = mapped_column(String(32), nullable=True)
    manifest_schema_version: Mapped[str | None] = mapped_column(String(128), nullable=True)
    has_manifest: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    has_catalog: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    has_run_results: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="parsing", nullable=False)
    stats_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    parse_errors_json: Mapped[list[dict[str, Any]]] = mapped_column(
        JSON, default=list, nullable=False
    )
    created_by: Mapped[str] = mapped_column(String(128), default="admin", nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, nullable=False
    )

    project: Mapped["DbtProject"] = relationship(
        back_populates="snapshots", foreign_keys=[project_id]
    )
    models: Mapped[list["DbtModel"]] = relationship(
        back_populates="snapshot", cascade="all, delete-orphan"
    )
    sources: Mapped[list["DbtSource"]] = relationship(
        back_populates="snapshot", cascade="all, delete-orphan"
    )
    lineage_edges: Mapped[list["DbtLineageEdge"]] = relationship(
        back_populates="snapshot", cascade="all, delete-orphan"
    )


class DbtLayerRule(Base):
    __tablename__ = "dbt_layer_rules"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    project_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("dbt_projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(64), nullable=False)
    description: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    match_type: Mapped[str] = mapped_column(String(32), nullable=False)
    match_pattern: Mapped[str] = mapped_column(String(255), nullable=False)
    rule_order: Mapped[int] = mapped_column(Integer, default=100, nullable=False)
    reuse_priority: Mapped[int] = mapped_column(Integer, default=50, nullable=False)

    project: Mapped["DbtProject"] = relationship(back_populates="layer_rules")


class DbtDomainRule(Base):
    __tablename__ = "dbt_domain_rules"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    project_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("dbt_projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(64), nullable=False)
    description: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    match_type: Mapped[str] = mapped_column(String(32), nullable=False)
    match_pattern: Mapped[str] = mapped_column(String(255), nullable=False)
    rule_order: Mapped[int] = mapped_column(Integer, default=100, nullable=False)

    project: Mapped["DbtProject"] = relationship(back_populates="domain_rules")


class DbtModel(Base):
    __tablename__ = "dbt_models"
    __table_args__ = (
        UniqueConstraint("snapshot_id", "unique_id", name="uq_dbt_model_snapshot_uid"),
        Index("ix_dbt_models_snapshot_layer", "snapshot_id", "warehouse_layer"),
        Index("ix_dbt_models_snapshot_domain", "snapshot_id", "business_domain"),
        Index("ix_dbt_models_snapshot_fqn", "snapshot_id", "relation_fqn"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    snapshot_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("dbt_snapshots.id", ondelete="CASCADE"), nullable=False, index=True
    )
    unique_id: Mapped[str] = mapped_column(String(255), nullable=False)
    name: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    database_name: Mapped[str] = mapped_column(String(128), default="", nullable=False)
    schema_name: Mapped[str] = mapped_column(String(128), default="", nullable=False)
    alias: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    relation_fqn: Mapped[str] = mapped_column(String(512), default="", nullable=False)
    materialized: Mapped[str] = mapped_column(String(64), default="unknown", nullable=False)
    warehouse_layer: Mapped[str] = mapped_column(String(64), default="Unclassified", nullable=False)
    reuse_priority: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    business_domain: Mapped[str] = mapped_column(String(64), default="General", nullable=False)
    description: Mapped[str] = mapped_column(Text, default="", nullable=False)
    original_file_path: Mapped[str] = mapped_column(String(512), default="", nullable=False)
    tags_json: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    meta_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    tests_json: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list, nullable=False)
    stats_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    last_run_status: Mapped[str | None] = mapped_column(String(32), nullable=True)
    last_run_seconds: Mapped[float | None] = mapped_column(Float, nullable=True)
    source_origin: Mapped[str] = mapped_column(String(64), default="yaml", nullable=False)
    synced_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, nullable=False
    )

    snapshot: Mapped["DbtSnapshot"] = relationship(back_populates="models")
    columns: Mapped[list["DbtColumn"]] = relationship(
        back_populates="model", cascade="all, delete-orphan", order_by="DbtColumn.ordinal_position"
    )


class DbtColumn(Base):
    __tablename__ = "dbt_columns"
    __table_args__ = (
        UniqueConstraint("model_id", "name", name="uq_dbt_column_model_name"),
        Index("ix_dbt_columns_name", "name"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    model_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("dbt_models.id", ondelete="CASCADE"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    ordinal_position: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    data_type: Mapped[str] = mapped_column(String(128), default="", nullable=False)
    description: Mapped[str] = mapped_column(Text, default="", nullable=False)
    tests_json: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    tags_json: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    meta_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    is_pk_like: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    is_nullable: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    is_sensitive: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    source_origin: Mapped[str] = mapped_column(String(64), default="yaml", nullable=False)

    model: Mapped["DbtModel"] = relationship(back_populates="columns")


class DbtSource(Base):
    __tablename__ = "dbt_sources"
    __table_args__ = (
        UniqueConstraint("snapshot_id", "unique_id", name="uq_dbt_source_snapshot_uid"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    snapshot_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("dbt_snapshots.id", ondelete="CASCADE"), nullable=False, index=True
    )
    unique_id: Mapped[str] = mapped_column(String(255), nullable=False)
    source_name: Mapped[str] = mapped_column(String(128), nullable=False)
    table_name: Mapped[str] = mapped_column(String(255), nullable=False)
    database_name: Mapped[str] = mapped_column(String(128), default="", nullable=False)
    schema_name: Mapped[str] = mapped_column(String(128), default="", nullable=False)
    description: Mapped[str] = mapped_column(Text, default="", nullable=False)
    freshness_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    columns_json: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list, nullable=False)
    source_origin: Mapped[str] = mapped_column(String(64), default="yaml", nullable=False)

    snapshot: Mapped["DbtSnapshot"] = relationship(back_populates="sources")


class DbtLineageEdge(Base):
    __tablename__ = "dbt_lineage_edges"
    __table_args__ = (
        UniqueConstraint(
            "snapshot_id", "upstream_unique_id", "downstream_unique_id", name="uq_dbt_lineage_edge"
        ),
        Index("ix_dbt_lineage_upstream", "snapshot_id", "upstream_unique_id"),
        Index("ix_dbt_lineage_downstream", "snapshot_id", "downstream_unique_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    snapshot_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("dbt_snapshots.id", ondelete="CASCADE"), nullable=False
    )
    upstream_unique_id: Mapped[str] = mapped_column(String(255), nullable=False)
    downstream_unique_id: Mapped[str] = mapped_column(String(255), nullable=False)
    edge_type: Mapped[str] = mapped_column(String(32), default="ref", nullable=False)
    confidence: Mapped[str] = mapped_column(String(32), default="manifest_exact", nullable=False)

    snapshot: Mapped["DbtSnapshot"] = relationship(back_populates="lineage_edges")


class DatasetMapping(Base):
    __tablename__ = "dataset_mappings"
    __table_args__ = (
        UniqueConstraint("project_id", "model_unique_id", name="uq_mapping_project_model"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    project_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("dbt_projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    model_unique_id: Mapped[str] = mapped_column(String(255), nullable=False)
    superset_database_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    superset_dataset_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    superset_table_name: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="unmatched", nullable=False)
    confidence: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    locked_columns_json: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    last_writeback_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    updated_by: Mapped[str] = mapped_column(String(128), default="system", nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, onupdate=_utcnow, nullable=False
    )


class DashboardGovernance(Base):
    __tablename__ = "dashboard_governance"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    superset_dashboard_id: Mapped[int] = mapped_column(
        Integer, unique=True, nullable=False, index=True
    )
    title: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    state: Mapped[str] = mapped_column(String(32), default="draft", nullable=False)
    drift_status: Mapped[str] = mapped_column(String(32), default="clean", nullable=False)
    drift_details_json: Mapped[list[dict[str, Any]]] = mapped_column(
        JSON, default=list, nullable=False
    )
    current_release_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    updated_by: Mapped[str] = mapped_column(String(128), default="system", nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, onupdate=_utcnow, nullable=False
    )


class DashboardRelease(Base):
    __tablename__ = "dashboard_releases"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    governance_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("dashboard_governance.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    version_number: Mapped[int] = mapped_column(Integer, nullable=False)
    action: Mapped[str] = mapped_column(String(32), default="publish", nullable=False)
    bound_snapshot_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    superset_bundle_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    prepublish_report_json: Mapped[dict[str, Any]] = mapped_column(
        JSON, default=dict, nullable=False
    )
    created_by: Mapped[str] = mapped_column(String(128), default="admin", nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, nullable=False
    )


class DashboardModelRef(Base):
    __tablename__ = "dashboard_model_refs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    superset_dashboard_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    superset_chart_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    superset_dataset_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    model_unique_id: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    ref_type: Mapped[str] = mapped_column(String(32), default="physical_mapping", nullable=False)
    note: Mapped[str] = mapped_column(Text, default="", nullable=False)


class UserMcpToken(Base):
    __tablename__ = "user_mcp_tokens"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    superset_username: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    token_prefix: Mapped[str] = mapped_column(String(24), nullable=False)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, nullable=False
    )


class PortalFavorite(Base):
    __tablename__ = "portal_favorites"
    __table_args__ = (
        UniqueConstraint("username", "superset_dashboard_id", name="uq_portal_fav_user_dash"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    username: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    superset_dashboard_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, nullable=False
    )


class AuditLog(Base):
    __tablename__ = "audit_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    actor: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    action: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    target_type: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    target_id: Mapped[str] = mapped_column(String(128), default="", nullable=False)
    detail_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, nullable=False
    )
