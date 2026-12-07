"""`python -m tripmate.mcp_server`: TripMate over stdio for the owner's MCP client (Claude Desktop / Claude Code).

stdout carries the MCP protocol, so logging goes to stderr (setup_logging's default stream). Never print here.
"""

from tripmate.mcp_server.server import build_server
from tripmate.shared.logs import setup_logging

if __name__ == "__main__":
    setup_logging()
    build_server().run("stdio")
