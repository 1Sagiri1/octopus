from typing import Any

from sqlalchemy import func, or_, select, text
from sqlalchemy.orm import Session, selectinload

from app.metadata_catalog.rules import DEFAULT_DOMAIN_RULES, DEFAULT_LAYER_RULES
from app.metadata_catalog.schemas import (
    DatasetMappingBindIn,
    DomainRuleIn,
    LayerRuleIn,
    LineageEdgeOut,
    LineageGraphOut,
    LineageNodeOut,
    ProjectCreate,
    ProjectUpdate,
)
from app.models.entities import (
    AuditLog,
    DatasetMapping,
    DbtColumn,
    DbtDomainRule,
    DbtLayerRule,
    DbtModel,
    DbtProject,
    DbtSnapshot,
    DbtSource,
)


def create_project(db: Session, payload: ProjectCreate, *, actor: str = "admin") -> DbtProject:
    project = DbtProject(
        name=payload.name.strip(),
        description=payload.description.strip(),
        adapter_type=payload.adapter_type,
        superset_database_id=payload.superset_database_id,
        connector_type=payload.connector_type,
        local_path=payload.local_path.strip() if payload.local_path else None,
        sync_cron=payload.sync_cron,
    )
    db.add(project)
    db.flush()

    for rule in DEFAULT_LAYER_RULES:
        db.add(DbtLayerRule(project_id=project.id, **rule))
    for rule in DEFAULT_DOMAIN_RULES:
        db.add(DbtDomainRule(project_id=project.id, **rule))

    db.add(
        AuditLog(
            actor=actor,
            action="dbt_project_created",
            target_type="dbt_project",
            target_id=str(project.id),
            detail_json={"name": project.name, "adapter_type": project.adapter_type},
        )
    )
    db.commit()
    db.refresh(project)
    return project


def update_project(
    db: Session, project: DbtProject, payload: ProjectUpdate, *, actor: str = "admin"
) -> DbtProject:
    if payload.description is not None:
        project.description = payload.description.strip()
    if payload.superset_database_id is not None:
        project.superset_database_id = payload.superset_database_id
    if payload.connector_type is not None:
        project.connector_type = payload.connector_type
    if payload.local_path is not None:
        project.local_path = payload.local_path.strip() or None
    if payload.sync_cron is not None:
        project.sync_cron = payload.sync_cron.strip() or None

    db.add(
        AuditLog(
            actor=actor,
            action="dbt_project_updated",
            target_type="dbt_project",
            target_id=str(project.id),
            detail_json={
                "connector_type": project.connector_type,
                "local_path": project.local_path,
            },
        )
    )
    db.commit()
    db.refresh(project)
    return project


def replace_layer_rules(
    db: Session, project: DbtProject, rules: list[LayerRuleIn], *, actor: str = "admin"
) -> list[DbtLayerRule]:
    db.query(DbtLayerRule).filter(DbtLayerRule.project_id == project.id).delete()
    created: list[DbtLayerRule] = []
    for item in rules:
        row = DbtLayerRule(project_id=project.id, **item.model_dump())
        db.add(row)
        created.append(row)
    db.add(
        AuditLog(
            actor=actor,
            action="dbt_layer_rules_updated",
            target_type="dbt_project",
            target_id=str(project.id),
            detail_json={"rule_count": len(created)},
        )
    )
    db.commit()
    for row in created:
        db.refresh(row)
    return created


def replace_domain_rules(
    db: Session, project: DbtProject, rules: list[DomainRuleIn], *, actor: str = "admin"
) -> list[DbtDomainRule]:
    db.query(DbtDomainRule).filter(DbtDomainRule.project_id == project.id).delete()
    created: list[DbtDomainRule] = []
    for item in rules:
        row = DbtDomainRule(project_id=project.id, **item.model_dump())
        db.add(row)
        created.append(row)
    db.commit()
    for row in created:
        db.refresh(row)
    return created


