from fastapi import APIRouter, Depends, Header, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.auth import AuthenticatedUser, get_current_user
from app.core.config import get_settings
from app.core.database import get_db
from app.models.entities import (
    DashboardGovernance,
    DashboardModelRef,
    DbtModel,
    DbtProject,
    PortalFavorite,
)
from app.superset_bridge.client import SupersetClient, SupersetClientError

router = APIRouter(prefix="/api/v1/portal", tags=["bi-portal"])


@router.get("/dashboards")
def list_authorized_portal_dashboards(
    q: str | None = Query(default=None),
    domain: str | None = Query(default=None),
    favorites_only: bool = Query(default=False),
    x_superset_url: str | None = Header(default=None, alias="X-Superset-Url"),
    user: AuthenticatedUser = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Return ONLY Published, Superset-RBAC-authorized dashboards for the current user.

    Never exposes Draft/Offline dashboards or unauthorized Superset dashboards.
    """
    settings = get_settings()
    base_url = (x_superset_url or settings.superset_base_url).rstrip("/")

    # Fetch dashboards via the caller's own Superset JWT so Superset enforces RBAC natively
    remote_dashboards: list[dict] = []
    if user.access_token:
        try:
            client = SupersetClient(base_url=base_url, bearer_token=user.access_token)
            remote_dashboards = client.list_dashboards()
        except SupersetClientError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    else:
        # Offline dev mode without token: only return Octopus-governed Published dashboards
        gov_rows = list(
            db.scalars(
                select(DashboardGovernance).where(DashboardGovernance.state == "published")
            ).all()
        )
        remote_dashboards = [
            {
                "id": g.superset_dashboard_id,
                "dashboard_title": g.title,
                "published": True,
                "url": f"/superset/dashboard/{g.superset_dashboard_id}/",
                "changed_on_utc": g.updated_at.isoformat(),
            }
            for g in gov_rows
        ]

    gov_by_id = {g.superset_dashboard_id: g for g in db.scalars(select(DashboardGovernance)).all()}
    fav_ids = set(
        db.scalars(
            select(PortalFavorite.superset_dashboard_id).where(
                PortalFavorite.username == user.username
            )
        ).all()
    )

    # Map dashboard -> dbt business domains for category filtering
    active_snap_ids = [
        sid
        for sid in db.scalars(
            select(DbtProject.active_snapshot_id).where(DbtProject.active_snapshot_id.is_not(None))
        ).all()
        if sid is not None
    ]
    model_domains = (
        {
            m.unique_id: m.business_domain
            for m in db.scalars(
                select(DbtModel).where(DbtModel.snapshot_id.in_(active_snap_ids))
            ).all()
        }
        if active_snap_ids
        else {}
    )
    dash_domains: dict[int, set[str]] = {}
    for ref in db.scalars(select(DashboardModelRef)).all():
        d = model_domains.get(ref.model_unique_id)
        if d:
            dash_domains.setdefault(ref.superset_dashboard_id, set()).add(d)

    items = []
    q_norm = (q or "").strip().lower()
    for d in remote_dashboards:
        dash_id = int(d["id"])
        if not bool(d.get("published", False)):
            continue
        gov = gov_by_id.get(dash_id)
        if gov and gov.state != "published":
            continue

        title = str(d.get("dashboard_title") or f"Dashboard #{dash_id}")
        domains = sorted(dash_domains.get(dash_id, set())) or ["综合看板"]
        is_fav = dash_id in fav_ids

        if favorites_only and not is_fav:
            continue
        if domain and domain not in domains:
            continue
        if (
            q_norm
            and q_norm not in title.lower()
            and not any(q_norm in dm.lower() for dm in domains)
        ):
            continue

        rel_url = str(d.get("url") or f"/superset/dashboard/{dash_id}/")
        full_url = rel_url if rel_url.startswith("http") else f"{base_url}{rel_url}"
        items.append(
            {
                "superset_dashboard_id": dash_id,
                "title": title,
                "domains": domains,
                "is_favorite": is_fav,
                "view_url": full_url,
                "standalone_url": f"{full_url}?standalone=1",
                "updated_at": d.get("changed_on_utc"),
            }
        )

    items.sort(key=lambda x: (not x["is_favorite"], x["title"]))
    return {"username": user.username, "role_tier": user.role_tier, "dashboards": items}


@router.post("/favorites/{dashboard_id}", status_code=status.HTTP_201_CREATED)
def add_favorite(
    dashboard_id: int,
    user: AuthenticatedUser = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    existing = db.scalars(
        select(PortalFavorite).where(
            PortalFavorite.username == user.username,
            PortalFavorite.superset_dashboard_id == dashboard_id,
        )
    ).first()
    if not existing:
        db.add(PortalFavorite(username=user.username, superset_dashboard_id=dashboard_id))
        db.commit()
    return {"superset_dashboard_id": dashboard_id, "is_favorite": True}


@router.delete("/favorites/{dashboard_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove_favorite(
    dashboard_id: int,
    user: AuthenticatedUser = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    db.query(PortalFavorite).filter(
        PortalFavorite.username == user.username,
        PortalFavorite.superset_dashboard_id == dashboard_id,
    ).delete()
    db.commit()
