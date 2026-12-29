"""Verify the MCP server exposes the four expected tools and can call one."""
import asyncio
from fastmcp import Client
from mcp_server.server import mcp


async def main() -> None:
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

        # Prove an actual tool call goes through the MCP protocol
        r = await c.call_tool("get_disk_usage", {"path": "C:/"})
        data = getattr(r, "data", r)
        print("get_disk_usage ->", data)


if __name__ == "__main__":
    asyncio.run(main())