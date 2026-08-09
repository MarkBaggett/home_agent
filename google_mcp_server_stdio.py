"""Stdio transport entry point for the Google tools FastMCP server.

Spawns as a child process of the home agent (or any MCP client). Do not print
to stdout except via the MCP protocol — FastMCP owns stdin/stdout.

Usage (normally launched by MCPStdioConnection, not by hand)::

    .venv/bin/python google_mcp_server_stdio.py

For a long-running HTTP server instead, use ``google_mcp_server.py``.
"""

from __future__ import annotations

import logging
import os
import warnings

# Reduce noise when launched under the home agent.
warnings.filterwarnings("ignore", category=DeprecationWarning)
os.environ.setdefault("FASTMCP_QUIET", "1")
logging.getLogger("fastmcp").setLevel(logging.WARNING)
logging.getLogger("mcp").setLevel(logging.WARNING)

from google_mcp_server import mcp

if __name__ == "__main__":
    # show_banner=False: banner on stderr confuses operators and slows startup.
    mcp.run(transport="stdio", show_banner=False)
