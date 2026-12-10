from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.auth import AuthenticatedUser, require_bi_admin, require_super_admin
from app.core.database import get_db
from app.governance import service
from app.models.entities import (
    AuditLog,
    DashboardGovernance,
    DashboardModelRef,
    DashboardRelease,
)
from app.superset_bridge.client import SupersetClient, SupersetClientError
from app.superset_bridge.router import get_superset_client

router = APIRouter(
    prefix="/api/v1/governance",
    tags=["governance"],
    dependencies=[Depends(require_bi_admin)],
)


class PublishIn(BaseModel):
    allow_warnings: bool = True
    actor: str = "admin"


class ActionActorIn(BaseModel):
    actor: str = "admin"


class ReleaseOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    version_number: int
    action: str
    bound_snapshot_id: int | None
    prepublish_report_json: dict[str, Any]
    created_by: str
    created_at: datetime


class ModelRefOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    superset_chart_id: int | None
    superset_dataset_id: int | None
    model_unique_id: str
    ref_type: str
    note: str


class AuditLogOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    actor: str
    action: str
    target_type: str
    target_id: str
    detail_json: dict[str, Any]
    created_at: datetime


@router.get("/dashboards")
def list_governed_dashboards(db: Session = Depends(get_db)):
    govs = list(
        db.scalars(
            select(DashboardGovernance).order_by(DashboardGovernance.updated_at.desc())
        ).all()
    )
    release_counts = dict(
        db.execute(
            select(DashboardRelease.governance_id, func.count(DashboardRelease.id)).group_by(
                DashboardRelease.governance_id
            )
        ).all()
    )
    ref_counts = dict(
        db.execute(
            select(
                DashboardModelRef.superset_dashboard_id, func.count(DashboardModelRef.id)
            ).group_by(DashboardModelRef.superset_dashboard_id)
        ).all()
    )

    return [
        {
            "id": g.id,
            "superset_dashboard_id": g.superset_dashboard_id,
            "title": g.title,
            "state": g.state,
            "drift_status": g.drift_status,
            "drift_details_json": g.drift_details_json,
            "current_release_id": g.current_release_id,
            "release_count": int(release_counts.get(g.id, 0)),
            "model_ref_count": int(ref_counts.get(g.superset_dashboard_id, 0)),
            "updated_by": g.updated_by,
            "updated_at": g.updated_at,
        }
        for g in govs
    ]


@router.post("/dashboards/sync")
def sync_dashboards(
    payload: ActionActorIn | None = None,
    db: Session = Depends(get_db),
    client: SupersetClient = Depends(get_superset_client),
):
    try:
        items = service.sync_dashboards_from_superset(
            db, client, actor=payload.actor if payload else "admin"
        )
        return {"synced": len(items), "dashboards": items}
    except SupersetClientError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


@router.get("/dashboards/{dashboard_id}")
def get_dashboard_governance_detail(dashboard_id: int, db: Session = Depends(get_db)):
    gov = db.scalars(
        select(DashboardGovernance).where(DashboardGovernance.superset_dashboard_id == dashboard_id)
    ).first()
    if not gov:
        raise HTTPException(status_code=404, detail=f"Governed dashboard {dashboard_id} not found")

    releases = list(
        db.scalars(
            select(DashboardRelease)
            .where(DashboardRelease.governance_id == gov.id)
            .order_by(DashboardRelease.version_number.desc())
        ).all()
    )
    refs = list(
        db.scalars(
            select(DashboardModelRef).where(DashboardModelRef.superset_dashboard_id == dashboard_id)
        ).all()
    )
    return {
        "id": gov.id,
        "superset_dashboard_id": gov.superset_dashboard_id,
        "title": gov.title,
        "state": gov.state,
        "drift_status": gov.drift_status,
        "drift_details_json": gov.drift_details_json,
        "current_release_id": gov.current_release_id,
        "updated_by": gov.updated_by,
        "updated_at": gov.updated_at,
        "releases": [ReleaseOut.model_validate(r).model_dump() for r in releases],
        "model_refs": [ModelRefOut.model_validate(m).model_dump() for m in refs],
    }


@router.post("/dashboards/{dashboard_id}/prepublish-check")
def prepublish_check(
    dashboard_id: int,
    payload: ActionActorIn | None = None,
    db: Session = Depends(get_db),
    client: SupersetClient = Depends(get_superset_client),
):
    try:
        report = service.run_prepublish_check(
            db, dashboard_id, client, actor=payload.actor if payload else "admin"
        )
        report.pop("_dashboard_bundle", None)
        return report
    except SupersetClientError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


@router.post("/dashboards/{dashboard_id}/publish")
def publish_dashboard(
    dashboard_id: int,
    payload: PublishIn | None = None,
    db: Session = Depends(get_db),
    client: SupersetClient = Depends(get_superset_client),
):
    body = payload or PublishIn()
    try:
        return service.publish_dashboard(
            db,
            dashboard_id,
            client,
            allow_warnings=body.allow_warnings,
            actor=body.actor,
        )
    except SupersetClientError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


@router.post("/dashboards/{dashboard_id}/offline")
def offline_dashboard(
    dashboard_id: int,
    payload: ActionActorIn | None = None,
    db: Session = Depends(get_db),
    client: SupersetClient = Depends(get_superset_client),
):
    try:
        return service.offline_dashboard(
            db, dashboard_id, client, actor=payload.actor if payload else "admin"
        )
    except SupersetClientError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


@router.post("/dashboards/{dashboard_id}/rollback/{release_id}")
def rollback_dashboard(
    dashboard_id: int,
    release_id: int,
    payload: ActionActorIn | None = None,
    db: Session = Depends(get_db),
    client: SupersetClient = Depends(get_superset_client),
):
    try:
        return service.rollback_dashboard(
            db,
            dashboard_id,
            release_id,
            client,
            actor=payload.actor if payload else "admin",
        )
    except SupersetClientError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


@router.post("/drift/scan")
def scan_drift(payload: ActionActorIn | None = None, db: Session = Depends(get_db)):
    return service.detect_drift_across_published_dashboards(
        db, actor=payload.actor if payload else "admin"
    )


@router.get("/audit-logs", response_model=list[AuditLogOut])
def list_audit_logs(
    actor: str | None = Query(default=None),
    action: str | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
    db: Session = Depends(get_db),
    _user: AuthenticatedUser = Depends(require_super_admin),
):
    stmt = select(AuditLog).order_by(AuditLog.id.desc()).limit(limit)
    if actor and actor.strip():
        stmt = stmt.where(AuditLog.actor == actor.strip())
    if action and action.strip():
        stmt = stmt.where(AuditLog.action.ilike(f"%{action.strip()}%"))
    return [AuditLogOut.model_validate(r) for r in db.scalars(stmt).all()]
