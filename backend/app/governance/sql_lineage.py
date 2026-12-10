import json
from typing import Any

import sqlglot
from sqlglot import exp


def extract_sql_table_refs(sql: str, *, dialect: str = "mysql") -> list[tuple[str, str]]:
    """Extract (schema_or_db, table_name) pairs referenced in an Ad-hoc Virtual Dataset SQL.

    CTE names defined inside WITH clauses are excluded so only real upstream
    relations are returned.
    """
    if not sql or not sql.strip():
        return []
    try:
        statements = sqlglot.parse(sql, read=dialect)
    except Exception:
        try:
            statements = sqlglot.parse(sql)
        except Exception:
            return []

    refs: list[tuple[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for stmt in statements:
        if stmt is None:
            continue
        cte_names = {
            cte.alias_or_name.strip().lower() for cte in stmt.find_all(exp.CTE) if cte.alias_or_name
        }
        for tbl in stmt.find_all(exp.Table):
            name = (tbl.name or "").strip().lower()
            if not name or name in cte_names:
                continue
            schema = (tbl.db or "").strip().lower()
            pair = (schema, name)
            if pair not in seen:
                seen.add(pair)
                refs.append(pair)
    return refs


def _add_col_ref(cols: set[str], value: Any) -> None:
    if isinstance(value, str) and value.strip():
        cols.add(value.strip())
    elif isinstance(value, dict):
        if isinstance(value.get("column_name"), str):
            cols.add(value["column_name"].strip())
        elif isinstance(value.get("column"), dict) and isinstance(
            value["column"].get("column_name"), str
        ):
            cols.add(value["column"]["column_name"].strip())
        elif isinstance(value.get("subject"), str):
            cols.add(value["subject"].strip())


def extract_chart_referenced_columns(params_or_form_data: dict[str, Any] | str | None) -> list[str]:
    """Extract physical column names referenced by a Superset chart's form_data / params."""
    if not params_or_form_data:
        return []
    if isinstance(params_or_form_data, str):
        try:
            data = json.loads(params_or_form_data)
        except Exception:
            return []
    elif isinstance(params_or_form_data, dict):
        data = params_or_form_data
    else:
        return []

    cols: set[str] = set()
    for single_key in ("x_axis", "granularity_sqla", "metric", "entity"):
        if single_key in data:
            _add_col_ref(cols, data[single_key])

    for list_key in ("groupby", "columns", "all_columns", "metrics", "adhoc_filters"):
        raw_list = data.get(list_key)
        if isinstance(raw_list, list):
            for item in raw_list:
                _add_col_ref(cols, item)

    return sorted(cols)
