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
