"""
Windows-native collectors for HomeLab Sentinel.

Design rules:
  * NEVER pass user input to a shell string. Commands are always lists.
  * All subprocess calls have timeouts.
  * PowerShell scripts run via a temp .ps1 file (no -Command quoting issues).
  * Output is capped in the tool layer (server.py), not here.
"""
import json
import os
import shutil
import socket
import subprocess
import tempfile
import time
from pathlib import Path

import psutil


# ---------------------------------------------------------------------------
# Low-level command runners
# ---------------------------------------------------------------------------

def _run(cmd: list[str], timeout: int = 10) -> str:
    """Run a command as an argument list (no shell). Return stdout or ''."""
    try:
        r = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
            encoding="utf-8",
            errors="replace",
        )
        return (r.stdout or "").strip()
    except (subprocess.TimeoutExpired, FileNotFoundError, OSError):
        return ""


def _run_ps(script: str, timeout: int = 15) -> str:
    """
    Run a PowerShell script via a temporary .ps1 file.
    Avoids all -Command quoting/escaping issues that happen when a script
    contains quotes, $_, or braces.
    """
    tmp_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", suffix=".ps1", delete=False, encoding="utf-8"
        ) as f:
            f.write(script)
            tmp_path = f.name
        return _run(
            [
                "powershell",
                "-NoProfile",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
                tmp_path,
            ],
            timeout=timeout,
        )
    finally:
        if tmp_path:
            try:
                Path(tmp_path).unlink()
            except OSError:
                pass


def _parse_events_json(out: str) -> list[dict]:
    """Parse ConvertTo-Json output from Get-WinEvent into a normalized list."""
    if not out or out.strip() in ("", "[]"):
        return []
    try:
        data = json.loads(out)
    except json.JSONDecodeError:
        return []
    if data in (None, []):
        return []
    if isinstance(data, dict):
        data = [data]
    entries: list[dict] = []
    for d in data:
        entries.append(
            {
                "time": str(d.get("TimeCreated", "")),
                "level": d.get("LevelDisplayName", ""),
                "provider": d.get("ProviderName", ""),
                "message": (d.get("Message", "") or "")[:500],
            }
        )
    return entries


# ---------------------------------------------------------------------------
# Public collectors (called by server.py)
# ---------------------------------------------------------------------------

def system_overview() -> dict:
    """Fast (psutil-only) snapshot. No PowerShell calls."""
    vm = psutil.virtual_memory()
    try:
        load = list(os.getloadavg())
    except (OSError, AttributeError):
        load = [0.0, 0.0, 0.0]

    return {
        "hostname": socket.gethostname(),
        "os": _run(["cmd", "/c", "ver"]) or "Windows",
        "uptime_seconds": int(time.time() - psutil.boot_time()),
        "cpu": {
            "percent": psutil.cpu_percent(interval=0.3),
            "cores": psutil.cpu_count(logical=True),
            "load_avg": load,
        },
        "memory": {
            "total_mb": vm.total // (1024 * 1024),
            "used_mb": (vm.total - vm.available) // (1024 * 1024),
            "percent": vm.percent,
        },
    }


def _automatic_stopped_services() -> list[dict]:
    """
    Windows equivalent of 'failed services':
    services with StartType=Automatic but Status=Stopped.
    """
    script = """
$ErrorActionPreference = 'SilentlyContinue'
$svc = Get-Service | Where-Object { $_.StartType -eq 'Automatic' -and $_.Status -eq 'Stopped' }
if ($svc) {
    $svc | Select-Object Name, DisplayName, Status | ConvertTo-Json -Compress
} else {
    Write-Output '[]'
}
"""
    out = _run_ps(script, timeout=15)
    if not out or out.strip() in ("[]", ""):
        return []
    try:
        data = json.loads(out)
    except json.JSONDecodeError:
        return []
    if isinstance(data, dict):
        data = [data]
    return [
        {
            "kind": "windows-service",
            "name": d.get("Name"),
            "display": d.get("DisplayName"),
            "state": "stopped",
        }
        for d in data
        if d.get("Name")
    ]


