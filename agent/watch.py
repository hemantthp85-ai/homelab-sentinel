"""Background anomaly watcher for HomeLab Sentinel v2."""
import argparse
import asyncio
import hashlib
import json
import sqlite3
import time
from pathlib import Path

from fastmcp import Client

from agent.client import diagnose
from mcp_servers.control.server import control_mcp
from mcp_servers.telemetry.server import telemetry_mcp

WATCH_DB = Path("index/watch.db")
COOLDOWN_SECONDS = 600  # 10 minutes


def init_watch_db() -> None:
    WATCH_DB.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(str(WATCH_DB))
    db.execute(
        """
        CREATE TABLE IF NOT EXISTS alert_cooldowns (
            incident_hash TEXT PRIMARY KEY,
            last_fired_at REAL
        )
        """
    )
    db.commit()
    db.close()


def _recently_fired(incident_hash: str) -> bool:
    init_watch_db()
    db = sqlite3.connect(str(WATCH_DB))
    row = db.execute(
        "SELECT last_fired_at FROM alert_cooldowns WHERE incident_hash = ?",
        (incident_hash,),
    ).fetchone()
    db.close()
    if not row:
        return False
    return (time.time() - float(row[0])) < COOLDOWN_SECONDS


def _record_fired(incident_hash: str) -> None:
    init_watch_db()
    db = sqlite3.connect(str(WATCH_DB))
    db.execute(
        "INSERT INTO alert_cooldowns (incident_hash, last_fired_at) VALUES (?, ?) "
        "ON CONFLICT(incident_hash) DO UPDATE SET last_fired_at = excluded.last_fired_at",
        (incident_hash, time.time()),
    )
    db.commit()
    db.close()


def _hash_rule(rule_name: str) -> str:
    """Hash only the rule name so small service list changes do not bypass cooldown."""
    return hashlib.sha256(rule_name.encode("utf-8")).hexdigest()[:16]


async def collect_snapshot() -> dict:
    async with Client(telemetry_mcp) as tel:
        overview_res = await tel.call_tool("get_system_overview", {})
        overview = getattr(overview_res, "data", None) or {}

        disk_res = await tel.call_tool("get_disk_usage", {"path": "C:/"})
        disk = getattr(disk_res, "data", None) or {}

        mem_res = await tel.call_tool("get_memory_pressure", {})
        mem = getattr(mem_res, "data", None) or {}

    async with Client(control_mcp) as ctrl:
        failed_res = await ctrl.call_tool("list_failed_services", {})
        failed = getattr(failed_res, "data", None) or []

    return {
        "cpu_percent": float((overview.get("cpu") or {}).get("percent", 0.0)),
        "memory_percent": float(mem.get("percent", (overview.get("memory") or {}).get("percent", 0.0))),
        "disk_percent": float(disk.get("percent", 0.0)),
        "failed_services": failed,
    }


async def check_once(cpu_streak: dict) -> list[dict]:
    snap = await collect_snapshot()
    alerts = []

    if snap["cpu_percent"] > 80.0:
        cpu_streak["count"] += 1
    else:
        cpu_streak["count"] = 0

    if cpu_streak["count"] >= 2:
        alerts.append({
            "rule": "high_cpu",
            "detail": "cpu>80",
            "question": "CPU usage has been above 80% for 2 checks. What is wrong and what should I do?",
        })

    if snap["disk_percent"] > 95.0:
        alerts.append({
            "rule": "disk_full",
            "detail": "disk>95",
            "question": "Disk usage is above 95%. What is wrong and what should I do?",
        })

    if snap["memory_percent"] > 90.0:
        alerts.append({
            "rule": "high_memory",
            "detail": "mem>90",
            "question": "Memory usage is above 90%. What is wrong and what should I do?",
        })

    if snap["failed_services"]:
        names = ",".join(sorted(str(x.get("name", "")) for x in snap["failed_services"]))
        alerts.append({
            "rule": "failed_services",
            "detail": names,
            "question": f"These services are stopped: {names}. Why and what should I do?",
        })

    return alerts


async def run_watch(interval: int = 15, once: bool = False) -> None:
    print(f"[watch] starting (interval={interval}s, once={once})")
    cpu_streak = {"count": 0}

    while True:
        try:
            alerts = await check_once(cpu_streak)
            for alert in alerts:
                h = _hash_rule(alert["rule"])
                if _recently_fired(h):
                    print(f"[watch] suppressed duplicate alert {alert['rule']} ({h})")
                    continue
                _record_fired(h)
                print(f"\n[watch] ALERT: {alert['rule']} ({h})")
                result = await diagnose(alert["question"])
                print(json.dumps(result["report"], indent=2))
        except Exception as e:
            print(f"[watch] error: {e}")

        if once:
            break
        await asyncio.sleep(interval)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--interval", type=int, default=15)
    parser.add_argument("--once", action="store_true")
    args = parser.parse_args()
    asyncio.run(run_watch(interval=args.interval, once=args.once))
