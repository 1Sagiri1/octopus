from pathlib import Path

from app.dbt_connector.parsers import (
    parse_catalog,
    parse_dbt_project_yml,
    parse_manifest,
    parse_run_results,
    parse_sql_heuristic_lineage,
    parse_yaml_files,
)
from app.dbt_connector.schemas import (
    ParsedColumn,
    ParsedProjectBundle,
    ParseErrorItem,
)


def normalize_relation_fqn(
    adapter_type: str, database_name: str, schema_name: str, alias: str
) -> str:
    """Normalize physical relation key by warehouse dialect.

    ClickHouse and MySQL use a 2-level namespace (database.table) where dbt's
    `schema` maps directly to the warehouse database and Superset's `schema`.
    """
    alias_norm = (alias or "").strip().lower()
    schema_norm = (schema_name or "").strip().lower()
    if adapter_type in ("clickhouse", "mysql", "postgres", "postgresql"):
        if schema_norm and alias_norm:
            return f"{schema_norm}.{alias_norm}"
        return alias_norm
    db_norm = (database_name or "").strip().lower()
    parts = [p for p in (db_norm, schema_norm, alias_norm) if p]
    return ".".join(parts)


def _finalize_column_flags(col: ParsedColumn) -> None:
    lower_tests = {t.lower() for t in col.tests}
    col.is_nullable = "not_null" not in lower_tests
    col.is_pk_like = ("unique" in lower_tests) and ("not_null" in lower_tests)
    lower_tags = {t.lower() for t in col.tags}
    col.is_sensitive = bool(
        col.meta.get("sensitive")
        or col.meta.get("pii")
        or ("pii" in lower_tags)
        or ("sensitive" in lower_tags)
    )


def _append_origin(existing: str, added: str) -> str:
    parts = [p for p in existing.split("+") if p]
    if added not in parts:
        parts.append(added)
    return "+".join(parts)


