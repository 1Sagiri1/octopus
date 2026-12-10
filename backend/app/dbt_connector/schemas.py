from dataclasses import dataclass, field
from typing import Any


@dataclass
class ParseErrorItem:
    file_path: str
    message: str
    severity: str = "error"  # error | warning

    def to_dict(self) -> dict[str, Any]:
        return {
            "file_path": self.file_path,
            "message": self.message,
            "severity": self.severity,
        }


@dataclass
class ParsedColumn:
    name: str
    ordinal_position: int = 0
    data_type: str = ""
    description: str = ""
    tests: list[str] = field(default_factory=list)
    tags: list[str] = field(default_factory=list)
    meta: dict[str, Any] = field(default_factory=dict)
    is_pk_like: bool = False
    is_nullable: bool = True
    is_sensitive: bool = False
    source_origin: str = "yaml"


@dataclass
class ParsedModel:
    unique_id: str
    name: str
    database_name: str = ""
    schema_name: str = ""
    alias: str = ""
    relation_fqn: str = ""
    materialized: str = "unknown"
    description: str = ""
    original_file_path: str = ""
    tags: list[str] = field(default_factory=list)
    meta: dict[str, Any] = field(default_factory=dict)
    tests: list[dict[str, Any]] = field(default_factory=list)
    stats: dict[str, Any] = field(default_factory=dict)
    columns: dict[str, ParsedColumn] = field(default_factory=dict)
    last_run_status: str | None = None
    last_run_seconds: float | None = None
    source_origin: str = "yaml"


@dataclass
class ParsedSource:
    unique_id: str
    source_name: str
    table_name: str
    database_name: str = ""
    schema_name: str = ""
    description: str = ""
    freshness: dict[str, Any] = field(default_factory=dict)
    columns: list[dict[str, Any]] = field(default_factory=list)
    source_origin: str = "yaml"


@dataclass
class ParsedEdge:
    upstream_unique_id: str
    downstream_unique_id: str
    edge_type: str = "ref"  # ref | source
    confidence: str = "manifest_exact"  # manifest_exact | sql_heuristic


@dataclass
class ParsedProjectBundle:
    dbt_version: str | None = None
    manifest_schema_version: str | None = None
    project_name: str = "dbt_project"
    has_manifest: bool = False
    has_catalog: bool = False
    has_run_results: bool = False
    models: dict[str, ParsedModel] = field(default_factory=dict)
    sources: dict[str, ParsedSource] = field(default_factory=dict)
    edges: list[ParsedEdge] = field(default_factory=list)
    errors: list[ParseErrorItem] = field(default_factory=list)
