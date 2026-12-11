#!/usr/bin/env python3
"""Vigia do canal WhatsApp do OpenClaw.

Quando a rede demora a subir (boot, volta da suspensão), o WhatsApp esgota as
12 tentativas, entra em "terminal disconnect" e o health-monitor do OpenClaw
não tenta mais. Este script roda a cada 5 min (systemd timer) e, se a rede
estiver ok e o canal parado, reinicia o gateway. Tem trava contra loop.
"""
import json
import socket
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

NODE_DIR = Path.home() / ".nvm/versions/node/v24.24.0"
OPENCLAW = [str(NODE_DIR / "bin/node"), str(NODE_DIR / "lib/node_modules/openclaw/openclaw.mjs")]
STATE_DIR = Path.home() / ".openclaw/news-watch"
LOG = STATE_DIR / "watchdog.log"
STAMP = STATE_DIR / ".watchdog-last-restart"
MIN_RESTART_INTERVAL = 20 * 60  # s entre reinícios forçados
STARTUP_GRACE = 5 * 60  # s após o canal iniciar, deixa o próprio OpenClaw tentar


def log(msg: str) -> None:
    ts = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with LOG.open("a") as f:
        f.write(f"{ts} {msg}\n")


def network_ok() -> bool:
    try:
        socket.getaddrinfo("web.whatsapp.com", 443)
        return True
    except OSError:
        return False


def main() -> int:
    if not network_ok():
        return 0  # sem rede, reiniciar não adianta
    if subprocess.run(["systemctl", "--user", "is-active", "--quiet", "openclaw-gateway"]).returncode != 0:
        return 0  # gateway parado/reiniciando: systemd cuida
    try:
        out = subprocess.run(OPENCLAW + ["channels", "status", "--json"],
                             capture_output=True, text=True, timeout=60).stdout
        wa = json.loads(out)["channels"]["whatsapp"]
    except Exception as e:  # gateway ainda subindo, saída inesperada etc.
        log(f"WARN status ilegível: {type(e).__name__}: {e}")
        return 0
    if wa.get("running"):
        return 0
    now = time.time()
    last_start = (wa.get("lastStartAt") or 0) / 1000
    if now - last_start < STARTUP_GRACE:
        return 0
    try:
        if now - float(STAMP.read_text()) < MIN_RESTART_INTERVAL:
            return 0
    except (OSError, ValueError):
        pass
    STAMP.write_text(str(now))
    err = wa.get("lastError") or wa.get("healthState")
    log(f"WhatsApp parado ({err}); reiniciando gateway")
    subprocess.run(["systemctl", "--user", "restart", "openclaw-gateway"], check=False)
    return 0


if __name__ == "__main__":
    sys.exit(main())
