#!/usr/bin/env python3
"""Watchdog for OpenClaw's WhatsApp channel. A systemd timer runs it every 5 minutes.

1. Revive a dead channel. When the network is slow to come back (boot, resume
   from suspend), WhatsApp burns its reconnect attempts, ends in a "terminal
   disconnect" and OpenClaw's health monitor stops trying. With the network up
   and the channel down, restart the gateway, at most once every 20 minutes.

2. Resend a lost daily digest. After a resume, OpenClaw runs the missed 08:00
   digest right away, usually before WhatsApp has reconnected, and the delivery
   is dropped. Once the channel has been connected for a minute, re-run the
   digest job if today's run did not deliver: at most twice a day, 20 minutes apart.
"""

from __future__ import annotations

import json
import socket
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

NODE_DIR = Path.home() / ".nvm/versions/node/v24.24.0"
OPENCLAW = [str(NODE_DIR / "bin/node"), str(NODE_DIR / "lib/node_modules/openclaw/openclaw.mjs")]
STATE_DIR = Path.home() / ".openclaw/news-watch"
LOG = STATE_DIR / "watchdog.log"
RESTART_STAMP = STATE_DIR / ".watchdog-last-restart"
RESEND_STAMP = STATE_DIR / ".watchdog-digest-resend.json"
DIGEST_JOB_ID = "16d9e022-7ddb-45a2-9664-901e17a999f3"   # OpenClaw job "ai-news-digest"

MIN_RESTART_INTERVAL = 20 * 60   # s between forced gateway restarts
STARTUP_GRACE = 5 * 60           # s after the channel starts, let OpenClaw retry on its own
CONNECTED_GRACE = 60             # s the channel must stay connected before a resend
MIN_RESEND_INTERVAL = 20 * 60    # s between two resends of the same day's digest
MAX_RESENDS_PER_DAY = 2


def log(message: str) -> None:
    ts = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with LOG.open("a") as f:
        f.write(f"{ts} {message}\n")


def openclaw_json(*args: str) -> dict:
    """Run an OpenClaw CLI command and parse its JSON output (it may print a banner first)."""
    out = subprocess.run(OPENCLAW + list(args), capture_output=True, text=True, timeout=60).stdout
    return json.loads(out[out.index("{"):])


def network_ok() -> bool:
    try:
        socket.getaddrinfo("web.whatsapp.com", 443)
        return True
    except OSError:
        return False


def gateway_active() -> bool:
    return subprocess.run(["systemctl", "--user", "is-active", "--quiet", "openclaw-gateway"]).returncode == 0


def _seconds(ms: float | None) -> float:
    return (ms or 0) / 1000


# ---------------------------------------------------------------------------
# 1. Dead channel
# ---------------------------------------------------------------------------

def revive_channel(whatsapp: dict, now: datetime) -> None:
    if now.timestamp() - _seconds(whatsapp.get("lastStartAt")) < STARTUP_GRACE:
        return
    try:
        if now.timestamp() - float(RESTART_STAMP.read_text()) < MIN_RESTART_INTERVAL:
            return
    except (OSError, ValueError):
        pass
    RESTART_STAMP.write_text(str(now.timestamp()))
    log(f"WhatsApp down ({whatsapp.get('lastError') or whatsapp.get('healthState')}); restarting the gateway")
    subprocess.run(["systemctl", "--user", "restart", "openclaw-gateway"], check=False)


# ---------------------------------------------------------------------------
# 2. Lost digest
# ---------------------------------------------------------------------------

def digest_slot(job: dict, now: datetime) -> datetime | None:
    """Today's run time of a daily "M H * * *" job, or None for any other schedule."""
    schedule = job.get("schedule") or {}
    fields = (schedule.get("expr") or "").split()
    if schedule.get("kind") != "cron" or len(fields) != 5 or fields[2:] != ["*", "*", "*"]:
        return None
    minute, hour = fields[0], fields[1]
    if not (minute.isdigit() and hour.isdigit()):
        return None
    local = now.astimezone(ZoneInfo(schedule.get("tz") or "UTC"))
    return local.replace(hour=int(hour), minute=int(minute), second=0, microsecond=0)


def channel_settled(whatsapp: dict, now: datetime) -> bool:
    return (bool(whatsapp.get("running")) and bool(whatsapp.get("connected"))
            and whatsapp.get("lifecycle", "ready") == "ready"
            and now.timestamp() - _seconds(whatsapp.get("lastConnectedAt")) >= CONNECTED_GRACE)


def resend_reason(job: dict, whatsapp: dict, now: datetime, stamp: dict) -> str | None:
    """Why today's digest should be re-run, or None when it should be left alone."""
    state = job.get("state") or {}

    def field(key: str):
        return state.get(key, job.get(key))

    slot = digest_slot(job, now)
    last_run_ms = field("lastRunAtMs")
    if not job.get("enabled", True) or slot is None or now < slot or not last_run_ms:
        return None
    last_run = datetime.fromtimestamp(_seconds(last_run_ms), slot.tzinfo)
    if last_run < slot or field("lastDelivered") is not False or field("runningAtMs"):
        return None      # no run yet today (OpenClaw catches up by itself), delivered, or running now
    if not channel_settled(whatsapp, now):
        return None
    if stamp.get("day") == slot.date().isoformat() and (
            stamp.get("count", 0) >= MAX_RESENDS_PER_DAY
            or now.timestamp() - stamp.get("last", 0) < MIN_RESEND_INTERVAL):
        return None
    error = field("lastDeliveryError") or field("lastDeliveryStatus") or "unknown"
    return f"digest run at {last_run:%H:%M} was not delivered ({error}); re-running it"


def next_stamp(stamp: dict, slot: datetime, now: datetime) -> dict:
    day = slot.date().isoformat()
    count = stamp.get("count", 0) + 1 if stamp.get("day") == day else 1
    return {"day": day, "count": count, "last": now.timestamp()}


def resend_lost_digest(whatsapp: dict, now: datetime) -> None:
    try:
        answer = openclaw_json("cron", "get", DIGEST_JOB_ID)
    except Exception as exc:  # noqa: BLE001 — gateway still starting, unexpected output
        log(f"WARN digest job unreadable: {type(exc).__name__}: {exc}")
        return
    job = answer.get("job", answer)
    try:
        stamp = json.loads(RESEND_STAMP.read_text())
    except (OSError, ValueError):
        stamp = {}
    reason = resend_reason(job, whatsapp, now, stamp)
    if reason is None:
        return
    RESEND_STAMP.write_text(json.dumps(next_stamp(stamp, digest_slot(job, now), now)))
    log(reason)
    subprocess.run(OPENCLAW + ["cron", "run", DIGEST_JOB_ID], capture_output=True, timeout=60, check=False)


# ---------------------------------------------------------------------------

def main() -> int:
    if not network_ok() or not gateway_active():
        return 0      # no network: a restart would not help; gateway down: systemd handles it
    try:
        whatsapp = openclaw_json("channels", "status", "--json")["channels"]["whatsapp"]
    except Exception as exc:  # noqa: BLE001 — gateway still starting, unexpected output
        log(f"WARN status unreadable: {type(exc).__name__}: {exc}")
        return 0
    now = datetime.now(timezone.utc)
    if whatsapp.get("running"):
        resend_lost_digest(whatsapp, now)
    else:
        revive_channel(whatsapp, now)
    return 0


if __name__ == "__main__":
    sys.exit(main())
