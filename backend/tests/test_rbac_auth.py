import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.core import auth as core_auth
from app.core.database import Base, get_db
from app.main import create_app


@pytest.fixture()
def auth_client(tmp_path, monkeypatch):
    from app.core.config import get_settings

    monkeypatch.setenv("OCTOPUS_AUTH_ENABLED", "true")
    get_settings.cache_clear()
    core_auth.clear_identity_cache()

    db_file = tmp_path / "test_rbac.db"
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

    users_by_token = {
        "tok-super": core_auth.AuthenticatedUser(
            "admin", "a@x.com", frozenset({"Admin"}), "tok-super"
        ),
        "tok-bi": core_auth.AuthenticatedUser(
            "bi_admin", "b@x.com", frozenset({"BI_Admin"}), "tok-bi"
        ),
        "tok-viewer": core_auth.AuthenticatedUser(
            "viewer_demo", "v@x.com", frozenset({"Business_Viewer"}), "tok-viewer"
        ),
    }

    def fake_verify(token: str, *, superset_base_url=None, transport=None):
        user = users_by_token.get(token.strip())
        if not user:
            from fastapi import HTTPException

            raise HTTPException(status_code=401, detail="Invalid token")
        return user

    monkeypatch.setattr(core_auth, "verify_superset_bearer_token", fake_verify)

    with TestClient(app) as client:
        yield client

    engine.dispose()
    core_auth.clear_identity_cache()
    get_settings.cache_clear()


def test_backend_rbac_enforces_super_admin_bi_admin_and_viewer_boundaries(auth_client: TestClient):
    # 1. Unauthenticated requests rejected with 401
    assert auth_client.get("/api/v1/dbt/projects").status_code == 401
    assert auth_client.get("/api/v1/governance/dashboards").status_code == 401
    assert auth_client.get("/api/v1/mcp/tokens").status_code == 401

    h_super = {"Authorization": "Bearer tok-super"}
    h_bi = {"Authorization": "Bearer tok-bi"}
    h_viewer = {"Authorization": "Bearer tok-viewer"}

    # 2. Business Viewer is strictly BLOCKED (403) from ALL admin/BI endpoints
    assert auth_client.get("/api/v1/auth/me", headers=h_viewer).json()["role_tier"] == "viewer"
    assert auth_client.get("/api/v1/dbt/projects", headers=h_viewer).status_code == 403
    assert auth_client.get("/api/v1/governance/dashboards", headers=h_viewer).status_code == 403
    assert auth_client.get("/api/v1/governance/audit-logs", headers=h_viewer).status_code == 403
    assert auth_client.get("/api/v1/mcp/tokens", headers=h_viewer).status_code == 403

    # 3. Super Admin creates dbt project; BI Admin cannot create/delete projects or read audit logs
    assert (
        auth_client.post(
            "/api/v1/dbt/projects",
            headers=h_bi,
            json={"name": "forbidden-proj", "adapter_type": "mysql"},
        ).status_code
        == 403
    )
    created = auth_client.post(
        "/api/v1/dbt/projects",
        headers=h_super,
        json={"name": "rbac-mysql-dw", "adapter_type": "mysql"},
    )
    assert created.status_code == 201
    pid = created.json()["id"]

    # BI Admin CAN list projects & read governance dashboards, CANNOT delete project or read full audit logs
    assert auth_client.get("/api/v1/dbt/projects", headers=h_bi).status_code == 200
    assert auth_client.get("/api/v1/governance/dashboards", headers=h_bi).status_code == 200
    assert auth_client.delete(f"/api/v1/dbt/projects/{pid}", headers=h_bi).status_code == 403
    assert auth_client.get("/api/v1/governance/audit-logs", headers=h_bi).status_code == 403
    assert auth_client.get("/api/v1/governance/audit-logs", headers=h_super).status_code == 200

    # 4. BI Admin can only mint MCP token for their own username (cannot impersonate admin)
    impersonate = auth_client.post(
        "/api/v1/mcp/tokens",
        headers=h_bi,
        json={"name": "spoof", "superset_username": "admin"},
    )
    assert impersonate.status_code == 403

    own_tok = auth_client.post(
        "/api/v1/mcp/tokens",
        headers=h_bi,
        json={"name": "my-laptop", "superset_username": "bi_admin"},
    )
    assert own_tok.status_code == 201

    # 5. Business Viewer CAN manage own BI Portal favorites (and cannot access admin endpoints)
    fav_add = auth_client.post("/api/v1/portal/favorites/2", headers=h_viewer)
    assert fav_add.status_code == 201
    assert fav_add.json()["is_favorite"] is True
    fav_del = auth_client.delete("/api/v1/portal/favorites/2", headers=h_viewer)
    assert fav_del.status_code == 204


def test_verify_superset_bearer_token_parses_me_roles_response():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/api/v1/me/roles/"
        return httpx.Response(
            200,
            json={
                "result": {
                    "username": "alice_bi",
                    "email": "alice@corp.com",
                    "isActive": True,
                    "roles": {"BI_Admin": [["can_read", "Dashboard"]]},
                }
            },
        )

    user = core_auth.verify_superset_bearer_token(
        "raw-jwt",
        superset_base_url="http://superset.local",
        transport=httpx.MockTransport(handler),
    )
    assert user.username == "alice_bi"
    assert user.role_tier == "bi_admin"
    assert user.is_bi_admin is True
    assert user.is_super_admin is False