def _unhealthy_containers() -> list[dict]:
    """Unhealthy Docker containers, if Docker is installed."""
    if not shutil.which("docker"):
        return []
    out = _run(
        [
            "docker",
            "ps",
            "--filter",
            "health=unhealthy",
            "--format",
            "{{.Names}}|{{.Status}}",
        ]
    )
    items: list[dict] = []
    for line in out.splitlines():
        if "|" in line:
            name, status = line.split("|", 1)
            items.append(
                {
                    "kind": "docker",
                    "name": name.strip(),
                    "state": "unhealthy",
                    "status": status.strip(),
                }
            )
    return items


def failed_services() -> list[dict]:
    """Union of stopped automatic Windows services and unhealthy containers."""
    return _automatic_stopped_services() + _unhealthy_containers()


def service_logs(name: str, lines: int) -> dict:
    """
    Recent logs for a service. Strategy:
      1. Docker container with that name -> docker logs.
      2. Otherwise search System + Application logs (last 7 days),
         filter by ProviderName/Message, return the most recent `lines`.
      3. Fallback: Microsoft-Windows-<name>/Operational log.
    """
    # 1. Docker first
    if shutil.which("docker"):
        out = _run(["docker", "logs", "--tail", str(lines), name])
        if out and "No such container" not in out:
            return {
                "name": name,
                "source": "docker",
                "lines": out.splitlines()[-lines:],
                "truncated": False,
            }

    safe_name = name.replace("'", "''")

    # 2. System + Application, last 7 days
    script = f"""
$ErrorActionPreference = 'SilentlyContinue'
$since = (Get-Date).AddDays(-7)
$events = Get-WinEvent -FilterHashtable @{{LogName='System','Application'; StartTime=$since}} -MaxEvents 500
$matched = $events | Where-Object {{ $_.ProviderName -like '*{safe_name}*' -or $_.Message -like '*{safe_name}*' }} | Select-Object -First {lines}
if ($matched) {{
    $matched | Select-Object TimeCreated, LevelDisplayName, ProviderName, Message | ConvertTo-Json -Compress
}} else {{
    Write-Output '[]'
}}
"""
    entries = _parse_events_json(_run_ps(script, timeout=25))

    # 3. Operational log fallback (e.g. Microsoft-Windows-WinDefend/Operational)
    if not entries:
        script2 = f"""
$ErrorActionPreference = 'SilentlyContinue'
$since = (Get-Date).AddDays(-7)
$events = Get-WinEvent -FilterHashtable @{{LogName='Microsoft-Windows-{safe_name}/Operational'; StartTime=$since}} -MaxEvents 500
$matched = $events | Select-Object -First {lines}
if ($matched) {{
    $matched | Select-Object TimeCreated, LevelDisplayName, ProviderName, Message | ConvertTo-Json -Compress
}} else {{
    Write-Output '[]'
}}
"""
        entries = _parse_events_json(_run_ps(script2, timeout=20))

    return {
        "name": name,
        "source": "windows-event-log",
        "lines": entries[-lines:] if entries else [],
        "truncated": False,
        "note": "" if entries else "no matching events in last 7 days",
    }


def disk_usage(path: str) -> dict:
    """Disk usage for a given path. Works for any drive root like C:/ or D:/."""
    du = shutil.disk_usage(path)
    return {
        "path": path,
        "total_gb": du.total // (1024 ** 3),
        "used_gb": du.used // (1024 ** 3),
        "free_gb": du.free // (1024 ** 3),
        "percent": round(du.used / du.total * 100, 1),
    }
def get_top_processes(limit: int = 10) -> list[dict]:
    """Return top processes by CPU/memory."""
    procs = []
    for p in psutil.process_iter(["pid", "name", "cpu_percent", "memory_percent"]):
        try:
            info = p.info
            procs.append({
                "pid": info.get("pid"),
                "name": info.get("name") or "unknown",
                "cpu_percent": round(float(info.get("cpu_percent") or 0.0), 1),
                "memory_percent": round(float(info.get("memory_percent") or 0.0), 1),
            })
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    procs.sort(key=lambda x: (x["cpu_percent"], x["memory_percent"]), reverse=True)
    return procs[:limit]


def get_memory_pressure() -> dict:
    """Return memory and swap pressure."""
    vm = psutil.virtual_memory()
    sw = psutil.swap_memory()
    return {
        "total_mb": vm.total // (1024 * 1024),
        "available_mb": vm.available // (1024 * 1024),
        "used_mb": (vm.total - vm.available) // (1024 * 1024),
        "percent": vm.percent,
        "swap_used_mb": sw.used // (1024 * 1024),
        "swap_percent": sw.percent,
    }
