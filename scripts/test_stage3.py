"""Stage 3 test helper: checks both MCP servers, plans a restart, optionally approves."""
import asyncio
import json
import sys
from pathlib import Path

# Make project root importable when run from scripts\
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastmcp import Client

from mcp_server import safety
from mcp_servers.control.server import control_mcp
from mcp_servers.telemetry.server import telemetry_mcp


async def check_servers() -> None:
    print("--- Telemetry server tools ---")
    async with Client(telemetry_mcp) as c:
        tools = await c.list_tools()
        print(sorted(t.name for t in tools))

    print("\n--- Control server tools ---")
    async with Client(control_mcp) as c:
        tools = await c.list_tools()
        print(sorted(t.name for t in tools))


async def plan_restart(target_id: str) -> dict:
    async with Client(control_mcp) as c:
        r = await c.call_tool("plan_restart", {"target_id": target_id})
        data = getattr(r, "data", None)
        if data is None:
            data = {"raw": str(r)}
        return data


async def approve_restart(action_id: str, target_id: str) -> dict:
    token = safety.sign_approval_token(action_id, target_id, ttl_seconds=120)
    async with Client(control_mcp) as c:
        r = await c.call_tool(
            "execute_restart",
            {
                "target_id": target_id,
                "action_id": action_id,
                "approval_token": token,
            },
        )
        data = getattr(r, "data", None)
        if data is None:
            data = {"raw": str(r)}
        return data


async def check_health(target_id: str) -> dict:
    async with Client(control_mcp) as c:
        r = await c.call_tool("verify_target_health", {"target_id": target_id})
        return getattr(r, "data", None) or {"raw": str(r)}


async def main() -> None:
    args = sys.argv[1:]
    if not args or args[0] == "servers":
        await check_servers()
        return
    if args[0] == "plan":
        target_id = args[1] if len(args) > 1 else "demo-worker"
        out = await plan_restart(target_id)
        print(json.dumps(out, indent=2))
        return
    if args[0] == "approve":
        action_id = args[1]
        target_id = args[3] if len(args) > 3 and args[2] == "--target" else "demo-worker"
        out = await approve_restart(action_id, target_id)
        print(json.dumps(out, indent=2))
        return
    if args[0] == "health":
        target_id = args[1] if len(args) > 1 else "demo-worker"
        out = await check_health(target_id)
        print(json.dumps(out, indent=2))
        return
    print("Usage: python scripts\\test_stage3.py [servers|plan|approve|health] [args]")


if __name__ == "__main__":
    asyncio.run(main())
