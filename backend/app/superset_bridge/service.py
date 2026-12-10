from collections import defaultdict
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.dbt_connector.merger import normalize_relation_fqn
from app.models.entities import AuditLog, DatasetMapping, DbtModel, DbtProject
from app.superset_bridge.client import SupersetClient, SupersetClientError, SupersetDatasetSummary


def auto_match_project_datasets(
    db: Session,
    project: DbtProject,
    client: SupersetClient,
    *,
    actor: str = "admin",
) -> dict[str, Any]:
    """Automatically match dbt Data Models to Superset Physical Datasets (1:1).

    Ambiguous (>1 candidate) models are never auto-bound; they are marked
    `ambiguous` and returned for explicit admin confirmation.
    """
    if not project.active_snapshot_id:
        raise SupersetClientError("Project has no active dbt Metadata Snapshot.", status_code=400)

    models = list(
        db.scalars(select(DbtModel).where(DbtModel.snapshot_id == project.active_snapshot_id)).all()
    )
    superset_datasets = client.list_physical_datasets(database_id=project.superset_database_id)

    by_fqn: dict[str, list[SupersetDatasetSummary]] = defaultdict(list)
    by_table: dict[str, list[SupersetDatasetSummary]] = defaultdict(list)
    for ds in superset_datasets:
        fqn = normalize_relation_fqn(project.adapter_type, "", ds.schema, ds.table_name)
        by_fqn[fqn].append(ds)
        by_table[ds.table_name.strip().lower()].append(ds)

    existing_map = {
        m.model_unique_id: m
        for m in db.scalars(
            select(DatasetMapping).where(DatasetMapping.project_id == project.id)
        ).all()
    }

    auto_matched = 0
    preserved_manual = 0
    ambiguous = 0
    unmatched = 0
    ambiguous_items: list[dict[str, Any]] = []

    for model in models:
        mapping = existing_map.get(model.unique_id)
        if not mapping:
            mapping = DatasetMapping(
                project_id=project.id,
                model_unique_id=model.unique_id,
                superset_database_id=project.superset_database_id,
            )
            db.add(mapping)

        if mapping.status == "manual_bound" and mapping.superset_dataset_id is not None:
            preserved_manual += 1
            continue

        candidates = by_fqn.get(model.relation_fqn, [])
        if not candidates and not model.schema_name:
            candidates = by_table.get((model.alias or model.name).strip().lower(), [])

        if len(candidates) == 1:
            ds = candidates[0]
            mapping.superset_dataset_id = ds.id
            mapping.superset_database_id = ds.database_id or project.superset_database_id
            mapping.superset_table_name = (
                f"{ds.schema}.{ds.table_name}" if ds.schema else ds.table_name
            )
            mapping.status = "auto_matched"
            mapping.confidence = 1.0
            mapping.updated_by = actor
            auto_matched += 1
        elif len(candidates) > 1:
            mapping.superset_dataset_id = None
            mapping.status = "ambiguous"
            mapping.confidence = 0.5
            mapping.updated_by = actor
            ambiguous += 1
            ambiguous_items.append(
                {
                    "model_unique_id": model.unique_id,
                    "model_name": model.name,
                    "relation_fqn": model.relation_fqn,
                    "candidates": [
                        {
                            "superset_dataset_id": c.id,
                            "database_id": c.database_id,
                            "schema": c.schema,
                            "table_name": c.table_name,
                        }
                        for c in candidates
                    ],
                }
            )
        else:
            mapping.superset_dataset_id = None
            mapping.status = "unmatched"
            mapping.confidence = 0.0
            mapping.updated_by = actor
            unmatched += 1

    db.add(
        AuditLog(
            actor=actor,
            action="superset_dataset_auto_matched",
            target_type="dbt_project",
            target_id=str(project.id),
            detail_json={
                "auto_matched": auto_matched,
                "preserved_manual": preserved_manual,
                "ambiguous": ambiguous,
                "unmatched": unmatched,
            },
        )
    )
    db.commit()

    return {
        "project_id": project.id,
        "scanned_superset_datasets": len(superset_datasets),
        "auto_matched": auto_matched,
        "preserved_manual": preserved_manual,
        "ambiguous": ambiguous,
        "unmatched": unmatched,
        "ambiguous_items": ambiguous_items,
    }


def create_and_bind_physical_dataset(
    db: Session,
    project: DbtProject,
    model_unique_id: str,
    client: SupersetClient,
    *,
    database_id: int | None = None,
    actor: str = "admin",
) -> DatasetMapping:
    if not project.active_snapshot_id:
        raise SupersetClientError("Project has no active dbt Metadata Snapshot.", status_code=400)

    target_db_id = database_id or project.superset_database_id
    if not target_db_id:
        raise SupersetClientError(
            "Target superset_database_id is required to create a Physical Dataset.", status_code=400
        )

    model = db.scalars(
        select(DbtModel).where(
            DbtModel.snapshot_id == project.active_snapshot_id,
            DbtModel.unique_id == model_unique_id,
        )
    ).first()
    if not model:
        raise SupersetClientError(f"Model '{model_unique_id}' not found.", status_code=404)

    table_name = model.alias or model.name
    created = client.create_physical_dataset(
        database_id=target_db_id,
        schema=model.schema_name,
        table_name=table_name,
    )
    new_dataset_id = int(created.get("id") or (created.get("result") or {}).get("id"))

    mapping = db.scalars(
        select(DatasetMapping).where(
            DatasetMapping.project_id == project.id,
            DatasetMapping.model_unique_id == model_unique_id,
        )
    ).first()
    if not mapping:
        mapping = DatasetMapping(project_id=project.id, model_unique_id=model_unique_id)
        db.add(mapping)

    mapping.superset_database_id = target_db_id
    mapping.superset_dataset_id = new_dataset_id
    mapping.superset_table_name = (
        f"{model.schema_name}.{table_name}" if model.schema_name else table_name
    )
    mapping.status = "auto_matched"
    mapping.confidence = 1.0
    mapping.updated_by = actor

    db.add(
        AuditLog(
            actor=actor,
            action="superset_physical_dataset_created",
            target_type="dbt_model",
            target_id=model_unique_id,
            detail_json={"superset_dataset_id": new_dataset_id, "database_id": target_db_id},
        )
    )
    db.commit()
    db.refresh(mapping)
    return mapping


