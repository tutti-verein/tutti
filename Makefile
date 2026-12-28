# SPDX-License-Identifier: AGPL-3.0-or-later
# Development tasks; see docs/entwicklung.md for the setup.

# Every worktree is its own environment (#768): own Postgres with a free port, own data under
# .data/<environment>/, own app port, own test database name. Only Dex is shared. The script
# starts what is missing and runs the command with DATABASE_URL, TEST_DATABASE_URL, BASE_URL,
# APP_PORT and DATA_DIR of the environment set (they win over .env).
ENV_RUN = sh scripts/dev-env.sh run --

.PHONY: services dex down clean icons screenshots api-schema api-freeze dev migrate seed test lint format loadtest

# Starts the Postgres of this environment (and the shared Dex if it is not running); --wait blocks
# until the health check passes, so the following migration finds a ready database
services:
	sh scripts/dev-env.sh up

# Starts only the shared Dex; every environment does this itself, so this is rarely needed
dex:
	sh scripts/dev-env.sh dex

# Stops this environment's Postgres, its data stays; the shared Dex keeps running
down:
	sh scripts/dev-env.sh down

# Stops this environment's Postgres and deletes its data under .data/<environment>/
clean:
	sh scripts/dev-env.sh clean

# Logo variants, web mark, favicon and web icons are generated from one geometry, see assets/icon/README.md
icons:
	python3 scripts/build_icons.py

# Retakes docs/screenshots/ from the demo data (needs TEST_DATABASE_URL or ARGS="--database-url ..." (DATABASE_URL is not used) and a
# Chromium); options via ARGS="--only noten --only setlist"
screenshots:
	$(ENV_RUN) uv run --group screenshots python scripts/screenshots.py $(ARGS)

# Rewrites docs/api/openapi-v1.json after a change to the API; a test checks the file
api-schema:
	uv run python scripts/export_openapi.py

# Before a release: takes the schema over as the released one (docs/api/openapi-v1-released.json),
# refuses while a change breaks installed apps
api-freeze:
	uv run python scripts/freeze_api.py

migrate:
	$(ENV_RUN) uv run alembic upgrade head

seed:
	$(ENV_RUN) sh -c 'uv run alembic upgrade head && uv run python -m tutti.seed'

# Load test with its own throwaway stack, see loadtest/README.md; options via ARGS="--groups 10"
loadtest:
	sh loadtest/run.sh $(ARGS)

# --reload-dir keeps uploads and the database volume from triggering reloads; the port is the
# one of the environment (8000 if free, else the next one, see scripts/dev-env.sh)
dev:
	$(ENV_RUN) sh -c 'uv run alembic upgrade head && exec uv run uvicorn tutti.main:create_app --factory --reload --reload-dir src --port "$$APP_PORT"'

# Most tests need Postgres: the one of this environment, with a test database named after it
test:
	$(ENV_RUN) uv run pytest

lint:
	sh scripts/lint.sh

format:
	uv run ruff check --fix .
	uv run ruff format .
