ARG SUPERSET_IMAGE=apache/superset:latest
FROM ${SUPERSET_IMAGE}

USER root

# Pure-Python MySQL driver (works cleanly on both Linux amd64 and Apple Silicon arm64)
RUN pip install --no-cache-dir "pymysql>=1.1.1,<2.0.0" "cryptography>=43.0.0"

USER superset
