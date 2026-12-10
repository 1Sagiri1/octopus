import json
from dataclasses import dataclass
from typing import Any

import httpx


class SupersetClientError(RuntimeError):
    """Raised when a per-user Superset REST API request fails."""

    def __init__(self, message: str, status_code: int = 502):
        super().__init__(message)
        self.status_code = status_code


@dataclass
class SupersetDatasetSummary:
    id: int
    database_id: int | None
    database_name: str
    schema: str
    table_name: str
    is_virtual: bool


class SupersetClient:
    """Thin per-user Superset REST API v1 client (ADR-0003: zero shared superadmin)."""

    def __init__(
        self,
        base_url: str,
        bearer_token: str,
        *,
        timeout: float = 20.0,
        transport: httpx.BaseTransport | None = None,
    ):
        if not bearer_token or not bearer_token.strip():
            raise SupersetClientError(
                "Missing per-user Superset Bearer token (X-Superset-Token).", status_code=401
            )
        self.base_url = base_url.rstrip("/")
        self._token = bearer_token.strip()
        self._timeout = timeout
        self._transport = transport

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self._token}",
            "Accept": "application/json",
            "Content-Type": "application/json",
        }

    def _request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        url = f"{self.base_url}{path}"
        headers = self._headers()
        try:
            with httpx.Client(timeout=self._timeout, transport=self._transport) as client:
                if method.upper() in ("POST", "PUT", "PATCH", "DELETE"):
                    csrf_resp = client.get(
                        f"{self.base_url}/api/v1/security/csrf_token/",
                        headers=headers,
                    )
                    if csrf_resp.status_code == 200 and csrf_resp.content:
                        csrf_token = (csrf_resp.json() or {}).get("result")
                        if csrf_token:
                            headers["X-CSRFToken"] = str(csrf_token)
                            headers["Referer"] = f"{self.base_url}/"

                resp = client.request(method, url, headers=headers, params=params, json=json_body)
        except httpx.HTTPError as exc:
            raise SupersetClientError(
                f"Failed to connect to Superset at {url}: {exc}", 502
            ) from exc

        if resp.status_code >= 400:
            detail = resp.text[:400]
            try:
                body = resp.json()
                detail = str(body.get("message") or body.get("errors") or detail)
            except Exception:
                pass
            raise SupersetClientError(
                f"Superset API {method} {path} returned {resp.status_code}: {detail}",
                status_code=resp.status_code,
            )
        return resp.json() if resp.content else {}

    def list_databases(self) -> list[dict[str, Any]]:
        payload = self._request(
            "GET",
            "/api/v1/database/",
            params={"q": json.dumps({"page": 0, "page_size": 100})},
        )
        out: list[dict[str, Any]] = []
        for item in payload.get("result") or []:
            out.append(
                {
                    "id": item.get("id"),
                    "database_name": item.get("database_name", ""),
                    "backend": item.get("backend", ""),
                }
            )
        return out

    def list_physical_datasets(
        self, database_id: int | None = None
    ) -> list[SupersetDatasetSummary]:
        datasets: list[SupersetDatasetSummary] = []
        page = 0
        page_size = 100
        while True:
            query: dict[str, Any] = {"page": page, "page_size": page_size}
            if database_id is not None:
                query["filters"] = [
                    {"col": "database", "opr": "rel_o_m", "value": database_id},
                ]
            payload = self._request("GET", "/api/v1/dataset/", params={"q": json.dumps(query)})
            rows = payload.get("result") or []
            for row in rows:
                is_virtual = bool((row.get("sql") or "").strip()) or row.get("kind") == "virtual"
                if is_virtual:
                    continue
                db_info = row.get("database") or {}
                db_id = db_info.get("id") if isinstance(db_info, dict) else row.get("database_id")
                db_name = db_info.get("database_name", "") if isinstance(db_info, dict) else ""
                datasets.append(
                    SupersetDatasetSummary(
                        id=int(row["id"]),
                        database_id=int(db_id) if db_id is not None else None,
                        database_name=str(db_name),
                        schema=str(row.get("schema") or ""),
                        table_name=str(row.get("table_name") or ""),
                        is_virtual=False,
                    )
                )
            total = int(payload.get("count") or len(datasets))
            if not rows or (page + 1) * page_size >= total:
                break
            page += 1
        return datasets

    def get_dataset(self, dataset_id: int) -> dict[str, Any]:
        payload = self._request("GET", f"/api/v1/dataset/{dataset_id}")
        return payload.get("result") or payload

    def create_physical_dataset(
        self, *, database_id: int, schema: str, table_name: str
    ) -> dict[str, Any]:
        body: dict[str, Any] = {
            "database": database_id,
            "table_name": table_name,
        }
        if schema:
            body["schema"] = schema
        return self._request("POST", "/api/v1/dataset/", json_body=body)

    def update_dataset_descriptions(
        self,
        dataset_id: int,
        *,
        model_description: str | None,
        column_descriptions: dict[str, str],
        locked_columns: set[str],
        dry_run: bool = False,
    ) -> dict[str, Any]:
        """Controlled one-way writeback (ADR-0006): documentation fields only.

        Never alters SQL, physical table name, schema, or admin-locked columns.
        """
        current = self.get_dataset(dataset_id)
        if (current.get("sql") or "").strip():
            raise SupersetClientError(
                f"Refusing writeback to Virtual Dataset #{dataset_id}; "
                "only Physical Datasets mapped 1:1 to a Data Model may receive writeback.",
                status_code=400,
            )

        updated_columns: list[str] = []
        skipped_locked: list[str] = []
        new_columns_payload: list[dict[str, Any]] = []

        for col in current.get("columns") or []:
            cname = str(col.get("column_name") or "")
            col_entry: dict[str, Any] = {
                "id": col.get("id"),
                "column_name": cname,
                "type": col.get("type"),
                "verbose_name": col.get("verbose_name"),
                "description": col.get("description"),
                "is_dttm": bool(col.get("is_dttm", False)),
                "filterable": bool(col.get("filterable", True)),
                "groupby": bool(col.get("groupby", True)),
                "expression": col.get("expression"),
            }
            if cname in locked_columns:
                if cname in column_descriptions:
                    skipped_locked.append(cname)
            elif cname in column_descriptions and column_descriptions[cname].strip():
                doc_text = column_descriptions[cname].strip()
                # Short label goes into verbose_name (<=64 chars) and full prose into description
                short_label = doc_text.split("（", 1)[0].split("(", 1)[0][:64]
                if col_entry["description"] != doc_text or col_entry["verbose_name"] != short_label:
                    col_entry["description"] = doc_text
                    col_entry["verbose_name"] = short_label
                    updated_columns.append(cname)
            new_columns_payload.append(col_entry)

        model_desc_changed = bool(
            model_description
            and model_description.strip()
            and (current.get("description") or "").strip() != model_description.strip()
        )

        if not dry_run and (model_desc_changed or updated_columns):
            put_body: dict[str, Any] = {"columns": new_columns_payload}
            if model_description and model_description.strip():
                put_body["description"] = model_description.strip()
            self._request("PUT", f"/api/v1/dataset/{dataset_id}", json_body=put_body)

        return {
            "dataset_id": dataset_id,
            "dry_run": dry_run,
            "model_description_updated": model_desc_changed,
            "updated_columns": updated_columns,
            "skipped_locked_columns": skipped_locked,
        }

    def list_dashboards(self) -> list[dict[str, Any]]:
        dashboards: list[dict[str, Any]] = []
        page = 0
        page_size = 100
        while True:
            payload = self._request(
                "GET",
                "/api/v1/dashboard/",
                params={"q": json.dumps({"page": page, "page_size": page_size})},
            )
            rows = payload.get("result") or []
            dashboards.extend(rows)
            total = int(payload.get("count") or len(dashboards))
            if not rows or (page + 1) * page_size >= total:
                break
            page += 1
        return dashboards

    def get_dashboard(self, dashboard_id: int) -> dict[str, Any]:
        payload = self._request("GET", f"/api/v1/dashboard/{dashboard_id}")
        return payload.get("result") or payload

    def get_dashboard_charts(self, dashboard_id: int) -> list[dict[str, Any]]:
        payload = self._request("GET", f"/api/v1/dashboard/{dashboard_id}/charts")
        return list(payload.get("result") or [])

    def update_dashboard(self, dashboard_id: int, body: dict[str, Any]) -> dict[str, Any]:
        return self._request("PUT", f"/api/v1/dashboard/{dashboard_id}", json_body=body)

    def get_chart(self, chart_id: int) -> dict[str, Any]:
        payload = self._request("GET", f"/api/v1/chart/{chart_id}")
        return payload.get("result") or payload

    def update_chart(self, chart_id: int, body: dict[str, Any]) -> dict[str, Any]:
        return self._request("PUT", f"/api/v1/chart/{chart_id}", json_body=body)

    def probe_dataset_query(
        self, dataset_id: int, columns: list[str] | None = None
    ) -> dict[str, Any]:
        """Execute a lightweight live 1-row query via Superset /api/v1/chart/data."""
        query_obj: dict[str, Any] = {"row_limit": 1}
        if columns:
            query_obj["columns"] = columns[:10]
        else:
            query_obj["metrics"] = [
                {
                    "expressionType": "SQL",
                    "sqlExpression": "COUNT(*)",
                    "label": "probe_count",
                }
            ]
        payload = self._request(
            "POST",
            "/api/v1/chart/data",
            json_body={
                "datasource": {"id": dataset_id, "type": "table"},
                "queries": [query_obj],
                "result_format": "json",
                "result_type": "full",
            },
        )
        results = payload.get("result") or []
        first = results[0] if results else {}
        return {
            "ok": True,
            "rowcount": int(first.get("rowcount") or 0),
            "status": first.get("status", "success"),
        }
