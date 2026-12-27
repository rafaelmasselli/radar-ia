"""Where the OpenClaw CLI and its jobs are on this machine.

Each value can be overridden with an environment variable, e.g. in a systemd drop-in.
"""

from __future__ import annotations

import os
import re
import shutil
from pathlib import Path

ALERT_JOB_ID = os.environ.get("OPENCLAW_ALERT_JOB_ID", "634ca7b3-50e3-406c-823e-6b21cc12354e")     # "ai-news-alertas"
DIGEST_JOB_ID = os.environ.get("OPENCLAW_DIGEST_JOB_ID", "16d9e022-7ddb-45a2-9664-901e17a999f3")   # "ai-news-digest"

NVM_VERSIONS = Path.home() / ".nvm/versions/node"
ENTRY_POINT = "lib/node_modules/openclaw/openclaw.mjs"
CONFIG_FILE = Path.home() / ".openclaw/openclaw.json"


def _version(node_dir: Path) -> tuple[int, ...]:
    return tuple(int(n) for n in re.findall(r"\d+", node_dir.name))


def _installed_dirs() -> list[Path]:
    return [d for d in NVM_VERSIONS.glob("v*") if (d / ENTRY_POINT).exists()]


def in_charge() -> bool:
    """Whether OpenClaw polls the news on this machine, so the server must not do it too.

    Any trace of it counts: an item the server collects first never becomes a WhatsApp alert.
    """
    return bool(os.environ.get("OPENCLAW_NODE_DIR") or CONFIG_FILE.exists() or _installed_dirs()
                or shutil.which("openclaw"))


def node_dir() -> Path:
    """OPENCLAW_NODE_DIR, or the newest nvm Node.js that has OpenClaw installed."""
    if configured := os.environ.get("OPENCLAW_NODE_DIR"):
        return Path(configured)
    installed = _installed_dirs()
    if not installed:
        raise FileNotFoundError(f"OpenClaw not found under {NVM_VERSIONS}; set OPENCLAW_NODE_DIR")
    return max(installed, key=_version)


def command(*args: str) -> list[str]:
    """Full command line for the OpenClaw CLI (the services have no Node.js on PATH)."""
    node = node_dir()
    return [str(node / "bin/node"), str(node / ENTRY_POINT), *args]