def parse_and_merge_dbt_files(
    files: dict[str, bytes],
    *,
    adapter_type: str = "clickhouse",
    max_yaml_bytes: int = 5 * 1024 * 1024,
) -> ParsedProjectBundle:
    """Parse and merge dbt files using ADR-0005 precedence.

    Precedence rules:
    1. Physical existence & column data types: catalog.json > manifest.json > schema.yml
    2. Lineage DAG & compilation targets: manifest.json > schema.yml + SQL heuristic
    3. Business descriptions, tags, meta, tests: merge manifest.json & schema.yml
    """
    errors: list[ParseErrorItem] = []
    bundle = ParsedProjectBundle(errors=errors)

    manifest_entry: tuple[str, bytes] | None = None
    catalog_entry: tuple[str, bytes] | None = None
    run_results_entry: tuple[str, bytes] | None = None
    dbt_project_entry: tuple[str, bytes] | None = None
    yaml_files: dict[str, bytes] = {}
    sql_files: dict[str, bytes] = {}

    for rel_path, raw in files.items():
        fname = Path(rel_path).name.lower()
        ext = Path(rel_path).suffix.lower()
        if fname == "manifest.json":
            manifest_entry = (rel_path, raw)
        elif fname == "catalog.json":
            catalog_entry = (rel_path, raw)
        elif fname == "run_results.json":
            run_results_entry = (rel_path, raw)
        elif fname in ("dbt_project.yml", "dbt_project.yaml"):
            dbt_project_entry = (rel_path, raw)
        elif ext in (".yml", ".yaml"):
            yaml_files[rel_path] = raw
        elif ext == ".sql":
            sql_files[rel_path] = raw

    if dbt_project_entry:
        bundle.project_name = parse_dbt_project_yml(
            dbt_project_entry[1], dbt_project_entry[0], errors
        )

    # 1. Manifest (primary skeleton & exact DAG)
    manifest_data = {}
    if manifest_entry:
        manifest_data = parse_manifest(manifest_entry[1], manifest_entry[0], errors)
        if manifest_data:
            bundle.has_manifest = True
            bundle.dbt_version = manifest_data.get("dbt_version")
            bundle.manifest_schema_version = manifest_data.get("manifest_schema_version")
            if manifest_data.get("project_name"):
                bundle.project_name = str(manifest_data["project_name"])
            bundle.models.update(manifest_data.get("models") or {})
            bundle.sources.update(manifest_data.get("sources") or {})
            bundle.edges.extend(manifest_data.get("edges") or [])

    # 2. YAML (supplemental Chinese descriptions, tags, meta, tests, or fallback when no manifest)
    yaml_models, yaml_sources = parse_yaml_files(
        yaml_files, bundle.project_name, errors, max_yaml_bytes=max_yaml_bytes
    )

    # Map existing models by name so YAML matches manifest even if project_name differs slightly
    manifest_uid_by_name = {m.name: uid for uid, m in bundle.models.items()}
    for y_uid, y_model in yaml_models.items():
        target_uid = manifest_uid_by_name.get(y_model.name, y_uid)
        if target_uid not in bundle.models:
            bundle.models[target_uid] = y_model
            manifest_uid_by_name[y_model.name] = target_uid
            continue

        existing = bundle.models[target_uid]
        existing.source_origin = _append_origin(existing.source_origin, "yaml")
        # Prefer YAML description when provided (commonly updated directly before rebuild)
        if y_model.description:
            existing.description = y_model.description
        if not existing.original_file_path and y_model.original_file_path:
            existing.original_file_path = y_model.original_file_path
        if y_model.tags:
            for t in y_model.tags:
                if t not in existing.tags:
                    existing.tags.append(t)
        if y_model.meta:
            existing.meta = {**existing.meta, **y_model.meta}

        for cname, y_col in y_model.columns.items():
            if cname not in existing.columns:
                y_col.ordinal_position = len(existing.columns) + 1
                existing.columns[cname] = y_col
            else:
                ecol = existing.columns[cname]
                ecol.source_origin = _append_origin(ecol.source_origin, "yaml")
                if y_col.description:
                    ecol.description = y_col.description
                if not ecol.data_type and y_col.data_type:
                    ecol.data_type = y_col.data_type
                for t in y_col.tests:
                    if t not in ecol.tests:
                        ecol.tests.append(t)
                for tg in y_col.tags:
                    if tg not in ecol.tags:
                        ecol.tags.append(tg)
                if y_col.meta:
                    ecol.meta = {**ecol.meta, **y_col.meta}

    manifest_src_by_pair = {(s.source_name, s.table_name): uid for uid, s in bundle.sources.items()}
    for s_uid, y_src in yaml_sources.items():
        target_uid = manifest_src_by_pair.get((y_src.source_name, y_src.table_name), s_uid)
        if target_uid not in bundle.sources:
            bundle.sources[target_uid] = y_src
            manifest_src_by_pair[(y_src.source_name, y_src.table_name)] = target_uid
        else:
            esrc = bundle.sources[target_uid]
            esrc.source_origin = _append_origin(esrc.source_origin, "yaml")
            if y_src.description:
                esrc.description = y_src.description
            if y_src.freshness and not esrc.freshness:
                esrc.freshness = y_src.freshness

    # 3. SQL heuristic fallback (only when manifest.json was not supplied)
    if not bundle.has_manifest and sql_files:
        discovered_models, sql_edges = parse_sql_heuristic_lineage(
            sql_files, manifest_uid_by_name, manifest_src_by_pair, bundle.project_name
        )
        for uid, model in discovered_models.items():
            bundle.models.setdefault(uid, model)
        bundle.edges.extend(sql_edges)

    # 4. Catalog (authoritative physical columns, types, ordinal positions & warehouse stats)
    if catalog_entry:
        catalog_data = parse_catalog(catalog_entry[1], catalog_entry[0], errors)
        if catalog_data:
            bundle.has_catalog = True
            cat_nodes = catalog_data.get("nodes") or {}
            # Build lookup by model name as fallback if package names differ
            model_uid_by_name = {m.name: uid for uid, m in bundle.models.items()}
            for c_uid, c_info in cat_nodes.items():
                target_uid = c_uid
                if target_uid not in bundle.models:
                    short_name = c_uid.split(".")[-1]
                    if short_name in model_uid_by_name:
                        target_uid = model_uid_by_name[short_name]
                    else:
                        continue

                model = bundle.models[target_uid]
                model.source_origin = _append_origin(model.source_origin, "catalog")
                if c_info.get("database"):
                    model.database_name = c_info["database"]
                if c_info.get("schema"):
                    model.schema_name = c_info["schema"]
                if c_info.get("name"):
                    model.alias = c_info["name"]
                if c_info.get("stats"):
                    model.stats = c_info["stats"]
                if not model.description and c_info.get("comment"):
                    model.description = c_info["comment"]

                for c_col in c_info.get("columns") or []:
                    cname = c_col["name"]
                    if not cname:
                        continue
                    if cname not in model.columns:
                        model.columns[cname] = ParsedColumn(
                            name=cname,
                            ordinal_position=c_col["index"] or (len(model.columns) + 1),
                            data_type=c_col["type"],
                            description=c_col["comment"],
                            source_origin="catalog",
                        )
                    else:
                        ecol = model.columns[cname]
                        # Catalog wins on physical type & ordinal position
                        if c_col["type"]:
                            ecol.data_type = c_col["type"]
                        if c_col["index"]:
                            ecol.ordinal_position = c_col["index"]
                        if not ecol.description and c_col["comment"]:
                            ecol.description = c_col["comment"]
                        ecol.source_origin = _append_origin(ecol.source_origin, "catalog")

    # 5. Run results (optional last execution status)
    if run_results_entry:
        run_map = parse_run_results(run_results_entry[1], run_results_entry[0], errors)
        if run_map:
            bundle.has_run_results = True
            for uid, (status, elapsed) in run_map.items():
                if uid in bundle.models:
                    bundle.models[uid].last_run_status = status
                    bundle.models[uid].last_run_seconds = elapsed

    # 6. Finalize normalized relation_fqn & column flags
    for model in bundle.models.values():
        model.relation_fqn = normalize_relation_fqn(
            adapter_type, model.database_name, model.schema_name, model.alias or model.name
        )
        for col in model.columns.values():
            _finalize_column_flags(col)

    return bundle
