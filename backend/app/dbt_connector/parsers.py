import json
import re
from pathlib import Path
from typing import Any

import yaml

from app.core.security import SecurityValidationError, safe_load_yaml
from app.dbt_connector.schemas import (
    ParsedColumn,
    ParsedEdge,
    ParsedModel,
    ParsedSource,
    ParseErrorItem,
)

_REF_PATTERN = re.compile(
    r"\{\{\s*ref\(\s*(?:['\"]([^'\"]+)['\"]\s*,\s*)?['\"]([^'\"]+)['\"]\s*\)\s*\}\}"
)
_SOURCE_PATTERN = re.compile(
    r"\{\{\s*source\(\s*['\"]([^'\"]+)['\"]\s*,\s*['\"]([^'\"]+)['\"]\s*\)\s*\}\}"
)


def _normalize_test_names(raw_tests: Any) -> list[str]:
    if not isinstance(raw_tests, list):
        return []
    names: list[str] = []
    for item in raw_tests:
        if isinstance(item, str):
            names.append(item)
        elif isinstance(item, dict):
            names.extend(str(k) for k in item)
    return names


def _dedupe_preserve_order(items: list[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for item in items:
        if item and item not in seen:
            seen.add(item)
            result.append(item)
    return result


def parse_dbt_project_yml(raw_bytes: bytes, file_path: str, errors: list[ParseErrorItem]) -> str:
    try:
        doc = safe_load_yaml(raw_bytes)
        if isinstance(doc, dict) and doc.get("name"):
            return str(doc["name"])
    except (SecurityValidationError, yaml.YAMLError, ValueError, TypeError, OSError) as exc:
        errors.append(
            ParseErrorItem(file_path=file_path, message=f"Invalid dbt_project.yml: {exc}")
        )
    return "dbt_project"


def parse_manifest(
    raw_bytes: bytes, file_path: str, errors: list[ParseErrorItem]
) -> dict[str, Any]:
    """Parse dbt manifest.json (v10–v12)."""
    try:
        payload = json.loads(raw_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
        errors.append(
            ParseErrorItem(file_path=file_path, message=f"Failed to parse manifest.json: {exc}")
        )
        return {}

    if not isinstance(payload, dict) or "nodes" not in payload:
        errors.append(
            ParseErrorItem(
                file_path=file_path, message="manifest.json missing top-level 'nodes' object."
            )
        )
        return {}

    metadata = payload.get("metadata") or {}
    nodes = payload.get("nodes") or {}
    sources_raw = payload.get("sources") or {}

    models: dict[str, ParsedModel] = {}
    sources: dict[str, ParsedSource] = {}
    column_tests_by_model: dict[str, dict[str, list[str]]] = {}
    model_tests_by_model: dict[str, list[dict[str, Any]]] = {}

    # Pass 1: collect test nodes so we can attach column-level tests (unique, not_null, etc.)
    for uid, node in nodes.items():
        if not isinstance(node, dict) or node.get("resource_type") != "test":
            continue
        test_meta = node.get("test_metadata") or {}
        test_name = str(test_meta.get("name") or node.get("name") or "test")
        column_name = node.get("column_name")
        attached = node.get("attached_node")
        if not attached:
            dep_nodes = (node.get("depends_on") or {}).get("nodes") or []
            attached = next((d for d in dep_nodes if str(d).startswith("model.")), None)
        if not attached:
            continue

        if column_name:
            column_tests_by_model.setdefault(attached, {}).setdefault(str(column_name), []).append(
                test_name
            )
        else:
            model_tests_by_model.setdefault(attached, []).append(
                {"name": test_name, "unique_id": uid}
            )

    # Pass 2: collect models
    for uid, node in nodes.items():
        if not isinstance(node, dict) or node.get("resource_type") != "model":
            continue
        config = node.get("config") or {}
        meta = dict(node.get("meta") or {})
        if isinstance(config.get("meta"), dict):
            meta = {**config["meta"], **meta}
        tags = _dedupe_preserve_order(
            [str(t) for t in (node.get("tags") or [])]
            + [str(t) for t in (config.get("tags") or [])]
        )

        parsed_cols: dict[str, ParsedColumn] = {}
        raw_cols = node.get("columns") or {}
        col_tests_map = column_tests_by_model.get(uid, {})
        for idx, (col_key, col_val) in enumerate(raw_cols.items(), start=1):
            if not isinstance(col_val, dict):
                continue
            cname = str(col_val.get("name") or col_key)
            ctests = _dedupe_preserve_order(col_tests_map.get(cname, []))
            parsed_cols[cname] = ParsedColumn(
                name=cname,
                ordinal_position=idx,
                data_type=str(col_val.get("data_type") or ""),
                description=str(col_val.get("description") or "").strip(),
                tests=ctests,
                tags=[str(t) for t in (col_val.get("tags") or [])],
                meta=dict(col_val.get("meta") or {}),
                source_origin="manifest",
            )

        # Attach tests for columns that only appeared in test nodes
        for cname, ctests in col_tests_map.items():
            if cname not in parsed_cols:
                parsed_cols[cname] = ParsedColumn(
                    name=cname,
                    ordinal_position=len(parsed_cols) + 1,
                    tests=_dedupe_preserve_order(ctests),
                    source_origin="manifest",
                )

        name = str(node.get("name") or uid.split(".")[-1])
        alias = str(node.get("alias") or name)
        models[uid] = ParsedModel(
            unique_id=uid,
            name=name,
            database_name=str(node.get("database") or ""),
            schema_name=str(node.get("schema") or ""),
            alias=alias,
            materialized=str(config.get("materialized") or "unknown"),
            description=str(node.get("description") or "").strip(),
            original_file_path=str(node.get("original_file_path") or ""),
            tags=tags,
            meta=meta,
            tests=model_tests_by_model.get(uid, []),
            columns=parsed_cols,
            source_origin="manifest",
        )

    # Pass 3: collect sources
    for uid, src in sources_raw.items():
        if not isinstance(src, dict):
            continue
        raw_cols = src.get("columns") or {}
        col_list = [
            {
                "name": str(v.get("name") or k),
                "data_type": str(v.get("data_type") or ""),
                "description": str(v.get("description") or "").strip(),
            }
            for k, v in raw_cols.items()
            if isinstance(v, dict)
        ]
        sources[uid] = ParsedSource(
            unique_id=uid,
            source_name=str(src.get("source_name") or ""),
            table_name=str(src.get("identifier") or src.get("name") or ""),
            database_name=str(src.get("database") or ""),
            schema_name=str(src.get("schema") or ""),
            description=str(src.get("description") or "").strip(),
            freshness=dict(src.get("freshness") or {}),
            columns=col_list,
            source_origin="manifest",
        )

    # Pass 4: build exact lineage DAG edges from parent_map / depends_on
    edges: list[ParsedEdge] = []
    seen_edges: set[tuple[str, str]] = set()
    parent_map = payload.get("parent_map") or {}
    valid_targets = set(models.keys()) | set(sources.keys())

    if parent_map:
        for downstream_uid, parents in parent_map.items():
            if downstream_uid not in models or not isinstance(parents, list):
                continue
            for upstream_uid in parents:
                if upstream_uid not in valid_targets:
                    continue
                pair = (upstream_uid, downstream_uid)
                if pair in seen_edges:
                    continue
                seen_edges.add(pair)
                edge_type = "source" if upstream_uid.startswith("source.") else "ref"
                edges.append(
                    ParsedEdge(
                        upstream_unique_id=upstream_uid,
                        downstream_unique_id=downstream_uid,
                        edge_type=edge_type,
                        confidence="manifest_exact",
                    )
                )
    else:
        for uid, node in nodes.items():
            if uid not in models:
                continue
            for upstream_uid in (node.get("depends_on") or {}).get("nodes") or []:
                if upstream_uid not in valid_targets:
                    continue
                pair = (upstream_uid, uid)
                if pair in seen_edges:
                    continue
                seen_edges.add(pair)
                edge_type = "source" if upstream_uid.startswith("source.") else "ref"
                edges.append(
                    ParsedEdge(
                        upstream_unique_id=upstream_uid,
                        downstream_unique_id=uid,
                        edge_type=edge_type,
                        confidence="manifest_exact",
                    )
                )

    return {
        "dbt_version": metadata.get("dbt_version"),
        "manifest_schema_version": metadata.get("dbt_schema_version"),
        "project_name": metadata.get("project_name"),
        "models": models,
        "sources": sources,
        "edges": edges,
    }


def _extract_catalog_columns(raw_columns: Any) -> list[dict[str, Any]]:
    if isinstance(raw_columns, dict):
        items = []
        for col_key, col_val in raw_columns.items():
            if isinstance(col_val, dict):
                items.append(
                    {
                        "name": str(col_val.get("name") or col_key),
                        "type": str(col_val.get("type") or ""),
                        "index": int(col_val.get("index") or 0),
                        "comment": str(col_val.get("comment") or "").strip(),
                    }
                )
        items.sort(key=lambda x: x["index"])
        return items
    if isinstance(raw_columns, list):
        items = []
        for idx, col_val in enumerate(raw_columns, start=1):
            if isinstance(col_val, dict):
                items.append(
                    {
                        "name": str(col_val.get("name") or ""),
                        "type": str(col_val.get("type") or ""),
                        "index": int(col_val.get("index") or idx),
                        "comment": str(col_val.get("comment") or "").strip(),
                    }
                )
        items.sort(key=lambda x: x["index"])
        return items
    return []


def parse_catalog(raw_bytes: bytes, file_path: str, errors: list[ParseErrorItem]) -> dict[str, Any]:
    """Parse dbt catalog.json (v1)."""
    try:
        payload = json.loads(raw_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
        errors.append(
            ParseErrorItem(file_path=file_path, message=f"Failed to parse catalog.json: {exc}")
        )
        return {}

    if not isinstance(payload, dict):
        errors.append(
            ParseErrorItem(file_path=file_path, message="catalog.json root must be a JSON object.")
        )
        return {}

    nodes_out: dict[str, dict[str, Any]] = {}
    for section in ("nodes", "sources"):
        raw_section = payload.get(section) or {}
        if not isinstance(raw_section, dict):
            continue
        for uid, entry in raw_section.items():
            if not isinstance(entry, dict):
                continue
            meta = entry.get("metadata") or {}
            nodes_out[uid] = {
                "database": str(meta.get("database") or ""),
                "schema": str(meta.get("schema") or ""),
                "name": str(meta.get("name") or ""),
                "type": str(meta.get("type") or ""),
                "comment": str(meta.get("comment") or "").strip(),
                "columns": _extract_catalog_columns(entry.get("columns")),
                "stats": dict(entry.get("stats") or {}),
            }

    return {"nodes": nodes_out}


def parse_run_results(
    raw_bytes: bytes, file_path: str, errors: list[ParseErrorItem]
) -> dict[str, tuple[str, float | None]]:
    """Parse dbt run_results.json (v6)."""
    try:
        payload = json.loads(raw_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
        errors.append(
            ParseErrorItem(file_path=file_path, message=f"Failed to parse run_results.json: {exc}")
        )
        return {}

    results: dict[str, tuple[str, float | None]] = {}
    for item in payload.get("results") or []:
        if not isinstance(item, dict) or not item.get("unique_id"):
            continue
        uid = str(item["unique_id"])
        status = str(item.get("status") or "unknown")
        exec_time = item.get("execution_time")
        results[uid] = (status, float(exec_time) if exec_time is not None else None)
    return results


def parse_yaml_files(
    yaml_files: dict[str, bytes],
    project_name: str,
    errors: list[ParseErrorItem],
    *,
    max_yaml_bytes: int = 5 * 1024 * 1024,
) -> tuple[dict[str, ParsedModel], dict[str, ParsedSource]]:
    """Parse dbt schema.yml / *.yml files safely."""
    models: dict[str, ParsedModel] = {}
    sources: dict[str, ParsedSource] = {}

    for rel_path, raw in yaml_files.items():
        if Path(rel_path).name in (
            "dbt_project.yml",
            "dbt_project.yaml",
            "packages.yml",
            "profiles.yml",
        ):
            continue
        try:
            doc = safe_load_yaml(raw, max_bytes=max_yaml_bytes)
        except (SecurityValidationError, yaml.YAMLError, ValueError, TypeError, OSError) as exc:
            errors.append(ParseErrorItem(file_path=rel_path, message=f"YAML parse error: {exc}"))
            continue

        if not isinstance(doc, dict):
            continue

        # Parse models
        for item in doc.get("models") or []:
            if not isinstance(item, dict) or not item.get("name"):
                continue
            mname = str(item["name"])
            uid = f"model.{project_name}.{mname}"
            config = item.get("config") or {}
            meta = dict(item.get("meta") or {})
            if isinstance(config.get("meta"), dict):
                meta = {**config["meta"], **meta}
            tags = _dedupe_preserve_order(
                [str(t) for t in (item.get("tags") or [])]
                + [str(t) for t in (config.get("tags") or [])]
            )
            parsed_cols: dict[str, ParsedColumn] = {}
            for idx, col in enumerate(item.get("columns") or [], start=1):
                if not isinstance(col, dict) or not col.get("name"):
                    continue
                cname = str(col["name"])
                ctests = _dedupe_preserve_order(
                    _normalize_test_names(col.get("tests"))
                    + _normalize_test_names(col.get("data_tests"))
                )
                parsed_cols[cname] = ParsedColumn(
                    name=cname,
                    ordinal_position=idx,
                    data_type=str(col.get("data_type") or ""),
                    description=str(col.get("description") or "").strip(),
                    tests=ctests,
                    tags=[str(t) for t in (col.get("tags") or [])],
                    meta=dict(col.get("meta") or {}),
                    source_origin="yaml",
                )

            models[uid] = ParsedModel(
                unique_id=uid,
                name=mname,
                database_name=str(config.get("database") or ""),
                schema_name=str(config.get("schema") or ""),
                alias=str(config.get("alias") or mname),
                materialized=str(config.get("materialized") or "unknown"),
                description=str(item.get("description") or "").strip(),
                original_file_path=rel_path,
                tags=tags,
                meta=meta,
                columns=parsed_cols,
                source_origin="yaml",
            )

        # Parse sources
        for src in doc.get("sources") or []:
            if not isinstance(src, dict) or not src.get("name"):
                continue
            sname = str(src["name"])
            for tbl in src.get("tables") or []:
                if not isinstance(tbl, dict) or not tbl.get("name"):
                    continue
                tname = str(tbl["name"])
                uid = f"source.{project_name}.{sname}.{tname}"
                col_list = [
                    {
                        "name": str(c.get("name") or ""),
                        "data_type": str(c.get("data_type") or ""),
                        "description": str(c.get("description") or "").strip(),
                    }
                    for c in (tbl.get("columns") or [])
                    if isinstance(c, dict) and c.get("name")
                ]
                sources[uid] = ParsedSource(
                    unique_id=uid,
                    source_name=sname,
                    table_name=str(tbl.get("identifier") or tname),
                    database_name=str(src.get("database") or ""),
                    schema_name=str(src.get("schema") or sname),
                    description=str(tbl.get("description") or src.get("description") or "").strip(),
                    freshness=dict(tbl.get("freshness") or src.get("freshness") or {}),
                    columns=col_list,
                    source_origin="yaml",
                )

    return models, sources


def parse_sql_heuristic_lineage(
    sql_files: dict[str, bytes],
    models_by_name: dict[str, str],
    sources_by_pair: dict[tuple[str, str], str],
    project_name: str,
) -> tuple[dict[str, ParsedModel], list[ParsedEdge]]:
    """Fallback SQL ref()/source() parser used only when manifest.json is absent."""
    discovered_models: dict[str, ParsedModel] = {}
    edges: list[ParsedEdge] = []
    seen_edges: set[tuple[str, str]] = set()

    for rel_path, raw in sql_files.items():
        stem = Path(rel_path).stem
        downstream_uid = models_by_name.get(stem) or f"model.{project_name}.{stem}"
        if stem not in models_by_name:
            models_by_name[stem] = downstream_uid
            discovered_models[downstream_uid] = ParsedModel(
                unique_id=downstream_uid,
                name=stem,
                alias=stem,
                original_file_path=rel_path,
                source_origin="sql_heuristic",
            )

        sql_text = raw.decode("utf-8", errors="replace")
        for _pkg, ref_name in _REF_PATTERN.findall(sql_text):
            upstream_uid = models_by_name.get(ref_name) or f"model.{project_name}.{ref_name}"
            pair = (upstream_uid, downstream_uid)
            if upstream_uid != downstream_uid and pair not in seen_edges:
                seen_edges.add(pair)
                edges.append(
                    ParsedEdge(
                        upstream_unique_id=upstream_uid,
                        downstream_unique_id=downstream_uid,
                        edge_type="ref",
                        confidence="sql_heuristic",
                    )
                )

        for src_name, tbl_name in _SOURCE_PATTERN.findall(sql_text):
            upstream_uid = sources_by_pair.get((src_name, tbl_name)) or (
                f"source.{project_name}.{src_name}.{tbl_name}"
            )
            pair = (upstream_uid, downstream_uid)
            if pair not in seen_edges:
                seen_edges.add(pair)
                edges.append(
                    ParsedEdge(
                        upstream_unique_id=upstream_uid,
                        downstream_unique_id=downstream_uid,
                        edge_type="source",
                        confidence="sql_heuristic",
                    )
                )

    return discovered_models, edges
