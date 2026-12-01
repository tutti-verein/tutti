# SPDX-License-Identifier: AGPL-3.0-or-later
"""MCP server of Tutti (#378): AI assistants work with Tutti through the Model Context Protocol.

The server runs as its own container from the Tutti image (``scripts/start.sh mcp``) and is off
unless an operator starts it. Clients log in with a Bearer token from the environment, not through
the identity provider; each client names the groups and rights it gets (``clients.py``). The tools
(``tools.py``) call the API ``/api/v1`` inside the process (``gateway.py``), so the same checks of
rights, tenants and read-only accounts apply as for the app, and the answers are those of the API.
"""
