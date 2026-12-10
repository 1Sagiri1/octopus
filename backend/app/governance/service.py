import json
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app.governance.sql_lineage import extract_chart_referenced_columns, extract_sql_table_refs
from app.models.entities import (
    AuditLog,
    DashboardGovernance,
    DashboardModelRef,
    DashboardRelease,
    DatasetMapping,
    DbtModel,
    DbtProject,
)
from app.superset_bridge.client import SupersetClient, SupersetClientError


def _load_active_models_index(
    db: Session,
) -> tuple[dict[str, DbtModel], dict[str, list[DbtModel]], dict[str, list[DbtModel]]]:
    """Return active snapshot models indexed by unique_id, relation_fqn, and alias/name."""
    active_snap_ids = [
        sid
        for sid in db.scalars(
            select(DbtProject.active_snapshot_id).where(DbtProject.active_snapshot_id.is_not(None))
        ).all()
        if sid is not None
    ]
    if not active_snap_ids:
        return {}, {}, {}

    models = list(
        db.scalars(
            select(DbtModel)
            .options(selectinload(DbtModel.columns))
            .where(DbtModel.snapshot_id.in_(active_snap_ids))
        ).all()
    )
    by_uid: dict[str, DbtModel] = {}
    by_fqn: dict[str, list[DbtModel]] = {}
    by_name: dict[str, list[DbtModel]] = {}
    for m in models:
        by_uid[m.unique_id] = m
        if m.relation_fqn:
            by_fqn.setdefault(m.relation_fqn.lower(), []).append(m)
        by_name.setdefault((m.alias or m.name).lower(), []).append(m)
    return by_uid, by_fqn, by_name


def sync_dashboards_from_superset(
    db: Session, client: SupersetClient, *, actor: str = "admin"
) -> list[dict[str, Any]]:
    """Sync Superset dashboards into Octopus governance and flag bypassed publishes."""
    remote_dashboards = client.list_dashboards()
    existing_by_id = {
        g.superset_dashboard_id: g for g in db.scalars(select(DashboardGovernance)).all()
    }
    synced: list[dict[str, Any]] = []

    for item in remote_dashboards:
        dash_id = int(item["id"])
        title = str(item.get("dashboard_title") or f"Dashboard #{dash_id}")
        remote_published = bool(item.get("published", False))

        gov = existing_by_id.get(dash_id)
        if not gov:
            gov = DashboardGovernance(
                superset_dashboard_id=dash_id,
                title=title,
                state="published" if remote_published else "draft",
                drift_status="bypassed" if remote_published else "clean",
                drift_details_json=(
                    [
                        {
                            "type": "bypassed_publish",
                            "message": (
                                "该看板已在 Superset 直接发布，尚未通过 Octopus 6 项发布前体检。"
                            ),
                        }
                    ]
                    if remote_published
                    else []
                ),
                updated_by=actor,
            )
            db.add(gov)
            db.flush()
            existing_by_id[dash_id] = gov
        else:
            gov.title = title
            if remote_published and gov.state != "published":
                gov.state = "published"
                gov.drift_status = "bypassed"
                gov.drift_details_json = [
                    {
                        "type": "bypassed_publish",
                        "message": (
                            "检测到绕过 Octopus 流程在 Superset 直接发布，建议立即补做发布体检。"
                        ),
                    }
                ]
            elif not remote_published and gov.state == "published":
                # Keep offline semantics if withdrawn outside Octopus
                gov.state = "offline"
            gov.updated_by = actor

        synced.append(
            {
                "superset_dashboard_id": dash_id,
                "title": gov.title,
                "state": gov.state,
                "drift_status": gov.drift_status,
                "remote_published": remote_published,
            }
        )

    db.add(
        AuditLog(
            actor=actor,
            action="governance_dashboards_synced",
            target_type="dashboard",
            target_id="all",
            detail_json={"synced_count": len(synced)},
        )
    )
    db.commit()
    return synced