def writeback_dbt_descriptions(
    db: Session,
    project: DbtProject,
    client: SupersetClient,
    *,
    model_unique_ids: list[str] | None = None,
    dry_run: bool = False,
    actor: str = "admin",
) -> dict[str, Any]:
    if not project.active_snapshot_id:
        raise SupersetClientError("Project has no active dbt Metadata Snapshot.", status_code=400)

    mapping_query = select(DatasetMapping).where(
        DatasetMapping.project_id == project.id,
        DatasetMapping.superset_dataset_id.is_not(None),
        DatasetMapping.status.in_(["auto_matched", "manual_bound"]),
    )
    if model_unique_ids:
        mapping_query = mapping_query.where(DatasetMapping.model_unique_id.in_(model_unique_ids))

    mappings = list(db.scalars(mapping_query).all())
    models_by_uid = {
        m.unique_id: m
        for m in db.scalars(
            select(DbtModel)
            .options(selectinload(DbtModel.columns))
            .where(DbtModel.snapshot_id == project.active_snapshot_id)
        ).all()
    }

    items: list[dict[str, Any]] = []
    now = datetime.now(UTC)

    for mapping in mappings:
        model = models_by_uid.get(mapping.model_unique_id)
        if not model or mapping.superset_dataset_id is None:
            continue
        col_docs = {c.name: c.description for c in model.columns if c.description.strip()}
        locked = set(mapping.locked_columns_json or [])
        result = client.update_dataset_descriptions(
            mapping.superset_dataset_id,
            model_description=model.description,
            column_descriptions=col_docs,
            locked_columns=locked,
            dry_run=dry_run,
        )
        if not dry_run and (result["model_description_updated"] or result["updated_columns"]):
            mapping.last_writeback_at = now
            mapping.updated_by = actor
        items.append(
            {
                "model_unique_id": model.unique_id,
                "model_name": model.name,
                **result,
            }
        )

    if not dry_run:
        db.add(
            AuditLog(
                actor=actor,
                action="superset_descriptions_writeback",
                target_type="dbt_project",
                target_id=str(project.id),
                detail_json={"processed_models": len(items)},
            )
        )
        db.commit()

    return {"project_id": project.id, "dry_run": dry_run, "results": items}


def update_mapping_locks(
    db: Session,
    project: DbtProject,
    model_unique_id: str,
    locked_columns: list[str],
    *,
    actor: str = "admin",
) -> DatasetMapping:
    mapping = db.scalars(
        select(DatasetMapping).where(
            DatasetMapping.project_id == project.id,
            DatasetMapping.model_unique_id == model_unique_id,
        )
    ).first()
    if not mapping:
        raise SupersetClientError(f"Mapping for '{model_unique_id}' not found.", status_code=404)
    mapping.locked_columns_json = sorted({c.strip() for c in locked_columns if c.strip()})
    mapping.updated_by = actor
    db.commit()
    db.refresh(mapping)
    return mapping


def check_db_vs_dbt_schema_drift(
    db: Session,
    project: DbtProject,
    client: SupersetClient,
) -> dict[str, Any]:
    """Compare live Superset Physical Dataset columns against active dbt Metadata Snapshot."""
    if not project.active_snapshot_id:
        raise SupersetClientError("Project has no active dbt Metadata Snapshot.", status_code=400)

    mappings = list(
        db.scalars(
            select(DatasetMapping).where(
                DatasetMapping.project_id == project.id,
                DatasetMapping.superset_dataset_id.is_not(None),
                DatasetMapping.status.in_(["auto_matched", "manual_bound"]),
            )
        ).all()
    )
    models_by_uid = {
        m.unique_id: m
        for m in db.scalars(
            select(DbtModel)
            .options(selectinload(DbtModel.columns))
            .where(DbtModel.snapshot_id == project.active_snapshot_id)
        ).all()
    }

    diffs: list[dict[str, Any]] = []
    drifted_models = 0
    for mapping in mappings:
        model = models_by_uid.get(mapping.model_unique_id)
        if not model or mapping.superset_dataset_id is None:
            continue
        ds = client.get_dataset(mapping.superset_dataset_id)
        db_cols = {
            str(c.get("column_name") or "").lower()
            for c in (ds.get("columns") or [])
            if c.get("column_name")
        }
        dbt_cols = {c.name.lower() for c in model.columns}
        missing_in_db = sorted(dbt_cols - db_cols)
        undocumented_in_dbt = sorted(db_cols - dbt_cols)
        is_drifted = bool(missing_in_db or undocumented_in_dbt)
        if is_drifted:
            drifted_models += 1
        diffs.append(
            {
                "model_unique_id": model.unique_id,
                "model_name": model.name,
                "superset_dataset_id": mapping.superset_dataset_id,
                "is_drifted": is_drifted,
                "missing_in_db": missing_in_db,
                "undocumented_in_dbt": undocumented_in_dbt,
            }
        )

    return {
        "project_id": project.id,
        "checked_models": len(diffs),
        "drifted_models": drifted_models,
        "items": diffs,
    }
