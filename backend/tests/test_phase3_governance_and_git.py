import json
import shutil
import subprocess
from pathlib import Path

import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.core.database import Base, get_db
from app.main import create_app
from app.superset_bridge.client import SupersetClient
from app.superset_bridge.router import get_superset_client

FIXTURE_DIR = Path(__file__).parent / "fixtures" / "sample_dbt_mysql"


class _FakeSupersetState:
    def __init__(self):
        self.dashboards = {
            2: {
                "id": 2,
                "dashboard_title": "仓储库存周转总览看板（ADS）",
                "published": True,  # initially published directly in Superset (bypass!)
                "roles": [{"id": 5, "name": "Business_Viewer"}],
                "slug": "warehouse-overview",
                "position_json": json.dumps({"ROOT_ID": {"children": ["GRID_ID"]}}),
                "json_metadata": json.dumps({"refresh_frequency": 0}),
                "css": "",
            }
        }
        self.charts = {
            1: {
                "id": 1,
                "slice_name": "各仓库平均周转天数趋势",
                "viz_type": "echarts_timeseries_line",
                "datasource_id": 10,
                "params": json.dumps(
                    {
                        "x_axis": "stat_dt",
                        "groupby": ["warehouse_code"],
                        "metrics": [{"column": {"column_name": "avg_turnover_days"}}],
                    }
                ),
            },
            2: {
                "id": 2,
                "slice_name": "临时自定义 SQL 对比图",
                "viz_type": "echarts_timeseries_bar",
                "datasource_id": 20,
                "params": json.dumps({"x_axis": "warehouse_code", "columns": ["warehouse_code"]}),
            },
        }
        self.datasets = {
            10: {
                "id": 10,
                "table_name": "ads_warehouse_inventory_dashboard",
                "schema": "warehouse",
                "sql": None,
            },
            20: {
                "id": 20,
                "table_name": "adhoc_turnover_calc",
                "schema": "warehouse",
                "sql": (
                    "WITH base AS (SELECT warehouse_code, turnover_days "
                    "FROM warehouse.dws_warehouse_product_turnover_days_rolling30d_di) "
                    "SELECT warehouse_code, AVG(turnover_days) AS avg_td FROM base GROUP BY 1"
                ),
            },
        }
        self.deleted_charts: set[int] = set()

    def transport(self) -> httpx.MockTransport:
        state = self

        def handler(request: httpx.Request) -> httpx.Response:
            path = request.url.path
            if request.method == "GET" and path == "/api/v1/security/csrf_token/":
                return httpx.Response(200, json={"result": "csrf-ok"})
            if request.method == "GET" and path == "/api/v1/dashboard/":
                return httpx.Response(
                    200,
                    json={
                        "count": len(state.dashboards),
                        "result": list(state.dashboards.values()),
                    },
                )
            if request.method == "GET" and path == "/api/v1/dashboard/2":
                return httpx.Response(200, json={"result": state.dashboards[2]})
            if request.method == "GET" and path == "/api/v1/dashboard/2/charts":
                active_charts = [
                    {"id": cid, "slice_name": c["slice_name"], "form_data": json.loads(c["params"])}
                    for cid, c in state.charts.items()
                    if cid not in state.deleted_charts
                ]
                return httpx.Response(200, json={"result": active_charts})
            if request.method == "PUT" and path == "/api/v1/dashboard/2":
                assert request.headers.get("X-CSRFToken") == "csrf-ok"
                patch = json.loads(request.content.decode("utf-8"))
                state.dashboards[2].update(patch)
                return httpx.Response(200, json={"id": 2, "result": state.dashboards[2]})
            if request.method == "GET" and path.startswith("/api/v1/chart/"):
                cid = int(path.rstrip("/").split("/")[-1])
                if cid in state.deleted_charts or cid not in state.charts:
                    return httpx.Response(404, json={"message": "Chart not found"})
                return httpx.Response(200, json={"result": state.charts[cid]})
            if request.method == "PUT" and path.startswith("/api/v1/chart/"):
                assert request.headers.get("X-CSRFToken") == "csrf-ok"
                cid = int(path.rstrip("/").split("/")[-1])
                patch = json.loads(request.content.decode("utf-8"))
                state.charts[cid].update(patch)
                return httpx.Response(200, json={"id": cid, "result": state.charts[cid]})
            if request.method == "GET" and path.startswith("/api/v1/dataset/"):
                ds_id = int(path.rstrip("/").split("/")[-1])
                if ds_id not in state.datasets:
                    return httpx.Response(404, json={"message": "Dataset not found"})
                return httpx.Response(200, json={"result": state.datasets[ds_id]})
            if request.method == "POST" and path == "/api/v1/chart/data":
                assert request.headers.get("X-CSRFToken") == "csrf-ok"
                return httpx.Response(200, json={"result": [{"rowcount": 1, "status": "success"}]})
            return httpx.Response(404, json={"message": f"Unhandled {request.method} {path}"})

        return httpx.MockTransport(handler)


