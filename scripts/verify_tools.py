"""Verify the MCP server exposes the four expected tools."""
import sys
from pathlib import Path

# Make the project root importable so `mcp_server` resolves from any CWD.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import asyncio
from fastmcp import Client
from mcp_server.server import mcp


async def main():
    async with Client(mcp) as c:
        tools = await c.list_tools()
        names = sorted(t.name for t in tools)
        print("Tools:", names)
        expected = [
            "get_disk_usage",
            "get_service_logs",
            "get_system_overview",
            "list_failed_services",
        ]
        assert names == expected, f"expected {expected}, got {names}"
        print("OK: all four tools registered")

        r = await c.call_tool("get_disk_usage", {"path": "C:/"})
        print("get_disk_usage ->", getattr(r, "data", r))


if __name__ == "__main__":
    asyncio.run(main())
