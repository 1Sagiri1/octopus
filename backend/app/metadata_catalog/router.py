from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.auth import AuthenticatedUser, require_bi_admin, require_super_admin
from app.core.config import get_settings
from app.core.database import get_db
from app.core.security import SecurityValidationError
from app.dbt_connector.git_sync import (
    clone_and_scan_git_dbt_repo,
    decrypt_git_config,
    encrypt_git_config,
)
from app.dbt_connector.ingestor import collect_uploaded_files, ingest_dbt_files
from app.dbt_connector.local_scanner import scan_local_dbt_directory
from app.metadata_catalog import service
from app.metadata_catalog.schemas import (
    CatalogOverviewOut,
    DatasetMappingBindIn,
    DatasetMappingOut,
    DomainRuleIn,
    DomainRuleOut,
    LayerRuleIn,
    LayerRuleOut,
    LineageGraphOut,
    LocalSyncIn,
    ModelDetailOut,
    ModelSummaryOut,
    ProjectCreate,
    ProjectOut,
    ProjectUpdate,
    SnapshotSummaryOut,
)
from app.models.entities import DatasetMapping, DbtProject, DbtSnapshot

router = APIRouter(
    prefix="/api/v1/dbt",
    tags=["dbt-metadata"],
    dependencies=[Depends(require_bi_admin)],
)


def _get_project_or_404(db: Session, project_id: int) -> DbtProject:
    project = db.get(DbtProject, project_id)
    if not project:
        raise HTTPException(status_code=404, detail=f"dbt project {project_id} not found")
    return project


@router.get("/projects", response_model=list[ProjectOut])
def list_projects(db: Session = Depends(get_db)):
    projects = list(db.scalars(select(DbtProject).order_by(DbtProject.id.desc())).all())
    out: list[ProjectOut] = []
    for p in projects:
        snap = db.get(DbtSnapshot, p.active_snapshot_id) if p.active_snapshot_id else None
        item = ProjectOut.model_validate(p)
        item.active_snapshot = SnapshotSummaryOut.model_validate(snap) if snap else None
        out.append(item)
    return out


@router.post("/projects", response_model=ProjectOut, status_code=status.HTTP_201_CREATED)
def create_project(
    payload: ProjectCreate,
    db: Session = Depends(get_db),
    user: AuthenticatedUser = Depends(require_super_admin),
):
    existing = db.scalars(select(DbtProject).where(DbtProject.name == payload.name.strip())).first()
    if existing:
        raise HTTPException(status_code=409, detail=f"Project '{payload.name}' already exists.")
    project = service.create_project(db, payload, actor=user.username)
    return ProjectOut.model_validate(project)


@router.get("/projects/{project_id}", response_model=ProjectOut)
def get_project(project_id: int, db: Session = Depends(get_db)):
    project = _get_project_or_404(db, project_id)
    snap = db.get(DbtSnapshot, project.active_snapshot_id) if project.active_snapshot_id else None
    item = ProjectOut.model_validate(project)
    item.active_snapshot = SnapshotSummaryOut.model_validate(snap) if snap else None
    return item


@router.patch("/projects/{project_id}", response_model=ProjectOut)
def patch_project(project_id: int, payload: ProjectUpdate, db: Session = Depends(get_db)):
    project = _get_project_or_404(db, project_id)
    updated = service.update_project(db, project, payload)
    snap = db.get(DbtSnapshot, updated.active_snapshot_id) if updated.active_snapshot_id else None
    item = ProjectOut.model_validate(updated)
    item.active_snapshot = SnapshotSummaryOut.model_validate(snap) if snap else None
    return item


@router.post(
    "/projects/{project_id}/sync/local",
    response_model=SnapshotSummaryOut,
    status_code=status.HTTP_201_CREATED,
)
def sync_local_directory(
    project_id: int,
    payload: LocalSyncIn | None = None,
    db: Session = Depends(get_db),
):
    project = _get_project_or_404(db, project_id)
    target_path = (
        payload.local_path if payload and payload.local_path else project.local_path
    ) or ""
    actor = payload.actor if payload else "admin"
    settings = get_settings()

    try:
        files, commit_hash = scan_local_dbt_directory(
            target_path,
            settings.allowed_local_root_paths,
            max_total_bytes=settings.max_upload_bytes,
            max_files=settings.max_zip_files,
            max_yaml_bytes=settings.max_single_yaml_bytes,
        )
    except SecurityValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    snapshot = ingest_dbt_files(
        db,
        project,
        files,
        trigger_type="local_scan",
        git_commit_hash=commit_hash,
        actor=actor,
    )
    return SnapshotSummaryOut.model_validate(snapshot)


