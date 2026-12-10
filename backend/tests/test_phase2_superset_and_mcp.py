import json
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app.core.database import Base, get_db
from app.main import create_app
from app.models.entities import AuditLog
from app.superset_bridge.client import SupersetClient
from app.superset_bridge.router import get_superset_client

FIXTURE_DIR = Path(__file__).parent / "fixtures" / "sample_dbt_mysql"


def _make_mock_superset_transport(recorded_puts: list[dict]) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers.get("Authorization") == "Bearer user-personal-jwt"
        path = request.url.path
        if request.method == "GET" and path == "/api/v1/security/csrf_token/":
            return httpx.Response(
                200,
                json={"result": "mock-csrf-token"},
                headers={"Set-Cookie": "session=mock-session; Path=/"},
            )
        if request.method == "GET" and path == "/api/v1/database/":
            return httpx.Response(
                200,
                json={
                    "result": [
                        {"id": 1, "database_name": "prod-mysql-dw", "backend": "mysql"},
                    ]
                },
            )
        if request.method == "GET" and path == "/api/v1/dataset/":
            return httpx.Response(
                200,
                json={
                    "count": 4,
                    "result": [
                        {
                            "id": 101,
                            "schema": "warehouse",
                            "table_name": "dws_warehouse_product_turnover_days_rolling30d_di",
                            "sql": None,
                            "database": {"id": 1, "database_name": "prod-mysql-dw"},
                        },
                        # Two duplicates for ads_warehouse_inventory_dashboard -> must be ambiguous!
                        {
                            "id": 201,
                            "schema": "warehouse",
                            "table_name": "ads_warehouse_inventory_dashboard",
                            "sql": None,
                            "database": {"id": 1, "database_name": "prod-mysql-dw"},
                        },
                        {
                            "id": 202,
                            "schema": "warehouse",
                            "table_name": "ads_warehouse_inventory_dashboard",
                            "sql": None,
                            "database": {"id": 1, "database_name": "prod-mysql-dw"},
                        },
                        # Virtual dataset must be ignored for physical 1:1 matching
                        {
                            "id": 301,
                            "schema": "warehouse",
                            "table_name": "dwd_warehouse_product_inventory_di",
                            "sql": "SELECT * FROM warehouse.dwd_warehouse_product_inventory_di",
                            "database": {"id": 1, "database_name": "prod-mysql-dw"},
                        },
                    ],
                },
            )
        if request.method == "POST" and path == "/api/v1/dataset/":
            assert request.headers.get("X-CSRFToken") == "mock-csrf-token"
            body = json.loads(request.content.decode("utf-8"))
            assert body["database"] == 1
            assert body["table_name"] == "dwd_warehouse_product_inventory_di"
            return httpx.Response(201, json={"id": 401})
        if request.method == "GET" and path == "/api/v1/dataset/101":
            return httpx.Response(
                200,
                json={
                    "result": {
                        "id": 101,
                        "table_name": "dws_warehouse_product_turnover_days_rolling30d_di",
                        "description": "",
                        "sql": None,
                        "columns": [
                            {
                                "id": 1,
                                "column_name": "warehouse_code",
                                "type": "VARCHAR(32)",
                                "verbose_name": None,
                                "description": None,
                            },
                            {
                                "id": 2,
                                "column_name": "turnover_days",
                                "type": "DECIMAL(10, 2)",
                                "verbose_name": "人工精修周转天数",
                                "description": "人工精修口径",
                            },
                        ],
                    }
                },
            )
        if request.method == "PUT" and path == "/api/v1/dataset/101":
            assert request.headers.get("X-CSRFToken") == "mock-csrf-token"
            payload = json.loads(request.content.decode("utf-8"))
            recorded_puts.append(payload)
            return httpx.Response(200, json={"id": 101, "result": payload})
        return httpx.Response(404, json={"message": f"Unhandled {request.method} {path}"})

    return httpx.MockTransport(handler)


@pytest.fixture()
def env(tmp_path, monkeypatch):
    from app.core.config import get_settings

    monkeypatch.setenv("OCTOPUS_ALLOWED_LOCAL_ROOTS", str(FIXTURE_DIR.parent))
    get_settings.cache_clear()

    db_file = tmp_path / "test_phase2.db"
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
        yield client, app, SessionFactory

    engine.dispose()
    get_settings.cache_clear()