def run_prepublish_check(
    db: Session,
    dashboard_id: int,
    client: SupersetClient,
    *,
    actor: str = "admin",
) -> dict[str, Any]:
    """Run the 6-point Pre-publish Check suite on a Superset dashboard."""
    dashboard = client.get_dashboard(dashboard_id)
    charts_summary = client.get_dashboard_charts(dashboard_id)

    checks: list[dict[str, Any]] = []
    blocking_errors = 0
    warnings = 0

    # Check 1: Charts non-empty
    if not charts_summary:
        blocking_errors += 1
        checks.append(
            {
                "id": "charts_non_empty",
                "name": "图表非空检查",
                "status": "fail",
                "message": "看板中未包含任何图表，无法发布。",
            }
        )
    else:
        checks.append(
            {
                "id": "charts_non_empty",
                "name": "图表非空检查",
                "status": "pass",
                "message": f"看板共包含 {len(charts_summary)} 张图表。",
            }
        )

    # Fetch chart details & datasets
    by_uid, by_fqn, by_name = _load_active_models_index(db)
    mappings_by_ds_id = {
        m.superset_dataset_id: m
        for m in db.scalars(
            select(DatasetMapping).where(DatasetMapping.superset_dataset_id.is_not(None))
        ).all()
        if m.superset_dataset_id is not None
    }

    chart_details: list[dict[str, Any]] = []
    dataset_cache: dict[int, dict[str, Any]] = {}
    dataset_errors: list[str] = []
    query_errors: list[str] = []
    drift_errors: list[str] = []
    lineage_warnings: list[str] = []
    collected_refs: list[dict[str, Any]] = []
    bound_snapshot_ids: set[int] = set()

    for ch in charts_summary:
        ch_id = int(ch["id"])
        ch_name = str(ch.get("slice_name") or f"Chart #{ch_id}")
        try:
            detail = client.get_chart(ch_id)
        except SupersetClientError as exc:
            dataset_errors.append(f"图表 #{ch_id}({ch_name}) 读取失败: {exc}")
            continue

        ds_id = detail.get("datasource_id")
        ref_cols = extract_chart_referenced_columns(detail.get("params") or ch.get("form_data"))
        chart_details.append(
            {
                "id": ch_id,
                "slice_name": detail.get("slice_name") or ch_name,
                "viz_type": detail.get("viz_type"),
                "datasource_id": ds_id,
                "params": detail.get("params"),
                "referenced_columns": ref_cols,
            }
        )

        if not ds_id:
            dataset_errors.append(f"图表 #{ch_id}({ch_name}) 未绑定有效 Dataset。")
            continue

        ds_id = int(ds_id)
        if ds_id not in dataset_cache:
            try:
                dataset_cache[ds_id] = client.get_dataset(ds_id)
            except SupersetClientError as exc:
                dataset_errors.append(f"Dataset #{ds_id} 不存在或无权限读取: {exc}")
                continue

        ds_obj = dataset_cache[ds_id]

        # Check 3: Live 1-row query probe against Superset + MySQL
        try:
            client.probe_dataset_query(ds_id, ref_cols)
        except SupersetClientError as exc:
            query_errors.append(f"图表 #{ch_id}({ch_name}) 底层查询探活失败: {exc}")

        # Check 4 & 5: dbt lineage resolution + Metadata Drift check
        is_virtual = bool((ds_obj.get("sql") or "").strip())
        if not is_virtual:
            mapping = mappings_by_ds_id.get(ds_id)
            if mapping and mapping.model_unique_id in by_uid:
                model = by_uid[mapping.model_unique_id]
                bound_snapshot_ids.add(model.snapshot_id)
                collected_refs.append(
                    {
                        "superset_chart_id": ch_id,
                        "superset_dataset_id": ds_id,
                        "model_unique_id": model.unique_id,
                        "ref_type": "physical_mapping",
                        "note": f"{model.warehouse_layer} · {model.name}",
                    }
                )
                model_col_names = {c.name.lower() for c in model.columns}
                if model_col_names:
                    missing = [c for c in ref_cols if c.lower() not in model_col_names]
                    if missing:
                        drift_errors.append(
                            f"图表 #{ch_id}({ch_name}) 引用的列 {missing} "
                            f"不存在于活跃 dbt 模型 {model.name} 中。"
                        )
            else:
                lineage_warnings.append(
                    f"Dataset #{ds_id}({ds_obj.get('table_name')}) 尚未绑定到活跃 dbt Data Model。"
                )
        else:
            # Ad-hoc Dataset: parse SQL via sqlglot
            table_refs = extract_sql_table_refs(str(ds_obj.get("sql") or ""), dialect="mysql")
            matched_models: list[DbtModel] = []
            for schema_name, tbl_name in table_refs:
                fqn = f"{schema_name}.{tbl_name}" if schema_name else tbl_name
                hits = by_fqn.get(fqn) or by_name.get(tbl_name) or []
                for hit in hits:
                    if hit not in matched_models:
                        matched_models.append(hit)
            if matched_models:
                for model in matched_models:
                    bound_snapshot_ids.add(model.snapshot_id)
                    collected_refs.append(
                        {
                            "superset_chart_id": ch_id,
                            "superset_dataset_id": ds_id,
                            "model_unique_id": model.unique_id,
                            "ref_type": "adhoc_sql_ref",
                            "note": (
                                f"Ad-hoc SQL 引用 {model.warehouse_layer} · "
                                f"{model.name}（临时口径待复核）"
                            ),
                        }
                    )
                lineage_warnings.append(
                    f"图表 #{ch_id}({ch_name}) 使用了 Ad-hoc Virtual Dataset #{ds_id}"
                    f"（临时口径，已通过 sqlglot 关联 {len(matched_models)} 个上游 dbt 模型）。"
                )
            else:
                lineage_warnings.append(
                    f"图表 #{ch_id}({ch_name}) 使用了 Ad-hoc Virtual Dataset #{ds_id}，"
                    "未能匹配到已知 dbt 模型。"
                )

    # Record Check 2: Dataset existence
    if dataset_errors:
        blocking_errors += len(dataset_errors)
        checks.append(
            {
                "id": "datasets_exist",
                "name": "Dataset 有效性检查",
                "status": "fail",
                "message": "; ".join(dataset_errors),
            }
        )
    else:
        checks.append(
            {
                "id": "datasets_exist",
                "name": "Dataset 有效性检查",
                "status": "pass",
                "message": f"全部 {len(dataset_cache)} 个关联 Dataset 均有效可访问。",
            }
        )

    # Record Check 3: Query health
    if query_errors:
        blocking_errors += len(query_errors)
        checks.append(
            {
                "id": "chart_queries_healthy",
                "name": "图表底层 SQL 探活",
                "status": "fail",
                "message": "; ".join(query_errors),
            }
        )
    else:
        checks.append(
            {
                "id": "chart_queries_healthy",
                "name": "图表底层 SQL 探活",
                "status": "pass",
                "message": "全部图表底层 Dataset 探活查询返回成功。",
            }
        )

    # Record Check 4: dbt lineage & Ad-hoc SQL check
    if lineage_warnings:
        warnings += len(lineage_warnings)
        checks.append(
            {
                "id": "dbt_lineage_resolved",
                "name": "dbt 血缘与口径规范",
                "status": "warn",
                "message": "; ".join(lineage_warnings),
            }
        )
    else:
        checks.append(
            {
                "id": "dbt_lineage_resolved",
                "name": "dbt 血缘与口径规范",
                "status": "pass",
                "message": (
                    "全部图表均已追溯到标准 dbt Data Model"
                    f"（共 {len(collected_refs)} 条血缘关联）。"
                ),
            }
        )

    # Record Check 5: Metadata Drift
    if drift_errors:
        blocking_errors += len(drift_errors)
        checks.append(
            {
                "id": "metadata_drift_clean",
                "name": "dbt 字段漂移检查",
                "status": "fail",
                "message": "; ".join(drift_errors),
            }
        )
    else:
        checks.append(
            {
                "id": "metadata_drift_clean",
                "name": "dbt 字段漂移检查",
                "status": "pass",
                "message": "未检测到图表字段与活跃 dbt Metadata Snapshot 之间的破坏性漂移。",
            }
        )

    # Record Check 6: RBAC roles
    roles = dashboard.get("roles") or []
    if not roles:
        warnings += 1
        checks.append(
            {
                "id": "rbac_roles_configured",
                "name": "看板角色授权检查",
                "status": "warn",
                "message": (
                    "该看板尚未绑定 Superset 角色（roles 为空）；"
                    "开启 DASHBOARD_RBAC 时普通业务人员将无法看到该看板。"
                ),
            }
        )
    else:
        role_names = [str(r.get("name") or r.get("id")) for r in roles if isinstance(r, dict)]
        checks.append(
            {
                "id": "rbac_roles_configured",
                "name": "看板角色授权检查",
                "status": "pass",
                "message": f"已配置访问角色：{', '.join(role_names)}",
            }
        )

    # Persist refreshed dashboard_model_refs for lineage traceability
    db.query(DashboardModelRef).filter(
        DashboardModelRef.superset_dashboard_id == dashboard_id
    ).delete()
    for ref in collected_refs:
        db.add(DashboardModelRef(superset_dashboard_id=dashboard_id, **ref))

    db.add(
        AuditLog(
            actor=actor,
            action="dashboard_prepublish_checked",
            target_type="dashboard",
            target_id=str(dashboard_id),
            detail_json={"blocking_errors": blocking_errors, "warnings": warnings},
        )
    )
    db.commit()

    return {
        "dashboard_id": dashboard_id,
        "dashboard_title": str(dashboard.get("dashboard_title") or f"Dashboard #{dashboard_id}"),
        "passed": blocking_errors == 0,
        "blocking_errors": blocking_errors,
        "warnings": warnings,
        "checks": checks,
        "model_refs": collected_refs,
        "bound_snapshot_ids": sorted(bound_snapshot_ids),
        "_dashboard_bundle": {
            "dashboard_title": dashboard.get("dashboard_title"),
            "slug": dashboard.get("slug"),
            "position_json": dashboard.get("position_json"),
            "json_metadata": dashboard.get("json_metadata"),
            "css": dashboard.get("css"),
            "charts": chart_details,
        },
    }


