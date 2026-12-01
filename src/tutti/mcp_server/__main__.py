# SPDX-License-Identifier: AGPL-3.0-or-later
"""Entry point of the MCP container: ``python -m tutti.mcp_server`` (``scripts/start.sh mcp``)."""

import sys

from tutti.mcp_server.server import main

if __name__ == "__main__":
    sys.exit(main())
