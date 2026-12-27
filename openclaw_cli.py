"""Where the OpenClaw CLI and its jobs are on this machine.

Each value can be overridden with an environment variable, e.g. in a systemd drop-in.
"""

from __future__ import annotations

import os
import re
from pathlib import Path

ALERT_JOB_ID = os.environ.get("OPENCLAW_ALERT_JOB_ID", "634ca7b3-50e3-406c-823e-6b21cc12354e")     # "ai-news-alertas"
DIGEST_JOB_ID = os.environ.get("OPENCLAW_DIGEST_JOB_ID", "16d9e022-7ddb-45a2-9664-901e17a999f3")   # "ai-news-digest"

NVM_VERSIONS = Path.home() / ".nvm/versions/node"
ENTRY_POINT = "lib/node_modules/openclaw/openclaw.mjs"


def _version(node_dir: Path) -> tuple[int, ...]:
    return tuple(int(n) for n in re.findall(r"\d+", node_dir.name))


def node_dir() -> Path:
    """OPENCLAW_NODE_DIR, or the newest nvm Node.js that has OpenClaw installed."""
    if configured := os.environ.get("OPENCLAW_NODE_DIR"):
        return Path(configured)
    installed = [d for d in NVM_VERSIONS.glob("v*") if (d / ENTRY_POINT).exists()]
    if not installed:
        raise FileNotFoundError(f"OpenClaw not found under {NVM_VERSIONS}; set OPENCLAW_NODE_DIR")
    return max(installed, key=_version)


def command(*args: str) -> list[str]:
    """Full command line for the OpenClaw CLI (the services have no Node.js on PATH)."""
    node = node_dir()
    return [str(node / "bin/node"), str(node / ENTRY_POINT), *args]