def _get_or_create_governance(
    db: Session, dashboard_id: int, title: str, actor: str
) -> DashboardGovernance:
    gov = db.scalars(
        select(DashboardGovernance).where(DashboardGovernance.superset_dashboard_id == dashboard_id)
    ).first()
    if not gov:
        gov = DashboardGovernance(
            superset_dashboard_id=dashboard_id,
            title=title,
            state="draft",
            drift_status="clean",
            updated_by=actor,
        )
        db.add(gov)
        db.flush()
    else:
        gov.title = title
        gov.updated_by = actor
    return gov


def publish_dashboard(
    db: Session,
    dashboard_id: int,
    client: SupersetClient,
    *,
    allow_warnings: bool = True,
    actor: str = "admin",
) -> dict[str, Any]:
    report = run_prepublish_check(db, dashboard_id, client, actor=actor)
    if report["blocking_errors"] > 0:
        raise SupersetClientError(
            f"Pre-publish check failed with {report['blocking_errors']} blocking error(s).",
            status_code=422,
        )
    if report["warnings"] > 0 and not allow_warnings:
        raise SupersetClientError(
            f"Pre-publish check has {report['warnings']} warning(s) and allow_warnings=False.",
            status_code=422,
        )

    bundle = report.pop("_dashboard_bundle")
    client.update_dashboard(dashboard_id, {"published": True})

    gov = _get_or_create_governance(db, dashboard_id, report["dashboard_title"], actor)
    latest_ver = (
        db.scalar(
            select(func.max(DashboardRelease.version_number)).where(
                DashboardRelease.governance_id == gov.id
            )
        )
        or 0
    )
    bound_snap = report["bound_snapshot_ids"][0] if report["bound_snapshot_ids"] else None

    release = DashboardRelease(
        governance_id=gov.id,
        version_number=latest_ver + 1,
        action="publish",
        bound_snapshot_id=bound_snap,
        superset_bundle_json=bundle,
        prepublish_report_json=report,
        created_by=actor,
    )
    db.add(release)
    db.flush()

    gov.state = "published"
    gov.drift_status = "clean"
    gov.drift_details_json = []
    gov.current_release_id = release.id
    gov.updated_by = actor

    db.add(
        AuditLog(
            actor=actor,
            action="dashboard_published",
            target_type="dashboard",
            target_id=str(dashboard_id),
            detail_json={"release_id": release.id, "version_number": release.version_number},
        )
    )
    db.commit()
    db.refresh(release)
    return {
        "dashboard_id": dashboard_id,
        "state": gov.state,
        "release_id": release.id,
        "version_number": release.version_number,
        "prepublish_report": report,
    }


