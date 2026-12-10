from collections import Counter
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.security import (
    ALLOWED_EXTENSIONS,
    SecurityValidationError,
    extract_zip_safely,
    sanitize_relative_path,
)
from app.dbt_connector.merger import parse_and_merge_dbt_files
from app.metadata_catalog.rules import classify_domain, classify_layer
from app.models.entities import (
    AuditLog,
    DatasetMapping,
    DbtColumn,
    DbtLineageEdge,
    DbtModel,
    DbtProject,
    DbtSnapshot,
    DbtSource,
)


def collect_uploaded_files(raw_files: list[tuple[str, bytes]]) -> dict[str, bytes]:
    """Normalize uploaded single files and ZIP archives into one flat safe map."""
    settings = get_settings()
    collected: dict[str, bytes] = {}
    total_bytes = 0

    for filename, content in raw_files:
        if not filename:
            continue
        ext = Path(filename).suffix.lower()
        if ext == ".zip":
            zip_files = extract_zip_safely(
                content,
                max_total_bytes=settings.max_upload_bytes,
                max_files=settings.max_zip_files,
            )
            for rel_path, data in zip_files.items():
                total_bytes += len(data)
                if total_bytes > settings.max_upload_bytes:
                    raise SecurityValidationError("Total uploaded file payload exceeds limit.")
                collected[rel_path] = data
        else:
            rel_path = sanitize_relative_path(filename)
            if ext not in ALLOWED_EXTENSIONS:
                raise SecurityValidationError(
                    f"Unsupported file extension '{ext}' for '{filename}'. "
                    f"Allowed: {', '.join(sorted(ALLOWED_EXTENSIONS | {'.zip'}))}"
                )
            total_bytes += len(content)
            if total_bytes > settings.max_upload_bytes:
                raise SecurityValidationError("Total uploaded file payload exceeds limit.")
            collected[rel_path] = content

    if not collected:
        raise SecurityValidationError("No supported dbt files (.yml/.yaml/.json/.sql/.zip) found.")

    return collected