@pytest.fixture()
def env(tmp_path, monkeypatch):
    from app.core.config import get_settings

    fernet_key = Fernet.generate_key().decode("utf-8")
    monkeypatch.setenv("OCTOPUS_ALLOWED_LOCAL_ROOTS", f"{FIXTURE_DIR.parent},{tmp_path}")
    monkeypatch.setenv("OCTOPUS_ENCRYPTION_KEY", fernet_key)
    get_settings.cache_clear()

    db_file = tmp_path / "test_phase3.db"
    engine = create_engine(f"sqlite:///{db_file}", connect_args={"check_same_thread": False})
    SessionFactory = sessionmaker(
        bind=engine, autoflush=False, autocommit=False, expire_on_commit=False
    )
    Base.metadata.create_all(bind=engine)

    app = create_app(session_factory=SessionFactory, init_db=False)

    def override_get_db():
        db = SessionFactory()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    with TestClient(app) as client:
        yield client, app, tmp_path

    engine.dispose()
    get_settings.cache_clear()


def test_governance_sync_prepublish_publish_drift_offline_and_rollback(env):
    client, app, _ = env
    fake = _FakeSupersetState()
    app.dependency_overrides[get_superset_client] = lambda: SupersetClient(
        base_url="http://superset.local",
        bearer_token="admin-jwt",
        transport=fake.transport(),
    )

    # 1. Ingest MySQL dbt project & bind ADS model -> Dataset #10
    pid = client.post(
        "/api/v1/dbt/projects",
        json={
            "name": "gov-mysql-dw",
            "adapter_type": "mysql",
            "superset_database_id": 1,
            "connector_type": "local_ro",
            "local_path": str(FIXTURE_DIR),
        },
    ).json()["id"]
    assert client.post(f"/api/v1/dbt/projects/{pid}/sync/local").status_code == 201

    ads_uid = "model.enterprise_dw.ads_warehouse_inventory_dashboard"
    client.put(
        f"/api/v1/dbt/projects/{pid}/mappings/{ads_uid}",
        json={
            "superset_dataset_id": 10,
            "superset_table_name": "warehouse.ads_warehouse_inventory_dashboard",
        },
    )

    # 2. Sync dashboards -> detects bypassed direct publish in Superset
    sync_resp = client.post("/api/v1/governance/dashboards/sync")
    assert sync_resp.status_code == 200
    assert sync_resp.json()["dashboards"][0]["drift_status"] == "bypassed"

    # 3. 6-point Pre-publish check resolves physical mapping AND sqlglot Ad-hoc SQL ref
    chk = client.post("/api/v1/governance/dashboards/2/prepublish-check")
    assert chk.status_code == 200
    report = chk.json()
    assert report["passed"] is True
    assert report["blocking_errors"] == 0
    assert len(report["checks"]) == 6
    ref_types = {r["ref_type"] for r in report["model_refs"]}
    assert ref_types == {"physical_mapping", "adhoc_sql_ref"}
    ref_uids = {r["model_unique_id"] for r in report["model_refs"]}
    assert "model.enterprise_dw.dws_warehouse_product_turnover_days_rolling30d_di" in ref_uids

    # 4. Publish -> creates immutable Release v1, clears bypassed status
    pub = client.post("/api/v1/governance/dashboards/2/publish", json={"allow_warnings": True})
    assert pub.status_code == 200
    assert pub.json()["version_number"] == 1
    v1_release_id = pub.json()["release_id"]

    # 5. Simulate breaking dbt drift: upload a new schema.yml dropping `avg_turnover_days`
    broken_yaml = b"""
version: 2
models:
  - name: ads_warehouse_inventory_dashboard
    description: updated ads model
    columns:
      - name: stat_dt
        description: date
      - name: warehouse_code
        description: wh
      - name: total_inventory_amount
        description: amount
"""
    up = client.post(
        f"/api/v1/dbt/projects/{pid}/artifacts/upload",
        files=[("files", ("schema.yml", broken_yaml, "text/yaml"))],
    )
    assert up.status_code == 201

    # Invariant (Round 3): Published dashboard is marked DRIFTED, NEVER auto-offlined!
    gov_detail = client.get("/api/v1/governance/dashboards/2").json()
    assert gov_detail["state"] == "published"
    assert gov_detail["drift_status"] == "drifted"
    assert any(d["type"] == "columns_removed" for d in gov_detail["drift_details_json"])
    assert fake.dashboards[2]["published"] is True

    # 6. Manual Offline sets Superset published=False and Octopus state='offline'
    off = client.post("/api/v1/governance/dashboards/2/offline")
    assert off.status_code == 200
    assert off.json()["state"] == "offline"
    assert fake.dashboards[2]["published"] is False

    # 7. Mutate dashboard in Superset, then rollback to v1 -> restores title & creates v2
    fake.dashboards[2]["dashboard_title"] = "被改坏的标题"
    rb = client.post(f"/api/v1/governance/dashboards/2/rollback/{v1_release_id}")
    assert rb.status_code == 200
    assert rb.json()["new_version_number"] == 2
    assert fake.dashboards[2]["dashboard_title"] == "仓储库存周转总览看板（ADS）"

    # 8. Rollback pre-check aborts with 409 if a chart was deleted in Superset
    fake.deleted_charts.add(1)
    rb_fail = client.post(f"/api/v1/governance/dashboards/2/rollback/{v1_release_id}")
    assert rb_fail.status_code == 409
    assert "Chart #1" in rb_fail.json()["detail"]

    # 9. Audit logs contain governance actions
    logs = client.get("/api/v1/governance/audit-logs", params={"limit": 50}).json()
    actions = {log["action"] for log in logs}
    assert {
        "governance_dashboards_synced",
        "dashboard_prepublish_checked",
        "dashboard_published",
        "dashboard_drift_detected",
        "dashboard_offlined",
        "dashboard_rolled_back",
    }.issubset(actions)