class GitConfigIn(BaseModel):
    repo_url: str = Field(min_length=1, max_length=1024)
    branch: str = Field(default="main", max_length=128)
    subdir: str = Field(default="", max_length=512)
    token: str = Field(default="", max_length=512)
    actor: str = "admin"


class GitSyncIn(BaseModel):
    repo_url: str | None = None
    branch: str | None = None
    subdir: str | None = None
    token: str | None = None
    actor: str = "admin"


@router.put("/projects/{project_id}/git-config", response_model=ProjectOut)
def save_git_config(
    project_id: int,
    payload: GitConfigIn,
    db: Session = Depends(get_db),
    _user: AuthenticatedUser = Depends(require_super_admin),
):
    project = _get_project_or_404(db, project_id)
    settings = get_settings()
    try:
        encrypted = encrypt_git_config(
            repo_url=payload.repo_url,
            branch=payload.branch,
            subdir=payload.subdir,
            token=payload.token,
            encryption_key=settings.encryption_key,
        )
    except SecurityValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    project.connector_type = "git"
    project.connector_config_encrypted = encrypted
    db.commit()
    db.refresh(project)
    snap = db.get(DbtSnapshot, project.active_snapshot_id) if project.active_snapshot_id else None
    item = ProjectOut.model_validate(project)
    item.active_snapshot = SnapshotSummaryOut.model_validate(snap) if snap else None
    return item


@router.post(
    "/projects/{project_id}/sync/git",
    response_model=SnapshotSummaryOut,
    status_code=status.HTTP_201_CREATED,
)
def sync_git_repository(
    project_id: int,
    payload: GitSyncIn | None = None,
    db: Session = Depends(get_db),
):
    project = _get_project_or_404(db, project_id)
    settings = get_settings()

    repo_url = payload.repo_url if payload and payload.repo_url else ""
    branch = payload.branch if payload and payload.branch else "main"
    subdir = payload.subdir if payload and payload.subdir else ""
    token = payload.token if payload and payload.token else ""
    actor = payload.actor if payload else "admin"

    if not repo_url:
        if not project.connector_config_encrypted:
            raise HTTPException(
                status_code=400,
                detail=(
                    "No Git config saved for this project; pass repo_url or save git-config first."
                ),
            )
        try:
            stored = decrypt_git_config(project.connector_config_encrypted, settings.encryption_key)
        except SecurityValidationError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        repo_url = stored["repo_url"]
        branch = stored["branch"]
        subdir = stored["subdir"]
        token = stored["token"]

    try:
        files, commit_hash = clone_and_scan_git_dbt_repo(
            repo_url=repo_url,
            branch=branch,
            subdir=subdir,
            token=token,
            max_total_bytes=settings.max_upload_bytes,
            max_files=settings.max_zip_files,
            max_yaml_bytes=settings.max_single_yaml_bytes,
        )
    except SecurityValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    snapshot = ingest_dbt_files(
        db,
        project,
        files,
        trigger_type="git_sync",
        git_commit_hash=commit_hash,
        actor=actor,
    )
    return SnapshotSummaryOut.model_validate(snapshot)


@router.delete("/projects/{project_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_project(
    project_id: int,
    db: Session = Depends(get_db),
    _user: AuthenticatedUser = Depends(require_super_admin),
):
    project = _get_project_or_404(db, project_id)
    project.active_snapshot_id = None
    db.flush()
    db.delete(project)
    db.commit()


@router.post(
    "/projects/{project_id}/artifacts/upload",
    response_model=SnapshotSummaryOut,
    status_code=status.HTTP_201_CREATED,
)
async def upload_dbt_artifacts(
    project_id: int,
    files: list[UploadFile] = File(...),
    trigger_type: str = Form(default="manual_upload"),
    git_commit_hash: str | None = Form(default=None),
    actor: str = Form(default="admin"),
    db: Session = Depends(get_db),
):
    project = _get_project_or_404(db, project_id)
    raw_entries: list[tuple[str, bytes]] = []
    for upload in files:
        content = await upload.read()
        raw_entries.append((upload.filename or "", content))

    try:
        normalized_files = collect_uploaded_files(raw_entries)
    except SecurityValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    snapshot = ingest_dbt_files(
        db,
        project,
        normalized_files,
        trigger_type=trigger_type,
        git_commit_hash=git_commit_hash,
        actor=actor,
    )
    return SnapshotSummaryOut.model_validate(snapshot)


@router.get("/projects/{project_id}/snapshots", response_model=list[SnapshotSummaryOut])
def list_snapshots(project_id: int, db: Session = Depends(get_db)):
    _get_project_or_404(db, project_id)
    rows = list(
        db.scalars(
            select(DbtSnapshot)
            .where(DbtSnapshot.project_id == project_id)
            .order_by(DbtSnapshot.id.desc())
            .limit(50)
        ).all()
    )
    return [SnapshotSummaryOut.model_validate(r) for r in rows]


