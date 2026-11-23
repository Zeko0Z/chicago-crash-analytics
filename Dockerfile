# =============================================================================
# Chicago Traffic Crash Analytics - Phase 2 ingestion image
# Builds a small Python image that runs: python -m scripts.main <command>
# Used by the "ingestion" service in docker-compose.yml.
# =============================================================================
FROM python:3.12-slim

# Python: no .pyc files, unbuffered output (logs appear immediately in `docker compose`)
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

# 1. Dependencies first: this layer is cached until requirements.txt changes.
COPY scripts/requirements.txt /app/scripts/requirements.txt
RUN pip install -r /app/scripts/requirements.txt

# 2. Application code and SQL (the pipeline reads sql/ingestion_runs.sql).
COPY scripts/ /app/scripts/
COPY sql/ /app/sql/
COPY tests/ /app/tests/

# 3. Run as a normal user, not root. data/, logs/ and docs/ are bind-mounted by Compose.
RUN useradd --create-home --uid 1000 appuser \
    && mkdir -p /app/data/raw /app/logs /app/docs \
    && chown -R appuser:appuser /app
USER appuser

ENTRYPOINT ["python", "-m", "scripts.main"]
CMD ["run"]