def test_superset_bridge_auto_match_create_and_locked_writeback(env):
    client, app, _ = env
    recorded_puts: list[dict] = []
    mock_transport = _make_mock_superset_transport(recorded_puts)

    # Create project & sync local MySQL dbt fixture
    pid = client.post(
        "/api/v1/dbt/projects",
        json={
            "name": "mysql-bi-dw",
            "adapter_type": "mysql",
            "superset_database_id": 1,
            "connector_type": "local_ro",
            "local_path": str(FIXTURE_DIR),
        },
    ).json()["id"]
    assert client.post(f"/api/v1/dbt/projects/{pid}/sync/local").status_code == 201

    # Missing personal X-Superset-Token must fail with 401 (ADR-0003)
    unauth = client.post(f"/api/v1/superset/projects/{pid}/auto-match")
    assert unauth.status_code == 401

    # Wire mock Superset transport respecting per-user header
    app.dependency_overrides[get_superset_client] = lambda: SupersetClient(
        base_url="http://superset.local",
        bearer_token="user-personal-jwt",
        transport=mock_transport,
    )

    # 1. Auto-match: 1 unique (DWS->101), 1 ambiguous (ADS->201/202), 1 unmatched (DWD virtual)
    match = client.post(f"/api/v1/superset/projects/{pid}/auto-match")
    assert match.status_code == 200
    data = match.json()
    assert data["auto_matched"] == 1
    assert data["ambiguous"] == 1
    assert data["unmatched"] == 1
    assert len(data["ambiguous_items"][0]["candidates"]) == 2

    # 2. One-click create Physical Dataset for unmatched DWD model
    dwd_uid = "model.enterprise_dw.dwd_warehouse_product_inventory_di"
    created = client.post(f"/api/v1/superset/projects/{pid}/models/{dwd_uid}/create-dataset")
    assert created.status_code == 200
    assert created.json()["superset_dataset_id"] == 401
    assert created.json()["status"] == "auto_matched"

    # 3. Lock turnover_days column, then write back Chinese descriptions (ADR-0006)
    dws_uid = "model.enterprise_dw.dws_warehouse_product_turnover_days_rolling30d_di"
    lock_resp = client.patch(
        f"/api/v1/superset/projects/{pid}/mappings/{dws_uid}/locks",
        json={"locked_columns_json": ["turnover_days"]},
    )
    assert lock_resp.status_code == 200

    wb = client.post(
        f"/api/v1/superset/projects/{pid}/writeback",
        json={"model_unique_ids": [dws_uid], "dry_run": False},
    )
    assert wb.status_code == 200
    wb_item = wb.json()["results"][0]
    assert wb_item["model_description_updated"] is True
    assert "warehouse_code" in wb_item["updated_columns"]
    assert "turnover_days" in wb_item["skipped_locked_columns"]
    assert "turnover_days" not in wb_item["updated_columns"]

    # Verify PUT payload preserved locked column text & wrote warehouse_code Chinese label
    assert len(recorded_puts) == 1
    cols_sent = {c["column_name"]: c for c in recorded_puts[0]["columns"]}
    assert cols_sent["warehouse_code"]["verbose_name"] == "仓库编码"
    assert cols_sent["turnover_days"]["verbose_name"] == "人工精修周转天数"