def get_catalog_overview(db: Session, project: DbtProject) -> dict[str, Any] | None:
    if not project.active_snapshot_id:
        return None
    snapshot = db.get(DbtSnapshot, project.active_snapshot_id)
    if not snapshot:
        return None

    layer_rows = (
        db.query(
            DbtModel.warehouse_layer,
            func.max(DbtModel.reuse_priority).label("reuse_priority"),
            func.count(DbtModel.id).label("count"),
        )
        .filter(DbtModel.snapshot_id == snapshot.id)
        .group_by(DbtModel.warehouse_layer)
        .order_by(func.max(DbtModel.reuse_priority).desc(), DbtModel.warehouse_layer.asc())
        .all()
    )
    domain_rows = (
        db.query(DbtModel.business_domain, func.count(DbtModel.id).label("count"))
        .filter(DbtModel.snapshot_id == snapshot.id)
        .group_by(DbtModel.business_domain)
        .order_by(func.count(DbtModel.id).desc(), DbtModel.business_domain.asc())
        .all()
    )

    stats = snapshot.stats_json or {}
    return {
        "project_id": project.id,
        "snapshot_id": snapshot.id,
        "model_count": stats.get("model_count", 0),
        "column_count": stats.get("column_count", 0),
        "source_count": stats.get("source_count", 0),
        "edge_count": stats.get("edge_count", 0),
        "model_doc_coverage": stats.get("model_doc_coverage", 0.0),
        "column_doc_coverage": stats.get("column_doc_coverage", 0.0),
        "layers": [
            {"name": r.warehouse_layer, "reuse_priority": r.reuse_priority, "count": r.count}
            for r in layer_rows
        ],
        "domains": [{"name": r.business_domain, "count": r.count} for r in domain_rows],
    }