def ingest_dbt_files(
    db: Session,
    project: DbtProject,
    files: dict[str, bytes],
    *,
    trigger_type: str = "manual_upload",
    git_commit_hash: str | None = None,
    actor: str = "admin",
) -> DbtSnapshot:
    """Parse, merge, classify, and persist an immutable dbt Metadata Snapshot.

    Atomically switches project.active_snapshot_id ONLY when parsing succeeds
    with at least one model or source; otherwise records a failed snapshot and
    preserves the existing active snapshot (ADR-0005).
    """
    settings = get_settings()
    bundle = parse_and_merge_dbt_files(
        files,
        adapter_type=project.adapter_type,
        max_yaml_bytes=settings.max_single_yaml_bytes,
    )

    has_content = bool(bundle.models or bundle.sources)
    status = "ready" if has_content else "failed"

    snapshot = DbtSnapshot(
        project_id=project.id,
        trigger_type=trigger_type,
        git_commit_hash=git_commit_hash,
        dbt_version=bundle.dbt_version,
        manifest_schema_version=bundle.manifest_schema_version,
        has_manifest=bundle.has_manifest,
        has_catalog=bundle.has_catalog,
        has_run_results=bundle.has_run_results,
        status=status,
        parse_errors_json=[e.to_dict() for e in bundle.errors],
        created_by=actor,
    )
    db.add(snapshot)
    db.flush()

    layer_counts: Counter[str] = Counter()
    domain_counts: Counter[str] = Counter()
    total_columns = 0
    documented_models = 0
    documented_columns = 0

    existing_mappings = {
        m.model_unique_id: m
        for m in db.query(DatasetMapping).filter(DatasetMapping.project_id == project.id).all()
    }

    for parsed_model in bundle.models.values():
        layer_name, reuse_priority = classify_layer(parsed_model, project.layer_rules)
        domain_name = classify_domain(parsed_model, project.domain_rules)

        layer_counts[layer_name] += 1
        domain_counts[domain_name] += 1
        if parsed_model.description.strip():
            documented_models += 1

        db_model = DbtModel(
            snapshot_id=snapshot.id,
            unique_id=parsed_model.unique_id,
            name=parsed_model.name,
            database_name=parsed_model.database_name,
            schema_name=parsed_model.schema_name,
            alias=parsed_model.alias,
            relation_fqn=parsed_model.relation_fqn,
            materialized=parsed_model.materialized,
            warehouse_layer=layer_name,
            reuse_priority=reuse_priority,
            business_domain=domain_name,
            description=parsed_model.description,
            original_file_path=parsed_model.original_file_path,
            tags_json=parsed_model.tags,
            meta_json=parsed_model.meta,
            tests_json=parsed_model.tests,
            stats_json=parsed_model.stats,
            last_run_status=parsed_model.last_run_status,
            last_run_seconds=parsed_model.last_run_seconds,
            source_origin=parsed_model.source_origin,
        )
        db.add(db_model)
        db.flush()

        for col in sorted(
            parsed_model.columns.values(), key=lambda c: (c.ordinal_position, c.name)
        ):
            total_columns += 1
            if col.description.strip():
                documented_columns += 1
            db.add(
                DbtColumn(
                    model_id=db_model.id,
                    name=col.name,
                    ordinal_position=col.ordinal_position,
                    data_type=col.data_type,
                    description=col.description,
                    tests_json=col.tests,
                    tags_json=col.tags,
                    meta_json=col.meta,
                    is_pk_like=col.is_pk_like,
                    is_nullable=col.is_nullable,
                    is_sensitive=col.is_sensitive,
                    source_origin=col.source_origin,
                )
            )

        # Ensure an unmatched mapping stub exists so Phase 1/2 mapping UI shows all models
        if parsed_model.unique_id not in existing_mappings:
            db.add(
                DatasetMapping(
                    project_id=project.id,
                    model_unique_id=parsed_model.unique_id,
                    superset_database_id=project.superset_database_id,
                    status="unmatched",
                    confidence=0.0,
                    updated_by=actor,
                )
            )

    for parsed_src in bundle.sources.values():
        db.add(
            DbtSource(
                snapshot_id=snapshot.id,
                unique_id=parsed_src.unique_id,
                source_name=parsed_src.source_name,
                table_name=parsed_src.table_name,
                database_name=parsed_src.database_name,
                schema_name=parsed_src.schema_name,
                description=parsed_src.description,
                freshness_json=parsed_src.freshness,
                columns_json=parsed_src.columns,
                source_origin=parsed_src.source_origin,
            )
        )

    for edge in bundle.edges:
        db.add(
            DbtLineageEdge(
                snapshot_id=snapshot.id,
                upstream_unique_id=edge.upstream_unique_id,
                downstream_unique_id=edge.downstream_unique_id,
                edge_type=edge.edge_type,
                confidence=edge.confidence,
            )
        )

    model_count = len(bundle.models)
    stats: dict[str, Any] = {
        "model_count": model_count,
        "column_count": total_columns,
        "source_count": len(bundle.sources),
        "edge_count": len(bundle.edges),
        "error_count": len(bundle.errors),
        "layer_counts": dict(layer_counts),
        "domain_counts": dict(domain_counts),
        "model_doc_coverage": round(documented_models / model_count, 4) if model_count else 0.0,
        "column_doc_coverage": round(documented_columns / total_columns, 4)
        if total_columns
        else 0.0,
    }
    snapshot.stats_json = stats

    if status == "ready":
        project.active_snapshot_id = snapshot.id

    db.add(
        AuditLog(
            actor=actor,
            action="dbt_snapshot_ingested",
            target_type="dbt_project",
            target_id=str(project.id),
            detail_json={
                "snapshot_id": snapshot.id,
                "status": status,
                "trigger_type": trigger_type,
                "git_commit_hash": git_commit_hash,
                "stats": stats,
            },
        )
    )
    db.commit()
    db.refresh(snapshot)

    if status == "ready":
        from app.governance.service import detect_drift_across_published_dashboards

        detect_drift_across_published_dashboards(db, actor=actor)

    return snapshot
