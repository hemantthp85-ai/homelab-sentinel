"""Validation and redaction helpers for the HomeLab Sentinel MCP server."""
import os
import re

UNIT_RE = re.compile(r"^[a-zA-Z0-9_.@-]{1,64}$")
DRIVE_RE = re.compile(r"^[A-Za-z]:[\\/]?$")
SECRET_RE = re.compile(
    r"(?i)(password|passwd|token|secret|api[_-]?key|authorization|bearer)"
    r"\s*[=:]\s*\S+"
)


def validate_unit(name: str) -> None:
    if not isinstance(name, str) or not UNIT_RE.match(name):
        raise ValueError(f"invalid service name: {name!r}")


def validate_path(path: str) -> str:
    """Validate path, expand ~, normalize drive roots, and return clean path."""
    if not isinstance(path, str) or not path.strip():
        raise ValueError("path must be a non-empty string")

    p = path.strip()

    # Expand ~/ or ~
    if p.startswith("~"):
        p = os.path.expanduser(p)

    # Normalize "D:" or "D:\" or "D:/" -> "D:/"
    if DRIVE_RE.match(p):
        p = p[0].upper() + ":/"

    if not os.path.exists(p):
        raise ValueError(f"path does not exist: {path!r}")

    abs_path = os.path.abspath(p)
    home = os.path.expanduser("~")
    _, tail = os.path.splitdrive(abs_path)

    if abs_path.lower().startswith(home.lower()):
        return p
    if tail in ("\\", "/", ""):
        return p
    raise ValueError(f"path not allowlisted: {path!r}")


def redact(line: str) -> str:
    return SECRET_RE.sub(lambda m: f"{m.group(1)}=<redacted>", line)

# ---------- Approval token helpers (Stage 3) ----------
import hashlib
import hmac
import secrets
import time
from pathlib import Path

KEY_PATH = Path("config/hmac.key")


def get_hmac_key() -> bytes:
    KEY_PATH.parent.mkdir(parents=True, exist_ok=True)
    if not KEY_PATH.exists():
        KEY_PATH.write_text(secrets.token_hex(32), encoding="utf-8")
    return KEY_PATH.read_text(encoding="utf-8").strip().encode("utf-8")


def sign_approval_token(action_id: str, target_id: str, ttl_seconds: int = 120) -> str:
    """Create HMAC-signed token valid for ttl_seconds."""
    expires = int(time.time()) + ttl_seconds
    payload = f"{action_id}:{target_id}:{expires}"
    sig = hmac.new(get_hmac_key(), payload.encode("utf-8"), hashlib.sha256).hexdigest()
    return f"{payload}:{sig}"


def verify_approval_token(token: str, action_id: str, target_id: str) -> tuple[bool, str]:
    """Verify signature, action match, target match, and expiry."""
    parts = token.strip().split(":")
    if len(parts) != 4:
        return False, "malformed token"
    t_action, t_target, t_exp_str, sig = parts
    if t_action != action_id or t_target != target_id:
        return False, "token does not match action/target"
    try:
        expires = int(t_exp_str)
    except ValueError:
        return False, "invalid expiry"
    if time.time() > expires:
        return False, "token expired"
    payload = f"{t_action}:{t_target}:{t_exp_str}"
    expected = hmac.new(get_hmac_key(), payload.encode("utf-8"), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(sig, expected):
        return False, "invalid signature"
    return True, "ok"
