"""Telemetry MCP server: strictly read-only system monitoring tools."""
from fastmcp import FastMCP

from mcp_server import collectors, safety

telemetry_mcp = FastMCP("system-telemetry-mcp")


@telemetry_mcp.tool
def get_system_overview() -> dict:
    """Return host OS, CPU usage, memory usage, and uptime."""
    return collectors.system_overview()


@telemetry_mcp.tool
def get_top_processes(limit: int = 10) -> list[dict]:
    """Return top processes by CPU and memory usage (max 20)."""
    limit = min(max(int(limit), 1), 20)
    return collectors.get_top_processes(limit)


@telemetry_mcp.tool
def get_disk_usage(path: str = "C:/") -> dict:
    """Return disk usage for the Windows system drive 'C:/' or allowlisted path."""
    try:
        clean_path = safety.validate_path(path)
    except ValueError as e:
        return {"error": str(e), "path": path}
    return collectors.disk_usage(clean_path)


@telemetry_mcp.tool
def get_memory_pressure() -> dict:
    """Return memory and swap usage statistics."""
    return collectors.get_memory_pressure()


@telemetry_mcp.resource("system://overview")
def overview_resource() -> dict:
    return collectors.system_overview()


@telemetry_mcp.resource("system://disk")
def disk_resource() -> dict:
    return collectors.disk_usage("C:/")


if __name__ == "__main__":
    telemetry_mcp.run()
