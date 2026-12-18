"""Absolute-path entry point for MCP clients that do not set a working directory."""
from backend.mcp_server import mcp


if __name__ == "__main__":
    mcp.run(transport="stdio")