@router.get("/projects/{project_id}/overview", response_model=CatalogOverviewOut)
def get_overview(project_id: int, db: Session = Depends(get_db)):
    project = _get_project_or_404(db, project_id)
    overview = service.get_catalog_overview(db, project)
    if not overview:
        raise HTTPException(
            status_code=404, detail="No active metadata snapshot for this project yet."
        )
    return CatalogOverviewOut(**overview)


@router.get("/projects/{project_id}/layer-rules", response_model=list[LayerRuleOut])
def get_layer_rules(project_id: int, db: Session = Depends(get_db)):
    project = _get_project_or_404(db, project_id)
    return [LayerRuleOut.model_validate(r) for r in project.layer_rules]


@router.put("/projects/{project_id}/layer-rules", response_model=list[LayerRuleOut])
def put_layer_rules(
    project_id: int,
    rules: list[LayerRuleIn],
    db: Session = Depends(get_db),
    user: AuthenticatedUser = Depends(require_super_admin),
):
    project = _get_project_or_404(db, project_id)
    updated = service.replace_layer_rules(db, project, rules, actor=user.username)
    return [LayerRuleOut.model_validate(r) for r in updated]


@router.get("/projects/{project_id}/domain-rules", response_model=list[DomainRuleOut])
def get_domain_rules(project_id: int, db: Session = Depends(get_db)):
    project = _get_project_or_404(db, project_id)
    return [DomainRuleOut.model_validate(r) for r in project.domain_rules]


@router.put("/projects/{project_id}/domain-rules", response_model=list[DomainRuleOut])
def put_domain_rules(
    project_id: int,
    rules: list[DomainRuleIn],
    db: Session = Depends(get_db),
    user: AuthenticatedUser = Depends(require_super_admin),
):
    project = _get_project_or_404(db, project_id)
    updated = service.replace_domain_rules(db, project, rules, actor=user.username)
    return [DomainRuleOut.model_validate(r) for r in updated]


@router.get("/projects/{project_id}/models", response_model=list[ModelSummaryOut])
def list_models(
    project_id: int,
    q: str | None = Query(
        default=None, description="Search by model name, Chinese description, or column"
    ),
    layer: str | None = Query(default=None),
    domain: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
):
    project = _get_project_or_404(db, project_id)
    rows = service.search_models(
        db, project, query=q, layer=layer, domain=domain, limit=limit, offset=offset
    )
    return [ModelSummaryOut(**r) for r in rows]


@router.get("/projects/{project_id}/columns/search")
def search_columns(
    project_id: int,
    q: str = Query(min_length=1),
    limit: int = Query(default=50, ge=1, le=200),
    db: Session = Depends(get_db),
):
    project = _get_project_or_404(db, project_id)
    return service.search_columns(db, project, query=q, limit=limit)


@router.get(
    "/projects/{project_id}/models/{unique_id:path}/lineage", response_model=LineageGraphOut
)
def get_model_lineage(
    project_id: int,
    unique_id: str,
    direction: str = Query(default="both", pattern="^(upstream|downstream|both)$"),
    depth: int = Query(default=3, ge=1, le=10),
    db: Session = Depends(get_db),
):
    project = _get_project_or_404(db, project_id)
    return service.get_model_lineage(db, project, unique_id, direction=direction, depth=depth)


@router.get("/projects/{project_id}/models/{unique_id:path}", response_model=ModelDetailOut)
def get_model_detail(project_id: int, unique_id: str, db: Session = Depends(get_db)):
    project = _get_project_or_404(db, project_id)
    detail = service.get_model_detail(db, project, unique_id)
    if not detail:
        raise HTTPException(
            status_code=404, detail=f"Model '{unique_id}' not found in active snapshot."
        )
    return ModelDetailOut(**detail)


@router.get("/projects/{project_id}/mappings", response_model=list[DatasetMappingOut])
def list_mappings(project_id: int, db: Session = Depends(get_db)):
    _get_project_or_404(db, project_id)
    rows = list(
        db.scalars(
            select(DatasetMapping)
            .where(DatasetMapping.project_id == project_id)
            .order_by(DatasetMapping.status.asc(), DatasetMapping.model_unique_id.asc())
        ).all()
    )
    return [DatasetMappingOut.model_validate(r) for r in rows]


@router.put(
    "/projects/{project_id}/mappings/{model_unique_id:path}", response_model=DatasetMappingOut
)
def bind_mapping(
    project_id: int,
    model_unique_id: str,
    payload: DatasetMappingBindIn,
    db: Session = Depends(get_db),
):
    project = _get_project_or_404(db, project_id)
    mapping = service.bind_dataset_mapping(db, project, model_unique_id, payload)
    return DatasetMappingOut.model_validate(mapping)