def test_mcp_streamable_http_auth_tools_sanitization_and_audit(env):
    client, _app, SessionFactory = env

    # Seed project + snapshot + 1:1 mapping
    pid = client.post(
        "/api/v1/dbt/projects",
        json={
            "name": "mysql-mcp-dw",
            "adapter_type": "mysql",
            "superset_database_id": 1,
            "connector_type": "local_ro",
            "local_path": str(FIXTURE_DIR),
        },
    ).json()["id"]
    assert client.post(f"/api/v1/dbt/projects/{pid}/sync/local").status_code == 201

    dws_uid = "model.enterprise_dw.dws_warehouse_product_turnover_days_rolling30d_di"
    client.put(
        f"/api/v1/dbt/projects/{pid}/mappings/{dws_uid}",
        json={
            "superset_dataset_id": 101,
            "superset_table_name": "warehouse.dws_warehouse_product_turnover_days_rolling30d_di",
        },
    )

    # 1. Unauthenticated /mcp call blocked with 401
    unauth = client.post(
        "/mcp/",
        json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
    )
    assert unauth.status_code == 401

    # 2. Generate personal MCP token
    tok_resp = client.post(
        "/api/v1/mcp/tokens",
        json={"name": "cursor-laptop", "superset_username": "alice_bi"},
    )
    assert tok_resp.status_code == 201
    token_data = tok_resp.json()
    raw_token = token_data["token"]
    assert raw_token.startswith("oct_")
    assert "octopus-dbt" in token_data["client_config_snippet"]["mcpServers"]
    assert "superset" in token_data["client_config_snippet"]["mcpServers"]

    # 3. Real Streamable HTTP MCP handshake: initialize -> tools/list -> tools/call
    mcp_headers = {
        "Authorization": f"Bearer {raw_token}",
        "Accept": "application/json, text/event-stream",
        "Content-Type": "application/json",
    }
    init_resp = client.post(
        "/mcp/",
        headers=mcp_headers,
        json={
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-03-26",
                "capabilities": {},
                "clientInfo": {"name": "pytest-client", "version": "1.0"},
            },
        },
    )
    assert init_resp.status_code == 200
    session_id = init_resp.headers.get("mcp-session-id")
    if session_id:
        mcp_headers["mcp-session-id"] = session_id

    def _parse_mcp_body(resp: httpx.Response) -> dict:
        ctype = resp.headers.get("content-type", "")
        if "text/event-stream" in ctype:
            for line in resp.text.splitlines():
                if line.startswith("data:"):
                    return json.loads(line[5:].strip())
        return resp.json()

    list_resp = client.post(
        "/mcp/",
        headers=mcp_headers,
        json={"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
    )
    assert list_resp.status_code == 200
    tool_names = {t["name"] for t in _parse_mcp_body(list_resp)["result"]["tools"]}
    assert {
        "search_dbt_models",
        "get_model_detail",
        "get_model_lineage",
        "list_warehouse_layers",
        "list_business_domains",
        "resolve_superset_dataset",
    }.issubset(tool_names)

    # Call search_dbt_models and verify security_notice + ADS > DWS priority ordering
    search_resp = client.post(
        "/mcp/",
        headers=mcp_headers,
        json={
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {"name": "search_dbt_models", "arguments": {"query": "周转天数"}},
        },
    )
    assert search_resp.status_code == 200
    search_result = _parse_mcp_body(search_resp)["result"]
    structured = search_result.get("structuredContent") or json.loads(
        search_result["content"][0]["text"]
    )
    assert "UNTRUSTED_METADATA_DATA" in structured["security_notice"]
    assert structured["data"]["models"][0]["warehouse_layer"] == "ADS"
    assert structured["data"]["models"][1]["warehouse_layer"] == "DWS"

    # Call resolve_superset_dataset
    resolve_resp = client.post(
        "/mcp/",
        headers=mcp_headers,
        json={
            "jsonrpc": "2.0",
            "id": 4,
            "method": "tools/call",
            "params": {"name": "resolve_superset_dataset", "arguments": {"unique_id": dws_uid}},
        },
    )
    assert resolve_resp.status_code == 200
    res_body = _parse_mcp_body(resolve_resp)["result"]
    res_structured = res_body.get("structuredContent") or json.loads(res_body["content"][0]["text"])
    assert res_structured["data"]["superset_dataset_id"] == 101

    # Verify per-user AuditLog recorded under alice_bi
    with SessionFactory() as db:
        logs = list(
            db.scalars(
                select(AuditLog).where(
                    AuditLog.actor == "alice_bi",
                    AuditLog.action.like("mcp_tool:%"),
                )
            ).all()
        )
        assert len(logs) >= 2

    # 4. Revoking token immediately blocks further /mcp requests
    assert client.delete(f"/api/v1/mcp/tokens/{token_data['id']}").status_code == 204
    revoked = client.post(
        "/mcp/",
        headers=mcp_headers,
        json={"jsonrpc": "2.0", "id": 5, "method": "tools/list", "params": {}},
    )
    assert revoked.status_code == 401


def test_db_vs_dbt_schema_drift_detects_missing_and_undocumented_columns(env):
    client, app, _ = env
    pid = client.post(
        "/api/v1/dbt/projects",
        json={
            "name": "mysql-drift-dw",
            "adapter_type": "mysql",
            "superset_database_id": 1,
            "connector_type": "local_ro",
            "local_path": str(FIXTURE_DIR),
        },
    ).json()["id"]
    assert client.post(f"/api/v1/dbt/projects/{pid}/sync/local").status_code == 201

    dws_uid = "model.enterprise_dw.dws_warehouse_product_turnover_days_rolling30d_di"
    assert (
        client.put(
            f"/api/v1/dbt/projects/{pid}/mappings/{dws_uid}",
            json={
                "superset_dataset_id": 101,
                "superset_table_name": "warehouse.dws_warehouse_product_turnover_days_rolling30d_di",
            },
        ).status_code
        == 200
    )

    def drift_handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET" and request.url.path == "/api/v1/dataset/101":
            return httpx.Response(
                200,
                json={
                    "result": {
                        "id": 101,
                        "table_name": "dws_warehouse_product_turnover_days_rolling30d_di",
                        "columns": [
                            {"column_name": "warehouse_code"},
                            {"column_name": "extra_live_mysql_col"},
                        ],
                    }
                },
            )
        return httpx.Response(404)

    app.dependency_overrides[get_superset_client] = lambda: SupersetClient(
        base_url="http://superset.local",
        bearer_token="user-personal-jwt",
        transport=httpx.MockTransport(drift_handler),
    )

    resp = client.post(f"/api/v1/superset/projects/{pid}/schema-drift")
    assert resp.status_code == 200
    payload = resp.json()
    assert payload["checked_models"] == 1
    assert payload["drifted_models"] == 1
    item = payload["items"][0]
    assert item["is_drifted"] is True
    assert "turnover_days" in item["missing_in_db"]
    assert item["undocumented_in_dbt"] == ["extra_live_mysql_col"]