def offline_dashboard(
    db: Session,
    dashboard_id: int,
    client: SupersetClient,
    *,
    actor: str = "admin",
) -> dict[str, Any]:
    dashboard = client.get_dashboard(dashboard_id)
    client.update_dashboard(dashboard_id, {"published": False})

    title = str(dashboard.get("dashboard_title") or f"Dashboard #{dashboard_id}")
    gov = _get_or_create_governance(db, dashboard_id, title, actor)
    gov.state = "offline"
    gov.updated_by = actor

    db.add(
        AuditLog(
            actor=actor,
            action="dashboard_offlined",
            target_type="dashboard",
            target_id=str(dashboard_id),
            detail_json={"title": title},
        )
    )
    db.commit()
    return {"dashboard_id": dashboard_id, "title": title, "state": gov.state}


def rollback_dashboard(
    db: Session,
    dashboard_id: int,
    release_id: int,
    client: SupersetClient,
    *,
    actor: str = "admin",
) -> dict[str, Any]:
    gov = db.scalars(
        select(DashboardGovernance).where(DashboardGovernance.superset_dashboard_id == dashboard_id)
    ).first()
    if not gov:
        raise SupersetClientError(f"Governance record for dashboard {dashboard_id} not found.", 404)

    target = db.get(DashboardRelease, release_id)
    if not target or target.governance_id != gov.id:
        raise SupersetClientError(
            f"Release {release_id} not found for dashboard {dashboard_id}.", 404
        )

    bundle = target.superset_bundle_json or {}
    charts = bundle.get("charts") or []

    # Rollback pre-check: verify charts & datasets still exist in Superset before mutating
    missing_items: list[str] = []
    for ch in charts:
        cid = ch.get("id")
        ds_id = ch.get("datasource_id")
        try:
            if cid:
                client.get_chart(int(cid))
        except SupersetClientError:
            missing_items.append(f"Chart #{cid}({ch.get('slice_name')})")
        try:
            if ds_id:
                client.get_dataset(int(ds_id))
        except SupersetClientError:
            missing_items.append(f"Dataset #{ds_id}")

    if missing_items:
        raise SupersetClientError(
            "Rollback pre-check aborted; missing dependencies in Superset: "
            f"{', '.join(missing_items)}",
            status_code=409,
        )

    # Restore dashboard layout & metadata
    dash_patch: dict[str, Any] = {}
    for key in ("dashboard_title", "position_json", "json_metadata", "css"):
        if bundle.get(key) is not None:
            val = bundle[key]
            dash_patch[key] = json.dumps(val) if isinstance(val, (dict, list)) else val
    if dash_patch:
        client.update_dashboard(dashboard_id, dash_patch)

    # Restore each chart's params & title
    restored_charts: list[int] = []
    for ch in charts:
        cid = ch.get("id")
        if not cid:
            continue
        chart_patch: dict[str, Any] = {}
        if ch.get("slice_name"):
            chart_patch["slice_name"] = ch["slice_name"]
        if ch.get("params") is not None:
            p = ch["params"]
            chart_patch["params"] = json.dumps(p) if isinstance(p, dict) else p
        if chart_patch:
            client.update_chart(int(cid), chart_patch)
            restored_charts.append(int(cid))

    latest_ver = (
        db.scalar(
            select(func.max(DashboardRelease.version_number)).where(
                DashboardRelease.governance_id == gov.id
            )
        )
        or 0
    )
    new_release = DashboardRelease(
        governance_id=gov.id,
        version_number=latest_ver + 1,
        action="rollback",
        bound_snapshot_id=target.bound_snapshot_id,
        superset_bundle_json=bundle,
        prepublish_report_json={
            "rolled_back_to_release_id": target.id,
            "target_version": target.version_number,
        },
        created_by=actor,
    )
    db.add(new_release)
    db.flush()

    gov.current_release_id = new_release.id
    gov.updated_by = actor
    db.add(
        AuditLog(
            actor=actor,
            action="dashboard_rolled_back",
            target_type="dashboard",
            target_id=str(dashboard_id),
            detail_json={
                "target_release_id": target.id,
                "new_release_id": new_release.id,
                "restored_charts": restored_charts,
            },
        )
    )
    db.commit()
    return {
        "dashboard_id": dashboard_id,
        "rolled_back_to_version": target.version_number,
        "new_release_id": new_release.id,
        "new_version_number": new_release.version_number,
        "restored_charts": restored_charts,
    }


