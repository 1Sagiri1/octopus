import io
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.core.database import Base, get_db
from app.main import create_app

FIXTURE_DIR = Path(__file__).parent / "fixtures" / "sample_dbt_clickhouse"


def _build_fixture_zip(*, include_manifest: bool = True) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for file_path in sorted(FIXTURE_DIR.rglob("*")):
            if not file_path.is_file():
                continue
            rel = file_path.relative_to(FIXTURE_DIR).as_posix()
            if not include_manifest and rel.startswith("target/"):
                continue
            zf.write(file_path, arcname=f"enterprise_dw/{rel}")
    return buf.getvalue()


@pytest.fixture()
def client(tmp_path):
    db_file = tmp_path / "test_octopus.db"
    engine = create_engine(
        f"sqlite:///{db_file}",
        connect_args={"check_same_thread": False},
    )
    TestingSessionLocal = sessionmaker(
        bind=engine, autoflush=False, autocommit=False, expire_on_commit=False
    )
    Base.metadata.create_all(bind=engine)

    app = create_app()

    def override_get_db():
        db = TestingSessionLocal()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    with TestClient(app) as c:
        yield c
    engine.dispose()


def test_full_dbt_zip_ingestion_merge_precedence_lineage_and_search(client: TestClient):
    # 1. Create dbt project
    resp = client.post(
        "/api/v1/dbt/projects",
        json={
            "name": "enterprise-clickhouse-dw",
            "description": "公司核心 ClickHouse 数仓",
            "adapter_type": "clickhouse",
            "superset_database_id": 1,
        },
    )
    assert resp.status_code == 201
    project = resp.json()
    pid = project["id"]

    # 2. Upload full ZIP (manifest + catalog + schema.yml + run_results)
    zip_bytes = _build_fixture_zip(include_manifest=True)
    up = client.post(
        f"/api/v1/dbt/projects/{pid}/artifacts/upload",
        files=[("files", ("enterprise_dw.zip", zip_bytes, "application/zip"))],
        data={"trigger_type": "manual_upload", "git_commit_hash": "a1b2c3d4"},
    )
    assert up.status_code == 201
    snap = up.json()
    assert snap["status"] == "ready"
    assert snap["has_manifest"] is True
    assert snap["has_catalog"] is True
    assert snap["has_run_results"] is True
    assert snap["stats_json"]["model_count"] == 3
    assert snap["stats_json"]["source_count"] == 1
    assert snap["stats_json"]["edge_count"] == 3

    # 3. Verify overview & layer/domain grouping
    ov = client.get(f"/api/v1/dbt/projects/{pid}/overview").json()
    layer_names = [item["name"] for item in ov["layers"]]
    assert layer_names == ["ADS", "DWS", "DWD"]  # ordered by reuse_priority DESC
    assert ov["domains"][0]["name"] == "仓储主题"
    assert ov["model_doc_coverage"] == 1.0
    # 15 documented columns + 1 undocumented catalog-only column (etl_updated_at) => 15/16
    assert ov["column_doc_coverage"] == pytest.approx(15 / 16, rel=1e-3)

    # 4. Verify Chinese search & reuse_priority ordering (ADS > DWS > DWD)
    models = client.get(f"/api/v1/dbt/projects/{pid}/models", params={"q": "周转天数"}).json()
    assert len(models) == 2
    assert models[0]["warehouse_layer"] == "ADS"
    assert models[1]["warehouse_layer"] == "DWS"

    # 5. Verify ADR-0005 merge precedence on DWS model detail
    dws_uid = "model.enterprise_dw.dws_warehouse_product_turnover_days_rolling30d_di"
    detail = client.get(f"/api/v1/dbt/projects/{pid}/models/{dws_uid}").json()
    # YAML updated Chinese description wins over stale manifest text
    assert detail["description"] == "仓库商品近30天滚动周转天数汇总宽表"
    # ClickHouse 2-level normalized relation_fqn
    assert detail["relation_fqn"] == "warehouse.dws_warehouse_product_turnover_days_rolling30d_di"
    assert detail["last_run_status"] == "success"

    cols = {c["name"]: c for c in detail["columns"]}
    # Catalog wins on physical type (Float64 overrides manifest Float32)
    assert cols["turnover_days"]["data_type"] == "Float64"
    assert cols["warehouse_code"]["data_type"] == "LowCardinality(String)"
    # Catalog adds undocumented warehouse column
    assert "etl_updated_at" in cols
    assert cols["etl_updated_at"]["source_origin"] == "catalog"
    # Tests compute is_pk_like & is_nullable
    assert cols["record_id"]["is_pk_like"] is True
    assert cols["record_id"]["is_nullable"] is False
    assert cols["turnover_days"]["is_pk_like"] is False
    assert cols["turnover_days"]["is_nullable"] is True

    # 6. Verify column search by Chinese business meaning
    col_hits = client.get(f"/api/v1/dbt/projects/{pid}/columns/search", params={"q": "SKU"}).json()
    assert len(col_hits) >= 2
    assert all(hit["column_name"] == "product_code" for hit in col_hits)

    # 7. Verify multi-hop recursive lineage (source -> dwd -> dws -> ads)
    lineage = client.get(
        f"/api/v1/dbt/projects/{pid}/models/{dws_uid}/lineage",
        params={"direction": "both", "depth": 3},
    ).json()
    node_ids = {n["unique_id"] for n in lineage["nodes"]}
    assert "source.enterprise_dw.wms_raw.ods_wms_inventory" in node_ids
    assert "model.enterprise_dw.dwd_warehouse_product_inventory_di" in node_ids
    assert "model.enterprise_dw.ads_warehouse_inventory_dashboard" in node_ids
    assert len(lineage["edges"]) == 3

    # 8. Bind dbt Data Model -> Superset Physical Dataset
    bind = client.put(
        f"/api/v1/dbt/projects/{pid}/mappings/{dws_uid}",
        json={
            "superset_dataset_id": 42,
            "superset_table_name": "warehouse.dws_warehouse_product_turnover_days_rolling30d_di",
            "locked_columns_json": ["turnover_days"],
        },
    )
    assert bind.status_code == 200
    assert bind.json()["status"] == "manual_bound"
    assert bind.json()["superset_dataset_id"] == 42

    # 9. Verify failed upload records snapshot without overwriting active_snapshot_id
    bad_upload = client.post(
        f"/api/v1/dbt/projects/{pid}/artifacts/upload",
        files=[("files", ("broken.yml", b"models: [invalid: yaml: :::", "text/yaml"))],
    )
    assert bad_upload.status_code == 201
    assert bad_upload.json()["status"] == "failed"
    assert len(bad_upload.json()["parse_errors_json"]) == 1

    proj_after = client.get(f"/api/v1/dbt/projects/{pid}").json()
    assert proj_after["active_snapshot_id"] == snap["id"]