def test_git_readonly_sync_with_encrypted_config(env):
    client, _app, tmp_path = env

    # Build a real local git repository containing the MySQL dbt fixture
    repo_dir = tmp_path / "dbt_git_repo"
    shutil.copytree(FIXTURE_DIR, repo_dir)
    subprocess.run(["git", "init", "-b", "main"], cwd=repo_dir, check=True, capture_output=True)
    subprocess.run(
        ["git", "config", "user.email", "ci@example.com"],
        cwd=repo_dir,
        check=True,
        capture_output=True,
    )
    subprocess.run(
        ["git", "config", "user.name", "CI"], cwd=repo_dir, check=True, capture_output=True
    )
    subprocess.run(["git", "add", "."], cwd=repo_dir, check=True, capture_output=True)
    subprocess.run(
        ["git", "commit", "-m", "initial dbt"], cwd=repo_dir, check=True, capture_output=True
    )
    expected_sha = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=repo_dir, check=True, capture_output=True, text=True
    ).stdout.strip()

    pid = client.post(
        "/api/v1/dbt/projects",
        json={"name": "git-mysql-dw", "adapter_type": "mysql", "connector_type": "git"},
    ).json()["id"]

    # Embedded credentials in URL must be rejected
    bad_url = client.put(
        f"/api/v1/dbt/projects/{pid}/git-config",
        json={"repo_url": "https://user:secret@github.com/org/repo.git", "branch": "main"},
    )
    assert bad_url.status_code == 400

    # Save encrypted Git config & run read-only shallow sync
    save_cfg = client.put(
        f"/api/v1/dbt/projects/{pid}/git-config",
        json={"repo_url": f"file://{repo_dir}", "branch": "main", "token": "ro-pat-secret"},
    )
    assert save_cfg.status_code == 200

    sync = client.post(f"/api/v1/dbt/projects/{pid}/sync/git")
    assert sync.status_code == 201
    snap = sync.json()
    assert snap["status"] == "ready"
    assert snap["trigger_type"] == "git_sync"
    assert snap["git_commit_hash"] == expected_sha
    assert snap["stats_json"]["model_count"] == 3
