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

USER superset