def test_yaml_and_sql_heuristic_fallback_without_manifest(client: TestClient):
    pid = client.post(
        "/api/v1/dbt/projects",
        json={"name": "yaml-only-dw", "adapter_type": "clickhouse"},
    ).json()["id"]

    zip_bytes = _build_fixture_zip(include_manifest=False)
    up = client.post(
        f"/api/v1/dbt/projects/{pid}/artifacts/upload",
        files=[("files", ("yaml_only.zip", zip_bytes, "application/zip"))],
    )
    assert up.status_code == 201
    snap = up.json()
    assert snap["has_manifest"] is False
    assert snap["stats_json"]["model_count"] == 3
    assert snap["stats_json"]["edge_count"] == 3

    ads_uid = "model.enterprise_dw.ads_warehouse_inventory_dashboard"
    lineage = client.get(
        f"/api/v1/dbt/projects/{pid}/models/{ads_uid}/lineage",
        params={"direction": "upstream", "depth": 4},
    ).json()
    assert all(e["confidence"] == "sql_heuristic" for e in lineage["edges"])
    assert len(lineage["edges"]) == 3


def test_security_zip_slip_and_disallowed_extension_blocked(client: TestClient):
    pid = client.post(
        "/api/v1/dbt/projects",
        json={"name": "security-test-dw", "adapter_type": "clickhouse"},
    ).json()["id"]

    # Zip-Slip path traversal must be blocked with 400
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("../../etc/evil.yml", "models: []")
    resp = client.post(
        f"/api/v1/dbt/projects/{pid}/artifacts/upload",
        files=[("files", ("evil.zip", buf.getvalue(), "application/zip"))],
    )
    assert resp.status_code == 400
    assert "path traversal" in resp.json()["detail"].lower()

    # Disallowed script file must be blocked with 400
    resp2 = client.post(
        f"/api/v1/dbt/projects/{pid}/artifacts/upload",
        files=[("files", ("payload.sh", b"#!/bin/sh\necho pwned", "text/plain"))],
    )
    assert resp2.status_code == 400
    assert "unsupported file extension" in resp2.json()["detail"].lower()


