# SPDX-License-Identifier: AGPL-3.0-or-later
"""MCP server of Tutti (#378): AI assistants work with Tutti through the Model Context Protocol.

The server runs as its own container from the Tutti image (``scripts/start.sh mcp``) and is off
unless an operator starts it. Since #457 it is an OAuth protected resource only: every member
signs in at the identity provider, the server checks the access token (``server.py``) and acts as
that member. The tools (``tools.py``) call the API ``/api/v1`` inside the process
(``gateway.py``) as the member, so the same checks of rights, tenants and read-only accounts apply
as for the app, the answers are those of the API and the history names the member.
"""
