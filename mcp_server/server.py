"""HomeLab Sentinel MCP server. Read-only tools for Windows diagnostics."""
from fastmcp import FastMCP

from . import collectors, safety

mcp = FastMCP("homelab-sentinel")


@mcp.tool
def get_system_overview() -> dict:
    """Return host OS, CPU usage, memory usage, and uptime."""
    return collectors.system_overview()


@mcp.tool
def list_failed_services() -> list[dict]:
    """
    Return Windows services that are set to start automatically but are
    currently stopped, plus any unhealthy Docker containers. Capped at 20.
    """
    return collectors.failed_services()[:20]


@mcp.tool
def get_service_logs(name: str, lines: int = 30) -> dict:
    """
    Return recent log lines for a Windows service or Docker container.
    `lines` is capped at 200. Name must be a simple identifier.
    """
    try:
        safety.validate_unit(name)
    except ValueError as e:
        return {"error": str(e)}
    lines = min(max(int(lines), 1), 200)
    return collectors.service_logs(name, lines)


@mcp.tool
def get_disk_usage(path: str = "C:/") -> dict:
    """
    Return disk usage for the Windows system drive 'C:/' or a path inside the
    user's home directory. Only call this once with 'C:/' unless the user asks
    about a different specific drive. Do not probe nonexistent drives.
    """
    try:
        clean_path = safety.validate_path(path)
    except ValueError as e:
        return {"error": str(e), "path": path}
    return collectors.disk_usage(clean_path)


@mcp.resource("system://overview")
def overview_resource() -> dict:
    return collectors.system_overview()


@mcp.resource("system://disk")
def disk_resource() -> dict:
    return collectors.disk_usage("C:/")


if __name__ == "__main__":
    mcp.run()