def search_models(
    db: Session,
    project: DbtProject,
    *,
    query: str | None = None,
    layer: str | None = None,
    domain: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> list[dict[str, Any]]:
    if not project.active_snapshot_id:
        return []

    stmt = (
        select(DbtModel)
        .options(selectinload(DbtModel.columns))
        .where(DbtModel.snapshot_id == project.active_snapshot_id)
    )

    if layer:
        stmt = stmt.where(DbtModel.warehouse_layer == layer)
    if domain:
        stmt = stmt.where(DbtModel.business_domain == domain)

    if query and query.strip():
        tokens = [t.strip() for t in query.strip().split() if t.strip()]
        for token in tokens:
            like_pattern = f"%{token}%"
            col_exists = (
                select(DbtColumn.id)
                .where(
                    DbtColumn.model_id == DbtModel.id,
                    or_(
                        DbtColumn.name.ilike(like_pattern),
                        DbtColumn.description.ilike(like_pattern),
                    ),
                )
                .exists()
            )
            stmt = stmt.where(
                or_(
                    DbtModel.name.ilike(like_pattern),
                    DbtModel.alias.ilike(like_pattern),
                    DbtModel.description.ilike(like_pattern),
                    DbtModel.business_domain.ilike(like_pattern),
                    col_exists,
                )
            )

    stmt = (
        stmt.order_by(DbtModel.reuse_priority.desc(), DbtModel.name.asc())
        .limit(min(limit, 200))
        .offset(max(offset, 0))
    )
    models = list(db.scalars(stmt).all())

    mappings = {
        m.model_unique_id: m
        for m in db.query(DatasetMapping).filter(DatasetMapping.project_id == project.id).all()
    }

    results: list[dict[str, Any]] = []
    for m in models:
        mapping = mappings.get(m.unique_id)
        results.append(
            {
                "id": m.id,
                "snapshot_id": m.snapshot_id,
                "unique_id": m.unique_id,
                "name": m.name,
                "database_name": m.database_name,
                "schema_name": m.schema_name,
                "alias": m.alias,
                "relation_fqn": m.relation_fqn,
                "materialized": m.materialized,
                "warehouse_layer": m.warehouse_layer,
                "reuse_priority": m.reuse_priority,
                "business_domain": m.business_domain,
                "description": m.description,
                "original_file_path": m.original_file_path,
                "tags_json": m.tags_json,
                "last_run_status": m.last_run_status,
                "source_origin": m.source_origin,
                "column_count": len(m.columns),
                "mapping_status": mapping.status if mapping else "unmatched",
                "superset_dataset_id": mapping.superset_dataset_id if mapping else None,
            }
        )
    return results


def get_model_detail(db: Session, project: DbtProject, unique_id: str) -> dict[str, Any] | None:
    if not project.active_snapshot_id:
        return None
    model = db.scalars(
        select(DbtModel)
        .options(selectinload(DbtModel.columns))
        .where(
            DbtModel.snapshot_id == project.active_snapshot_id,
            DbtModel.unique_id == unique_id,
        )
    ).first()
    if not model:
        return None

    mapping = (
        db.query(DatasetMapping)
        .filter(
            DatasetMapping.project_id == project.id,
            DatasetMapping.model_unique_id == unique_id,
        )
        .first()
    )

    return {
        "id": model.id,
        "snapshot_id": model.snapshot_id,
        "unique_id": model.unique_id,
        "name": model.name,
        "database_name": model.database_name,
        "schema_name": model.schema_name,
        "alias": model.alias,
        "relation_fqn": model.relation_fqn,
        "materialized": model.materialized,
        "warehouse_layer": model.warehouse_layer,
        "reuse_priority": model.reuse_priority,
        "business_domain": model.business_domain,
        "description": model.description,
        "original_file_path": model.original_file_path,
        "tags_json": model.tags_json,
        "meta_json": model.meta_json,
        "tests_json": model.tests_json,
        "stats_json": model.stats_json,
        "last_run_status": model.last_run_status,
        "last_run_seconds": model.last_run_seconds,
        "source_origin": model.source_origin,
        "synced_at": model.synced_at,
        "column_count": len(model.columns),
        "columns": model.columns,
        "mapping_status": mapping.status if mapping else "unmatched",
        "superset_dataset_id": mapping.superset_dataset_id if mapping else None,
        "mapping": mapping,
    }


def get_model_lineage(
    db: Session,
    project: DbtProject,
    center_unique_id: str,
    *,
    direction: str = "both",
    depth: int = 3,
) -> LineageGraphOut:
    """Query upstream/downstream DAG using portable SQL WITH RECURSIVE CTEs."""
    depth = max(1, min(depth, 10))
    snapshot_id = project.active_snapshot_id
    if not snapshot_id:
        return LineageGraphOut(center_unique_id=center_unique_id, nodes=[], edges=[])

    node_depths: dict[str, tuple[int, str]] = {center_unique_id: (0, "center")}
    collected_edges: dict[tuple[str, str], LineageEdgeOut] = {}

    if direction in ("upstream", "both"):
        rows = db.execute(
            text(
                """
                WITH RECURSIVE up(uid, child_uid, edge_type, confidence, lvl) AS (
                    SELECT upstream_unique_id, downstream_unique_id, edge_type, confidence, 1
                    FROM dbt_lineage_edges
                    WHERE snapshot_id = :sid AND downstream_unique_id = :center
                    UNION ALL
                    SELECT
                        e.upstream_unique_id,
                        e.downstream_unique_id,
                        e.edge_type,
                        e.confidence,
                        u.lvl + 1
                    FROM dbt_lineage_edges e
                    JOIN up u ON e.downstream_unique_id = u.uid
                    WHERE e.snapshot_id = :sid AND u.lvl < :max_depth
                )
                SELECT DISTINCT uid, child_uid, edge_type, confidence, lvl FROM up
                """
            ),
            {"sid": snapshot_id, "center": center_unique_id, "max_depth": depth},
        ).fetchall()
        for uid, child_uid, edge_type, confidence, lvl in rows:
            collected_edges[(uid, child_uid)] = LineageEdgeOut(
                upstream_unique_id=uid,
                downstream_unique_id=child_uid,
                edge_type=edge_type,
                confidence=confidence,
            )
            if uid not in node_depths or lvl < node_depths[uid][0]:
                node_depths[uid] = (lvl, "upstream")

    if direction in ("downstream", "both"):
        rows = db.execute(
            text(
                """
                WITH RECURSIVE down(uid, parent_uid, edge_type, confidence, lvl) AS (
                    SELECT downstream_unique_id, upstream_unique_id, edge_type, confidence, 1
                    FROM dbt_lineage_edges
                    WHERE snapshot_id = :sid AND upstream_unique_id = :center
                    UNION ALL
                    SELECT
                        e.downstream_unique_id,
                        e.upstream_unique_id,
                        e.edge_type,
                        e.confidence,
                        d.lvl + 1
                    FROM dbt_lineage_edges e
                    JOIN down d ON e.upstream_unique_id = d.uid
                    WHERE e.snapshot_id = :sid AND d.lvl < :max_depth
                )
                SELECT DISTINCT uid, parent_uid, edge_type, confidence, lvl FROM down
                """
            ),
            {"sid": snapshot_id, "center": center_unique_id, "max_depth": depth},
        ).fetchall()
        for uid, parent_uid, edge_type, confidence, lvl in rows:
            collected_edges[(parent_uid, uid)] = LineageEdgeOut(
                upstream_unique_id=parent_uid,
                downstream_unique_id=uid,
                edge_type=edge_type,
                confidence=confidence,
            )
            if uid not in node_depths or lvl < node_depths[uid][0]:
                node_depths[uid] = (lvl, "downstream")

    all_uids = list(node_depths.keys())
    models_map = {
        m.unique_id: m
        for m in db.scalars(
            select(DbtModel).where(
                DbtModel.snapshot_id == snapshot_id,
                DbtModel.unique_id.in_(all_uids),
            )
        ).all()
    }
    sources_map = {
        s.unique_id: s
        for s in db.scalars(
            select(DbtSource).where(
                DbtSource.snapshot_id == snapshot_id,
                DbtSource.unique_id.in_(all_uids),
            )
        ).all()
    }

    nodes_out: list[LineageNodeOut] = []
    for uid, (lvl, dir_label) in node_depths.items():
        if uid in models_map:
            m = models_map[uid]
            nodes_out.append(
                LineageNodeOut(
                    unique_id=uid,
                    node_type="model",
                    name=m.name,
                    warehouse_layer=m.warehouse_layer,
                    business_domain=m.business_domain,
                    description=m.description,
                    depth=lvl,
                    direction=dir_label,
                )
            )
        elif uid in sources_map:
            s = sources_map[uid]
            nodes_out.append(
                LineageNodeOut(
                    unique_id=uid,
                    node_type="source",
                    name=f"{s.source_name}.{s.table_name}",
                    warehouse_layer="SOURCE",
                    business_domain="数据源",
                    description=s.description,
                    depth=lvl,
                    direction=dir_label,
                )
            )
        else:
            nodes_out.append(
                LineageNodeOut(
                    unique_id=uid,
                    node_type="external",
                    name=uid.split(".")[-1],
                    depth=lvl,
                    direction=dir_label,
                )
            )

    nodes_out.sort(
        key=lambda n: ({"upstream": 0, "center": 1, "downstream": 2}[n.direction], n.depth, n.name)
    )
    return LineageGraphOut(
        center_unique_id=center_unique_id,
        nodes=nodes_out,
        edges=list(collected_edges.values()),
    )


def bind_dataset_mapping(
    db: Session,
    project: DbtProject,
    model_unique_id: str,
    payload: DatasetMappingBindIn,
    *,
    actor: str = "admin",
) -> DatasetMapping:
    mapping = (
        db.query(DatasetMapping)
        .filter(
            DatasetMapping.project_id == project.id,
            DatasetMapping.model_unique_id == model_unique_id,
        )
        .first()
    )
    if not mapping:
        mapping = DatasetMapping(project_id=project.id, model_unique_id=model_unique_id)
        db.add(mapping)

    mapping.superset_dataset_id = payload.superset_dataset_id
    mapping.superset_table_name = payload.superset_table_name.strip()
    mapping.superset_database_id = payload.superset_database_id or project.superset_database_id
    mapping.status = "manual_bound"
    mapping.confidence = 1.0
    mapping.locked_columns_json = payload.locked_columns_json
    mapping.updated_by = actor

    db.add(
        AuditLog(
            actor=actor,
            action="dataset_mapping_bound",
            target_type="dbt_model",
            target_id=model_unique_id,
            detail_json={
                "project_id": project.id,
                "superset_dataset_id": payload.superset_dataset_id,
                "superset_table_name": mapping.superset_table_name,
            },
        )
    )
    db.commit()
    db.refresh(mapping)
    return mapping


def search_columns(
    db: Session, project: DbtProject, query: str, *, limit: int = 50
) -> list[dict[str, Any]]:
    if not project.active_snapshot_id or not query.strip():
        return []
    like_pattern = f"%{query.strip()}%"
    rows = (
        db.query(DbtColumn, DbtModel)
        .join(DbtModel, DbtColumn.model_id == DbtModel.id)
        .filter(
            DbtModel.snapshot_id == project.active_snapshot_id,
            or_(
                DbtColumn.name.ilike(like_pattern),
                DbtColumn.description.ilike(like_pattern),
            ),
        )
        .order_by(
            DbtModel.reuse_priority.desc(), DbtModel.name.asc(), DbtColumn.ordinal_position.asc()
        )
        .limit(min(limit, 200))
        .all()
    )
    grouped: list[dict[str, Any]] = []
    for col, model in rows:
        grouped.append(
            {
                "column_name": col.name,
                "data_type": col.data_type,
                "column_description": col.description,
                "is_pk_like": col.is_pk_like,
                "is_nullable": col.is_nullable,
                "tests_json": col.tests_json,
                "model_unique_id": model.unique_id,
                "model_name": model.name,
                "warehouse_layer": model.warehouse_layer,
                "reuse_priority": model.reuse_priority,
                "business_domain": model.business_domain,
            }
        )
    return grouped