def detect_drift_across_published_dashboards(
    db: Session, *, actor: str = "system"
) -> dict[str, Any]:
    """Scan all Published dashboards against active dbt snapshots.

    Round 3 invariant: NEVER auto-offline a Published dashboard; alert-only
    by flagging drift_status='drifted' and storing drift_details_json.
    """
    by_uid, _, by_name = _load_active_models_index(db)
    published_govs = list(
        db.scalars(
            select(DashboardGovernance).where(DashboardGovernance.state == "published")
        ).all()
    )

    drifted_count = 0
    checked_count = len(published_govs)
    drifted_dashboards: list[dict[str, Any]] = []

    for gov in published_govs:
        refs = list(
            db.scalars(
                select(DashboardModelRef).where(
                    DashboardModelRef.superset_dashboard_id == gov.superset_dashboard_id
                )
            ).all()
        )
        if not refs:
            continue

        issues: list[dict[str, Any]] = []
        current_release = (
            db.get(DashboardRelease, gov.current_release_id) if gov.current_release_id else None
        )
        charts_by_id = {
            int(ch["id"]): ch
            for ch in ((current_release.superset_bundle_json or {}).get("charts") or [])
            if current_release and ch.get("id")
        }

        for ref in refs:
            model = by_uid.get(ref.model_unique_id)
            if not model:
                short_name = ref.model_unique_id.split(".")[-1].lower()
                candidates = by_name.get(short_name) or []
                model = candidates[0] if len(candidates) == 1 else None
            if not model:
                issues.append(
                    {
                        "type": "model_missing",
                        "model_unique_id": ref.model_unique_id,
                        "chart_id": ref.superset_chart_id,
                        "message": (
                            f"引用的 dbt 模型 '{ref.model_unique_id}' 在最新活跃快照中已不存在。"
                        ),
                    }
                )
                continue

            ch = charts_by_id.get(ref.superset_chart_id or -1)
            if ch and ref.ref_type == "physical_mapping":
                model_cols = {c.name.lower() for c in model.columns}
                ref_cols = ch.get("referenced_columns") or []
                missing_cols = [c for c in ref_cols if c.lower() not in model_cols]
                if missing_cols:
                    issues.append(
                        {
                            "type": "columns_removed",
                            "model_unique_id": ref.model_unique_id,
                            "chart_id": ref.superset_chart_id,
                            "missing_columns": missing_cols,
                            "message": (
                                f"图表 #{ref.superset_chart_id} 依赖的字段 {missing_cols} "
                                f"在模型 {model.name} 中已被移除或改名。"
                            ),
                        }
                    )

        if issues:
            drifted_count += 1
            gov.drift_status = "drifted"
            gov.drift_details_json = issues
            drifted_dashboards.append(
                {
                    "superset_dashboard_id": gov.superset_dashboard_id,
                    "title": gov.title,
                    "state": gov.state,  # guaranteed still 'published'
                    "issues": issues,
                }
            )
            db.add(
                AuditLog(
                    actor=actor,
                    action="dashboard_drift_detected",
                    target_type="dashboard",
                    target_id=str(gov.superset_dashboard_id),
                    detail_json={"issue_count": len(issues), "issues": issues},
                )
            )
        elif gov.drift_status == "drifted":
            gov.drift_status = "clean"
            gov.drift_details_json = []

    db.commit()
    return {
        "checked_published_dashboards": checked_count,
        "drifted_count": drifted_count,
        "drifted_dashboards": drifted_dashboards,
    }