def test_local_directory_scan_sync_and_security_boundaries(
    client: TestClient, tmp_path, monkeypatch
):
    from app.core.config import get_settings

    # 1. Disabled by default when OCTOPUS_ALLOWED_LOCAL_ROOTS is unset
    monkeypatch.delenv("OCTOPUS_ALLOWED_LOCAL_ROOTS", raising=False)
    get_settings.cache_clear()

    pid = client.post(
        "/api/v1/dbt/projects",
        json={
            "name": "local-ro-dw",
            "adapter_type": "clickhouse",
            "connector_type": "local_ro",
            "local_path": str(FIXTURE_DIR),
        },
    ).json()["id"]

    disabled_resp = client.post(f"/api/v1/dbt/projects/{pid}/sync/local")
    assert disabled_resp.status_code == 400
    assert "disabled" in disabled_resp.json()["detail"].lower()

    # 2. Allowed root enables automatic scanning of dbt_project.yml + models/ + target/*
    monkeypatch.setenv("OCTOPUS_ALLOWED_LOCAL_ROOTS", f"{FIXTURE_DIR.parent},{tmp_path}")
    get_settings.cache_clear()

    ok_resp = client.post(f"/api/v1/dbt/projects/{pid}/sync/local")
    assert ok_resp.status_code == 201
    snap = ok_resp.json()
    assert snap["status"] == "ready"
    assert snap["trigger_type"] == "local_scan"
    assert snap["has_manifest"] is True
    assert snap["has_catalog"] is True
    assert snap["has_run_results"] is True
    assert snap["stats_json"]["model_count"] == 3
    assert snap["stats_json"]["edge_count"] == 3

    # 3. Path outside OCTOPUS_ALLOWED_LOCAL_ROOTS is blocked
    outside_resp = client.post(
        f"/api/v1/dbt/projects/{pid}/sync/local",
        json={"local_path": "/etc"},
    )
    assert outside_resp.status_code == 400
    assert "outside" in outside_resp.json()["detail"].lower()

    # 4. Symlink escape inside an allowed project folder pointing outside is blocked
    outside_secret = tmp_path / "outside_secret.yml"
    outside_secret.write_text("models: [{name: leaked}]", encoding="utf-8")
    proj_dir = tmp_path / "allowed_dbt_proj"
    (proj_dir / "models").mkdir(parents=True)
    (proj_dir / "models" / "escape.yml").symlink_to(outside_secret)

    # Restrict allowed root to only proj_dir so outside_secret is outside project root
    monkeypatch.setenv("OCTOPUS_ALLOWED_LOCAL_ROOTS", str(proj_dir))
    get_settings.cache_clear()

    symlink_resp = client.post(
        f"/api/v1/dbt/projects/{pid}/sync/local",
        json={"local_path": str(proj_dir)},
    )
    assert symlink_resp.status_code == 400
    assert "symlink escape" in symlink_resp.json()["detail"].lower()

    get_settings.cache_clear()
