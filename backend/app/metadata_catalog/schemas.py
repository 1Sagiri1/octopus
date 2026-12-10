from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class LayerRuleIn(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    description: str = ""
    match_type: str = Field(pattern="^(manual_override|meta_key|tag|path_regex|name_regex)$")
    match_pattern: str = Field(min_length=1, max_length=255)
    rule_order: int = 100
    reuse_priority: int = Field(default=50, ge=0, le=1000)


class LayerRuleOut(LayerRuleIn):
    model_config = ConfigDict(from_attributes=True)
    id: int


class DomainRuleIn(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    description: str = ""
    match_type: str = Field(pattern="^(manual_override|meta_key|tag|path_regex|name_regex)$")
    match_pattern: str = Field(min_length=1, max_length=255)
    rule_order: int = 100


class DomainRuleOut(DomainRuleIn):
    model_config = ConfigDict(from_attributes=True)
    id: int


class ProjectCreate(BaseModel):
    name: str = Field(min_length=1, max_length=128)
    description: str = ""
    adapter_type: str = Field(
        default="clickhouse", pattern="^(clickhouse|mysql|postgres|postgresql)$"
    )
    superset_database_id: int | None = None
    connector_type: str = Field(default="upload", pattern="^(upload|git|local_ro)$")
    local_path: str | None = Field(default=None, max_length=1024)
    sync_cron: str | None = None


class ProjectUpdate(BaseModel):
    description: str | None = None
    superset_database_id: int | None = None
    connector_type: str | None = Field(default=None, pattern="^(upload|git|local_ro)$")
    local_path: str | None = Field(default=None, max_length=1024)
    sync_cron: str | None = None


class LocalSyncIn(BaseModel):
    local_path: str | None = Field(default=None, max_length=1024)
    actor: str = "admin"


class SnapshotSummaryOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    project_id: int
    trigger_type: str
    git_commit_hash: str | None
    dbt_version: str | None
    manifest_schema_version: str | None
    has_manifest: bool
    has_catalog: bool
    has_run_results: bool
    status: str
    stats_json: dict[str, Any]
    parse_errors_json: list[dict[str, Any]]
    created_by: str
    created_at: datetime


class ProjectOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    description: str
    adapter_type: str
    superset_database_id: int | None
    connector_type: str
    local_path: str | None = None
    active_snapshot_id: int | None
    sync_cron: str | None
    created_at: datetime
    updated_at: datetime
    active_snapshot: SnapshotSummaryOut | None = None


class ColumnOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    ordinal_position: int
    data_type: str
    description: str
    tests_json: list[str]
    tags_json: list[str]
    meta_json: dict[str, Any]
    is_pk_like: bool
    is_nullable: bool
    is_sensitive: bool
    source_origin: str


class DatasetMappingOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    project_id: int
    model_unique_id: str
    superset_database_id: int | None
    superset_dataset_id: int | None
    superset_table_name: str
    status: str
    confidence: float
    locked_columns_json: list[str]
    last_writeback_at: datetime | None
    updated_by: str
    updated_at: datetime


class DatasetMappingBindIn(BaseModel):
    superset_dataset_id: int
    superset_table_name: str
    superset_database_id: int | None = None
    locked_columns_json: list[str] = Field(default_factory=list)


class ModelSummaryOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    snapshot_id: int
    unique_id: str
    name: str
    database_name: str
    schema_name: str
    alias: str
    relation_fqn: str
    materialized: str
    warehouse_layer: str
    reuse_priority: int
    business_domain: str
    description: str
    original_file_path: str
    tags_json: list[str]
    last_run_status: str | None
    source_origin: str
    column_count: int = 0
    mapping_status: str = "unmatched"
    superset_dataset_id: int | None = None


class ModelDetailOut(ModelSummaryOut):
    meta_json: dict[str, Any]
    tests_json: list[dict[str, Any]]
    stats_json: dict[str, Any]
    last_run_seconds: float | None
    synced_at: datetime
    columns: list[ColumnOut]
    mapping: DatasetMappingOut | None = None


class LineageNodeOut(BaseModel):
    unique_id: str
    node_type: str  # model | source | external
    name: str
    warehouse_layer: str = ""
    business_domain: str = ""
    description: str = ""
    depth: int = 0
    direction: str = "center"  # center | upstream | downstream


class LineageEdgeOut(BaseModel):
    upstream_unique_id: str
    downstream_unique_id: str
    edge_type: str
    confidence: str


class LineageGraphOut(BaseModel):
    center_unique_id: str
    nodes: list[LineageNodeOut]
    edges: list[LineageEdgeOut]


class CatalogOverviewOut(BaseModel):
    project_id: int
    snapshot_id: int
    model_count: int
    column_count: int
    source_count: int
    edge_count: int
    model_doc_coverage: float
    column_doc_coverage: float
    layers: list[dict[str, Any]]
    domains: list[dict[str, Any]]
