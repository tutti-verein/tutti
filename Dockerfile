# SPDX-License-Identifier: AGPL-3.0-or-later
#
# Tutti: club management with score archive, setlists and inventory (FastAPI, PostgreSQL).
# Two stages: the Python dependencies (uv) and the runtime image, which runs as an
# unprivileged user and migrates the database on start (scripts/start.sh). The
# stylesheets are static files in the source tree, nothing is built for them.
# Configuration comes from the environment, see docs/konfiguration.md.

FROM python:3.13-slim AS dependencies
COPY --from=ghcr.io/astral-sh/uv:0.13.6 /uv /usr/local/bin/uv
WORKDIR /app
COPY pyproject.toml uv.lock README.md LICENSE ./
# Copy instead of hard links (the venv moves to the next stage), use the Python of the image
ENV UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
RUN uv sync --frozen --no-dev --no-install-project

FROM python:3.13-slim
# Tesseract with German data for the text recognition of uploaded PDFs; tzdata so TZ sets the
# local day and time (tutti.clock). The user only
# provides a default UID; Compose usually sets its own with "user:".
RUN apt-get update \
 && apt-get install -y --no-install-recommends tesseract-ocr tesseract-ocr-deu tzdata \
 && rm -rf /var/lib/apt/lists/* \
 && useradd --uid 1000 --no-create-home tutti \
 && mkdir /data \
 && chown tutti /data
WORKDIR /app
COPY --from=dependencies /app/.venv .venv
COPY alembic.ini LICENSE ./
COPY alembic alembic
COPY scripts/start.sh scripts/start.sh
COPY src src

# DATA_DIR holds the PDFs and logos, mount a volume there
ENV PATH=/app/.venv/bin:$PATH \
    PYTHONPATH=/app/src \
    PYTHONUNBUFFERED=1 \
    DATA_DIR=/data

USER 1000:1000
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=3)" || exit 1

CMD ["sh", "scripts/start.sh"]

# Build metadata, filled in by the CI workflow (empty for local builds). Declared last:
# CREATED changes on every build and would otherwise invalidate the cache of the layers above.
ARG VERSION=""
ARG REVISION=""
ARG CREATED=""
ARG SOURCE=""

LABEL org.opencontainers.image.title="tutti" \
      org.opencontainers.image.description="Tutti: Vereinsverwaltung, club management with score archive, setlists and inventory" \
      org.opencontainers.image.version="${VERSION}" \
      org.opencontainers.image.revision="${REVISION}" \
      org.opencontainers.image.created="${CREATED}" \
      org.opencontainers.image.source="${SOURCE}" \
      org.opencontainers.image.licenses="AGPL-3.0-or-later"

# The app links to the source code (AGPL) and the changelog, the image knows where it was built from
ENV SOURCE_URL=${SOURCE}
