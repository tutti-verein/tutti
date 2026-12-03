# SPDX-License-Identifier: AGPL-3.0-or-later
# Development tasks; see docs/entwicklung.md for the setup.

# The dev overlay adds Dex as local identity provider and publishes Postgres for the tests
COMPOSE = docker compose -f compose.yaml -f compose.dev.yaml

.PHONY: services icons screenshots api-schema dev migrate seed test lint format loadtest

# Bind mount targets must exist before Docker creates them as root; --wait blocks until
# the health checks pass, so the following migration finds a ready database
services:
	mkdir -p .data/pgdata .data/pdfs
	$(COMPOSE) up -d --wait db dex

# Icon layers, web mark and favicon are generated from one geometry, see assets/icon/README.md
icons:
	python3 scripts/build_icons.py

# Retakes docs/screenshots/ from the demo data (needs TEST_DATABASE_URL or ARGS="--database-url ..." (DATABASE_URL is not used) and a
# Chromium); options via ARGS="--only noten --only setlist"
screenshots:
	uv run --group screenshots python scripts/screenshots.py $(ARGS)

# Rewrites docs/api/openapi-v1.json after a change to the API; a test checks the file
api-schema:
	uv run python scripts/export_openapi.py

migrate:
	uv run alembic upgrade head

seed: services migrate
	uv run python -m tutti.seed

# Load test with its own throwaway stack, see loadtest/README.md; options via ARGS="--groups 10"
loadtest:
	sh loadtest/run.sh $(ARGS)

# --reload-dir keeps uploads and the database volume from triggering reloads
dev: services migrate
	uv run uvicorn tutti.main:create_app --factory --reload --reload-dir src --port 8000

# Most tests need the Postgres from the dev compose
test: services
	uv run pytest

lint:
	sh scripts/lint.sh

format:
	uv run ruff check --fix .
	uv run ruff format .
