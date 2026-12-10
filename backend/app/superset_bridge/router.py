from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.auth import require_bi_admin
from app.core.config import get_settings
from app.core.database import get_db
from app.metadata_catalog.schemas import DatasetMappingOut
from app.models.entities import DbtProject
from app.superset_bridge import service
from app.superset_bridge.client import SupersetClient, SupersetClientError

router = APIRouter(
    prefix="/api/v1/superset",
    tags=["superset-bridge"],
    dependencies=[Depends(require_bi_admin)],
)


class WritebackIn(BaseModel):
    model_unique_ids: list[str] | None = None
    dry_run: bool = False
    actor: str = "admin"


class CreateDatasetIn(BaseModel):
    database_id: int | None = None
    actor: str = "admin"


class MappingLocksIn(BaseModel):
    locked_columns_json: list[str] = Field(default_factory=list)
    actor: str = "admin"


def get_superset_client(
    authorization: str | None = Header(default=None, alias="Authorization"),
    x_superset_token: str | None = Header(default=None, alias="X-Superset-Token"),
    x_superset_url: str | None = Header(default=None, alias="X-Superset-Url"),
) -> SupersetClient:
    settings = get_settings()
    base_url = (x_superset_url or settings.superset_base_url).strip()
    token = (x_superset_token or "").strip()
    if not token and authorization and authorization.lower().startswith("bearer "):
        token = authorization[7:].strip()
    try:
        return SupersetClient(base_url=base_url, bearer_token=token)
    except SupersetClientError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


def _get_project_or_404(db: Session, project_id: int) -> DbtProject:
    project = db.get(DbtProject, project_id)
    if not project:
        raise HTTPException(status_code=404, detail=f"dbt project {project_id} not found")
    return project


@router.get("/databases")
def list_superset_databases(client: SupersetClient = Depends(get_superset_client)):
    try:
        return client.list_databases()
    except SupersetClientError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


@router.post("/projects/{project_id}/auto-match")
def auto_match_datasets(
    project_id: int,
    actor: str = "admin",
    db: Session = Depends(get_db),
    client: SupersetClient = Depends(get_superset_client),
):
    project = _get_project_or_404(db, project_id)
    try:
        return service.auto_match_project_datasets(db, project, client, actor=actor)
    except SupersetClientError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


@router.post(
    "/projects/{project_id}/models/{unique_id:path}/create-dataset",
    response_model=DatasetMappingOut,
)
def create_physical_dataset_for_model(
    project_id: int,
    unique_id: str,
    payload: CreateDatasetIn | None = None,
    db: Session = Depends(get_db),
    client: SupersetClient = Depends(get_superset_client),
):
    project = _get_project_or_404(db, project_id)
    try:
        mapping = service.create_and_bind_physical_dataset(
            db,
            project,
            unique_id,
            client,
            database_id=payload.database_id if payload else None,
            actor=payload.actor if payload else "admin",
        )
        return DatasetMappingOut.model_validate(mapping)
    except SupersetClientError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


@router.post("/projects/{project_id}/writeback")
def writeback_descriptions(
    project_id: int,
    payload: WritebackIn | None = None,
    db: Session = Depends(get_db),
    client: SupersetClient = Depends(get_superset_client),
):
    project = _get_project_or_404(db, project_id)
    body = payload or WritebackIn()
    try:
        return service.writeback_dbt_descriptions(
            db,
            project,
            client,
            model_unique_ids=body.model_unique_ids,
            dry_run=body.dry_run,
            actor=body.actor,
        )
    except SupersetClientError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


@router.patch(
    "/projects/{project_id}/mappings/{model_unique_id:path}/locks",
    response_model=DatasetMappingOut,
)
def update_mapping_locks(
    project_id: int,
    model_unique_id: str,
    payload: MappingLocksIn,
    db: Session = Depends(get_db),
):
    project = _get_project_or_404(db, project_id)
    try:
        mapping = service.update_mapping_locks(
            db, project, model_unique_id, payload.locked_columns_json, actor=payload.actor
        )
        return DatasetMappingOut.model_validate(mapping)
    except SupersetClientError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


@router.post("/projects/{project_id}/schema-drift")
def check_schema_drift(
    project_id: int,
    db: Session = Depends(get_db),
    client: SupersetClient = Depends(get_superset_client),
):
    project = _get_project_or_404(db, project_id)
    try:
        return service.check_db_vs_dbt_schema_drift(db, project, client)
    except SupersetClientError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
