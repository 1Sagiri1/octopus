import json
import os
import re
from pathlib import Path

import httpx
import pytest

from app.superset_bridge.client import SupersetClient

REPO_ROOT = Path(__file__).resolve().parents[2]
MANIFEST_PATH = (
    REPO_ROOT / "backend" / "tests" / "fixtures" / "sample_dbt_mysql" / "target" / "manifest.json"
)
DEMO_SQL_PATH = REPO_ROOT / "deploy" / "mysql-demo" / "init.sql"


def test_sample_dbt_mysql_manifest_matches_demo_mysql_init_sql():
    """Contract test: every dbt model (schema, alias) in the MySQL fixture must exist in demo init.sql."""
    manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    sql_text = DEMO_SQL_PATH.read_text(encoding="utf-8")

    # Track active USE <db> and CREATE TABLE statements in init.sql
    current_db = ""
    created_tables: set[tuple[str, str]] = set()
    for line in sql_text.splitlines():
        use_match = re.match(r"^\s*USE\s+`?([a-zA-Z0-9_]+)`?\s*;", line, re.IGNORECASE)
        if use_match:
            current_db = use_match.group(1).lower()
            continue
        tbl_match = re.match(
            r"^\s*CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?(?:`?([a-zA-Z0-9_]+)`?\.)?`?([a-zA-Z0-9_]+)`?",
            line,
            re.IGNORECASE,
        )
        if tbl_match:
            db_name = (tbl_match.group(1) or current_db).lower()
            tbl_name = tbl_match.group(2).lower()
            created_tables.add((db_name, tbl_name))

    missing: list[str] = []
    for node in (manifest.get("nodes") or {}).values():
        if node.get("resource_type") != "model":
            continue
        schema = str(node.get("schema") or "").lower()
        alias = str(node.get("alias") or node.get("name") or "").lower()
        if (schema, alias) not in created_tables:
            missing.append(f"{schema}.{alias}")

    assert not missing, (
        f"Models in manifest.json missing from deploy/mysql-demo/init.sql: {missing}"
    )


@pytest.mark.live_superset
def test_live_superset_login_csrf_and_chart_data_probe():
    """Optional live smoke test against a running Superset 6.1+ instance.

    Enable via: OCTOPUS_LIVE_SUPERSET_URL=http://localhost:8088 uv run pytest -m live_superset
    """
    base_url = os.environ.get("OCTOPUS_LIVE_SUPERSET_URL", "").strip()
    if not base_url:
        pytest.skip("OCTOPUS_LIVE_SUPERSET_URL not configured")

    username = os.environ.get("OCTOPUS_LIVE_SUPERSET_USER", "admin")
    password = os.environ.get("OCTOPUS_LIVE_SUPERSET_PASS", "admin")

    login_resp = httpx.post(
        f"{base_url.rstrip('/')}/api/v1/security/login",
        json={"username": username, "password": password, "provider": "db"},
        timeout=15,
    )
    assert login_resp.status_code == 200
    token = login_resp.json()["access_token"]

    client = SupersetClient(base_url=base_url, bearer_token=token)
    dbs = client.list_databases()
    assert isinstance(dbs, list)

    datasets = client.list_physical_datasets()
    if datasets:
        probe = client.probe_dataset_query(datasets[0].id)
        assert probe["ok"] is True
