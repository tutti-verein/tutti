#!/bin/sh
# SPDX-License-Identifier: AGPL-3.0-or-later
# Entrypoint of the container. One image, five roles:
#   start.sh [web]   brings the schema up to date (MIGRATE_ON_START), then serves the app
#   start.sh worker  processes the import queue (python -m tutti.worker), no web server
#   start.sh migrate runs the migrations once and exits, for setups with several instances
#   start.sh mcp     serves the MCP server for AI assistants (python -m tutti.mcp_server, #378)
#   start.sh check   checks a database restored from a backup and exits (python -m
#                    tutti.restore_check, #142); further arguments go to that module
set -eu

role="${1:-web}"

case "$role" in
  migrate)
    exec alembic upgrade head
    ;;
  worker)
    exec python -m tutti.worker
    ;;
  check)
    shift
    exec python -m tutti.restore_check "$@"
    ;;
  mcp)
    # MCP server for AI assistants (#378, #457) on port 8000, checks the members' access tokens
    # (MCP_OIDC_* variables); it neither migrates nor runs the import worker
    exec python -m tutti.mcp_server
    ;;
  web)
    # One instance migrates on start, so an image update needs no separate step. With several
    # instances set MIGRATE_ON_START=false and run "start.sh migrate" once before the rollout.
    if [ "${MIGRATE_ON_START:-true}" != "false" ]; then
      alembic upgrade head
    fi
    # exec hands PID 1 to uvicorn, so it receives the stop signal of the container.
    # The reverse proxy reports scheme and client address; rate limits per address rely on it.
    # FORWARDED_ALLOW_IPS names the proxies whose headers count (default: any, then reach the
    # port only through the proxy, and the proxy must replace X-Forwarded-For, not append).
    exec uvicorn tutti.main:create_app --factory --host 0.0.0.0 --port 8000 \
      --proxy-headers --forwarded-allow-ips "${FORWARDED_ALLOW_IPS:-*}"
    ;;
  *)
    echo "Unknown role '$role', expected web, worker, mcp, migrate or check" >&2
    exit 64
    ;;
esac
