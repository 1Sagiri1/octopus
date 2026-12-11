ARG SUPERSET_IMAGE=apache/superset:latest
FROM ${SUPERSET_IMAGE}

ARG PIP_INDEX_URL=https://pypi.org/simple

USER root

# Apache Superset 6.1+ uses /app/.venv managed by uv.
# Install PostgreSQL metadata driver, MySQL driver, Redis cache driver, and optional FastMCP extra into /app/.venv.
RUN uv pip install --python /app/.venv/bin/python --no-cache \
    --index-url "${PIP_INDEX_URL}" \
    "psycopg2-binary>=2.9.9,<3.0.0" \
    "pymysql>=1.1.1,<2.0.0" \
    "redis>=5.0.0,<6.0.0" \
    "cryptography>=43.0.0" \
    "fastmcp>=3.1.0,<4.0"

# Compile zh backend (.mo) and frontend Jed 1.x (.json) translations omitted by lean official image
RUN (/app/.venv/bin/pybabel compile -d /app/superset/translations -l zh || true) \
    && /app/.venv/bin/python -c 'import json; from pathlib import Path; from babel.messages.pofile import read_po; p = Path("/app/superset/translations/zh/LC_MESSAGES/messages.po"); cat = read_po(p.open(encoding="utf-8")); data = {"": {"domain": "superset", "plural_forms": "nplurals=1; plural=0;", "lang": "zh"}}; [data.__setitem__(m.id if isinstance(m.id, str) else m.id[0], [m.string] if isinstance(m.string, str) else list(m.string)) for m in cat if m.id and m.string]; p.with_suffix(".json").write_text(json.dumps({"domain": "superset", "locale_data": {"superset": data}}, ensure_ascii=False), encoding="utf-8")'

USER superset
