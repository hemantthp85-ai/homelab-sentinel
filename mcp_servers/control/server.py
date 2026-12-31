"""Control MCP server: services/logs + two-phase gated restart tools."""
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import yaml
from fastmcp import FastMCP

from mcp_server import collectors, safety

control_mcp = FastMCP("service-control-mcp")

TARGETS_PATH = Path("config/targets.yaml")
APPROVALS_DB = Path("index/approvals.db")


def _load_targets() -> dict:
    if not TARGETS_PATH.exists():
        return {}
    data = yaml.safe_load(TARGETS_PATH.read_text(encoding="utf-8")) or {}
    return data.get("targets", {})


def _ensure_approvals_db() -> None:
    import sqlite3
    APPROVALS_DB.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(str(APPROVALS_DB))
    db.execute(
        """
        CREATE TABLE IF NOT EXISTS approvals (
            action_id TEXT PRIMARY KEY,
            target_id TEXT,
            created_at REAL,
            expires_at REAL,
            used_at REAL
        )
        """
    )
    db.commit()
    db.close()


def _record_action(action_id: str, target_id: str, expires_at: float) -> None:
    import sqlite3
    _ensure_approvals_db()
    db = sqlite3.connect(str(APPROVALS_DB))
    db.execute(
        "INSERT INTO approvals (action_id, target_id, created_at, expires_at, used_at) "
        "VALUES (?, ?, ?, ?, NULL)",
        (action_id, target_id, time.time(), expires_at),
    )
    db.commit()
    db.close()


def _mark_used(action_id: str) -> bool:
    import sqlite3
    _ensure_approvals_db()
    db = sqlite3.connect(str(APPROVALS_DB))
    cur = db.execute(
        "UPDATE approvals SET used_at = ? WHERE action_id = ? AND used_at IS NULL",
        (time.time(), action_id),
    )
    db.commit()
    changed = cur.rowcount
    db.close()
    return changed == 1


def _is_pid_running(pid: int) -> bool:
    import psutil
    try:
        p = psutil.Process(pid)
        return p.is_running()
    except Exception:
        return False


def _read_pid(pid_file: Path) -> int | None:
    if not pid_file.exists():
        return None
    try:
        return int(pid_file.read_text(encoding="utf-8").strip())
    except Exception:
        return None


def _worker_healthy(target_id: str) -> dict:
    targets = _load_targets()
    cfg = targets.get(target_id)
    if not cfg:
        return {"healthy": False, "reason": "unknown target"}
    pid_file = Path(cfg["pid_file"])
    hb_file = Path(cfg["heartbeat_file"])
    pid = _read_pid(pid_file)
    pid_ok = pid is not None and _is_pid_running(pid)
    hb_ok = False
    hb_age = None
    if hb_file.exists():
        hb_age = time.time() - hb_file.stat().st_mtime
        hb_ok = hb_age < 15
    return {
        "target_id": target_id,
        "pid": pid,
        "pid_running": pid_ok,
        "heartbeat_fresh": hb_ok,
        "heartbeat_age_sec": round(hb_age, 1) if hb_age is not None else None,
        "healthy": pid_ok and hb_ok,
    }


def _start_demo_worker(target_id: str) -> int:
    targets = _load_targets()
    cfg = targets[target_id]
    script = cfg["script"]
    pid_file = Path(cfg["pid_file"])
    hb_file = Path(cfg["heartbeat_file"])
    hb_file.parent.mkdir(parents=True, exist_ok=True)

    creationflags = 0
    if os.name == "nt":
        creationflags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(
            subprocess, "CREATE_NEW_PROCESS_GROUP", 0
        )

    proc = subprocess.Popen(
        [sys.executable, script, "--target-id", target_id],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=creationflags,
    )
    pid_file.write_text(str(proc.pid), encoding="utf-8")
    return proc.pid


def _stop_pid(pid: int) -> None:
    import psutil
    try:
        p = psutil.Process(pid)
        p.terminate()
        try:
            p.wait(timeout=3)
        except psutil.TimeoutExpired:
            p.kill()
    except Exception:
        pass


@control_mcp.tool
def list_failed_services() -> list[dict]:
    """Return stopped automatic Windows services and unhealthy Docker containers (max 20)."""
    return collectors.failed_services()[:20]


@control_mcp.tool
def get_service_logs(name: str, lines: int = 30) -> dict:
    """Return recent logs for a Windows service or Docker container (max 200 lines)."""
    try:
        safety.validate_unit(name)
    except ValueError as e:
        return {"error": str(e)}
    lines = min(max(int(lines), 1), 200)
    return collectors.service_logs(name, lines)


@control_mcp.tool
def verify_target_health(target_id: str) -> dict:
    """Check if an allowlisted demo target process is alive and writing heartbeats."""
    targets = _load_targets()
    if target_id not in targets:
        return {"error": f"target not allowlisted: {target_id}"}
    return _worker_healthy(target_id)


@control_mcp.tool
def plan_restart(target_id: str) -> dict:
    """Create a dry-run restart plan and action_id. Does NOT restart anything."""
    import uuid
    targets = _load_targets()
    if target_id not in targets:
        return {"error": f"target not allowlisted: {target_id}"}

    action_id = f"act-{uuid.uuid4().hex[:8]}"
    ttl = 120
    _record_action(action_id, target_id, time.time() + ttl)
    health = _worker_healthy(target_id)

    return {
        "action_id": action_id,
        "target_id": target_id,
        "dry_run_preview": (
            f"Will stop current process (PID {health.get('pid')}) if running and "
            f"start a fresh {target_id} worker."
        ),
        "current_health": health,
        "requires_approval": True,
        "approval_hint": f'python -m agent.client --approve {action_id} --target {target_id}',
        "ttl_seconds": ttl,
    }


@control_mcp.tool
def execute_restart(target_id: str, action_id: str, approval_token: str) -> dict:
    """Execute restart ONLY with valid HMAC approval_token for this action_id."""
    targets = _load_targets()
    if target_id not in targets:
        return {"error": f"target not allowlisted: {target_id}"}

    ok, reason = safety.verify_approval_token(approval_token, action_id, target_id)
    if not ok:
        return {"error": f"approval rejected: {reason}"}

    if not _mark_used(action_id):
        return {"error": "approval already used or invalid"}

    before = _worker_healthy(target_id)
    old_pid = before.get("pid")
    if old_pid and _is_pid_running(old_pid):
        _stop_pid(old_pid)

    time.sleep(0.5)
    new_pid = _start_demo_worker(target_id)
    time.sleep(1.5)
    after = _worker_healthy(target_id)

    return {
        "status": "restarted" if after.get("healthy") else "restarted_not_healthy_yet",
        "target_id": target_id,
        "before": before,
        "after": after,
        "new_pid": new_pid,
    }


if __name__ == "__main__":
    control_mcp.run()
