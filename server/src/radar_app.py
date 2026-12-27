#!/usr/bin/env python3
"""Radar IA — central local das notícias de IA e software.

Servidor HTTP só em 127.0.0.1 (porta 18795), rodando como serviço do systemd
do usuário. Em segundo plano, a cada minuto:

  1. copia o histórico do ai_news_watch.py (items.jsonl, 14 dias) para o
     arquivo próprio do app (radar.db, 90 dias; favoritos ficam para sempre);
  2. pede ao LLM título e resumo em PT-BR do que ainda não tem (mesmo cache
     do digest das 8h, então o texto é igual nos dois);
  3. manda notificação no desktop (KDE) das novidades, com botão "Abrir".

A interface é o radar.html, aberto pelo app desktop em Electron (electron/,
atalho "Radar IA" no menu) ou em qualquer navegador em http://127.0.0.1:18795.
"""

from __future__ import annotations

import hashlib
import html
import json
import os
import re
import subprocess
import sys
import threading
import time
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

HERE = Path(__file__).resolve().parent
sys.path.append(str(HERE))   # the service runs `python3 -I`, which leaves this folder out of sys.path

import ai_news_digest as digest
import ai_news_watch as watch
import openclaw_cli
import radar_ai
import relevance
import sources
import stories
import topics

HOST = "127.0.0.1"
PORT = int(os.environ.get("RADAR_PORT", "18795"))
APP_URL = f"http://{HOST}:{PORT}/"
HTML_FILE = HERE.parent / "web/radar.html"
ICON_FILE = digest.ROOT / "electron/assets/radar-ia.svg"
LOOP_SECONDS = 60
AUTO_FETCH_SECONDS = 15 * 60   # same pace as the OpenClaw job
ARCHIVE_DAYS = 90
NOTIFY_MODES = {"todas", "destaques", "desligadas"}
PROFILE_SETTING = "radar_profile"
TOP_UP_DAYS = 2           # the server loop rates new arrivals by itself; older ones wait for the button
STORY_DAYS = 14          # same-story pairs are checked over the reader's default period

wake = threading.Event()
status_lock = threading.Lock()
STATUS: dict = {"last_cycle": None, "llm_ok": None, "pending": 0, "error": None, "fetching": False}


def log(msg: str) -> None:
    watch.log(f"radar {msg}")


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


# ---------------------------------------------------------------------------
# Banco
# ---------------------------------------------------------------------------

def db():
    con = digest.db_connect()
    con.executescript("""
        CREATE TABLE IF NOT EXISTS items (
            id TEXT PRIMARY KEY, source TEXT NOT NULL, label TEXT, key TEXT,
            title TEXT, url TEXT, published TEXT, seen_at TEXT NOT NULL, extra TEXT,
            read INTEGER NOT NULL DEFAULT 0, starred INTEGER NOT NULL DEFAULT 0);
        CREATE INDEX IF NOT EXISTS items_seen ON items(seen_at);
        CREATE TABLE IF NOT EXISTS settings (k TEXT PRIMARY KEY, v TEXT);
        CREATE TABLE IF NOT EXISTS ai_summary (id TEXT PRIMARY KEY, data TEXT NOT NULL, created_at TEXT);
    """)
    if "summary" not in {column["name"] for column in con.execute("PRAGMA table_info(items)")}:
        con.execute("ALTER TABLE items ADD COLUMN summary TEXT")      # databases created before feed summaries
    relevance.ensure_schema(con)
    stories.ensure_schema(con)
    return con


def get_setting(con, k: str, default: str | None = None) -> str | None:
    row = con.execute("SELECT v FROM settings WHERE k=?", (k,)).fetchone()
    return row["v"] if row else default


def set_setting(con, k: str, v: str) -> None:
    with con:
        con.execute("INSERT INTO settings(k, v) VALUES(?, ?) ON CONFLICT(k) DO UPDATE SET v=excluded.v", (k, v))


def sync_history(con) -> None:
    rows = watch.load_history()
    with con:
        con.executemany(
            """INSERT OR IGNORE INTO items (id, source, label, key, title, url, published, seen_at, extra, summary)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            [(digest.item_id(r), r["source"], r.get("label"), r["key"], r.get("title"), r.get("url"),
              r.get("published"), r["seen_at"], r.get("extra") or "", r.get("summary") or "") for r in rows])
        cutoff = (utcnow() - timedelta(days=ARCHIVE_DAYS)).isoformat(timespec="seconds")
        con.execute("DELETE FROM items WHERE seen_at < ? AND starred = 0", (cutoff,))
        con.execute("DELETE FROM enrich WHERE id NOT IN (SELECT id FROM items) AND updated_at < ?", (cutoff,))
        stories.prune(con)


# ---------------------------------------------------------------------------
# Ciclo em segundo plano
# ---------------------------------------------------------------------------

def pending_articles(con) -> list[dict]:
    rows = con.execute(f"""
        SELECT i.* FROM items i LEFT JOIN enrich e ON e.id = i.id
        WHERE i.source NOT LIKE '{sources.GITHUB}%' AND e.titulo_pt IS NULL
          AND COALESCE(e.attempts, 0) < {digest.MAX_ATTEMPTS}
        ORDER BY i.source LIKE '{sources.STUDY}%', i.seen_at DESC LIMIT 60""").fetchall()
    return [dict(r) for r in rows]


def top_up_stories(con) -> None:
    """Ask the local model about new same-story candidates, so repeated news folds into one card."""
    if not digest.llm_ready():
        return
    articles = [r for r in window_rows(con, STORY_DAYS) if r["kind"] == "article" and r.get("resumo")]
    try:
        decided = STORIES.top_up(articles)
    except Exception as exc:  # noqa: BLE001 — a model hiccup must not break the cycle
        log(f"WARN stories: {type(exc).__name__}: {exc}")
        return
    if decided:
        log(f"INFO stories: checked {decided} same-story pairs")


def cycle() -> None:
    con = db()
    try:
        sync_history(con)
        todo = pending_articles(con)
        if todo:
            digest.enrich_cached(todo)
        left = len(pending_articles(con))
        ready = digest.llm_ready() if left else True
        with status_lock:
            STATUS.update(pending=left, llm_ok=ready)
        notify_new(con)
        top_up_ratings(con)
        top_up_stories(con)
        with status_lock:
            STATUS.update(last_cycle=utcnow().isoformat(timespec="seconds"), error=None)
    finally:
        con.close()


def loop() -> None:
    while True:
        try:
            cycle()
        except Exception as exc:  # noqa: BLE001 — o servidor não pode cair por isso
            log(f"ERROR ciclo: {type(exc).__name__}: {exc}")
            with status_lock:
                STATUS["error"] = f"{type(exc).__name__}: {exc}"
        wake.wait(LOOP_SECONDS)
        wake.clear()


# ---------------------------------------------------------------------------
# Notificações no desktop
# ---------------------------------------------------------------------------

PER_ITEM_MAX = 4          # até 4 novidades: uma notificação por notícia; mais que isso, uma com a lista
BATCH_LINES = 10
DESKTOP_ID = "radar-ia"   # liga as notificações ao app "Radar IA" (radar-ia.desktop)


def _launch(argv: list[str], token: str | None = None) -> None:
    env = dict(os.environ)
    if token:
        env["XDG_ACTIVATION_TOKEN"] = token        # Wayland: deixa a janela vir para a frente
    try:
        subprocess.Popen(argv, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         start_new_session=True)
    except OSError as exc:
        log(f"WARN abrir {argv[0]}: {exc}")


DESKTOP_APP = Path.home() / ".local/bin/radar-ia"   # Electron app installed by deploy/install.sh


def open_window(token: str | None = None) -> None:
    # Prefer the desktop app (single instance: it just raises its window); fall back to Chrome.
    if DESKTOP_APP.exists():
        _launch([str(DESKTOP_APP)], token)
    else:
        _launch(["google-chrome", f"--app={APP_URL}", "--class=RadarIA"], token)


def open_url(url: str, token: str | None = None) -> None:
    _launch(["xdg-open", url], token)


def _esc(text: str) -> str:
    return html.escape(text or "", quote=False)


def _link(url: str | None, text: str) -> str:
    if url and re.match(r"https?://", url):
        return f'<a href="{html.escape(url, quote=True)}">{_esc(text)}</a>'
    return _esc(text)


def _release_name(r: dict) -> str:
    repo = r["source"].removeprefix(sources.GITHUB)
    tag = unquote((r.get("url") or "").rsplit("/", 1)[-1]) or r.get("title") or ""
    return f"{sources.repo_name(repo)} {tag}"


class Notifier:
    """Notificações nativas do Plasma (org.freedesktop.Notifications via D-Bus).

    - hint desktop-entry=radar-ia: o KDE mostra como app "Radar IA" (ícone, grupo
      próprio no histórico, configurável em Configurações → Notificações);
    - links no corpo continuam clicáveis no histórico, mesmo depois que o popup some;
    - o serviço fica escutando os cliques: abre a notícia e marca como lida.
    """

    def __init__(self) -> None:
        self.bus = None
        self.clicks: dict[int, dict] = {}
        self.tokens: dict[int, str] = {}
        self.lock = threading.Lock()
        try:
            import gi
            gi.require_version("Gio", "2.0")
            from gi.repository import Gio, GLib
            self.Gio, self.GLib = Gio, GLib
            self.bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
            for name, cb in (("ActionInvoked", self._on_action), ("ActivationToken", self._on_token),
                             ("NotificationClosed", self._on_closed)):
                self.bus.signal_subscribe(None, "org.freedesktop.Notifications", name,
                                          "/org/freedesktop/Notifications", None,
                                          Gio.DBusSignalFlags.NONE, cb)
            threading.Thread(target=GLib.MainLoop().run, daemon=True, name="glib").start()
        except Exception as exc:  # noqa: BLE001 — cai no notify-send
            log(f"WARN D-Bus indisponível, usando notify-send: {type(exc).__name__}: {exc}")
            self.bus = None

    # -- sinais do servidor de notificações ---------------------------------
    def _on_token(self, _c, _s, _p, _i, _n, params) -> None:
        nid, token = params.unpack()
        with self.lock:
            if nid in self.clicks:
                self.tokens[nid] = token

    def _on_action(self, _c, _s, _p, _i, _n, params) -> None:
        nid, key = params.unpack()
        with self.lock:
            info = self.clicks.get(nid)
            token = self.tokens.pop(nid, None)
        if not info:
            return
        if key == "default" and info.get("url"):
            open_url(info["url"], token)
            if info.get("ids"):
                threading.Thread(target=mark_read, args=(info["ids"], True), daemon=True).start()
        else:
            open_window(token)

    def _on_closed(self, _c, _s, _p, _i, _n, params) -> None:
        nid, reason = params.unpack()
        if reason == 2:                      # dispensada pelo usuário
            with self.lock:
                self.clicks.pop(nid, None)
                self.tokens.pop(nid, None)

    # -- envio ---------------------------------------------------------------
    def send(self, summary: str, body: str, click: dict, origin: str | None = None) -> None:
        actions = ["default", "Abrir", "radar", "Abrir Radar"]
        if self.bus is None:
            subprocess.run(["notify-send", "-a", "Radar IA", "-i", "radar-ia",
                            f"--hint=string:desktop-entry:{DESKTOP_ID}", summary, body],
                           capture_output=True, timeout=30)
            return
        GLib = self.GLib
        hints = {"desktop-entry": GLib.Variant("s", DESKTOP_ID), "urgency": GLib.Variant("y", 1)}
        if origin:
            hints["x-kde-origin-name"] = GLib.Variant("s", origin)
        params = GLib.Variant("(susssasa{sv}i)", ("Radar IA", 0, "radar-ia", summary, body, actions, hints, -1))
        try:
            res = self.bus.call_sync("org.freedesktop.Notifications", "/org/freedesktop/Notifications",
                                     "org.freedesktop.Notifications", "Notify", params,
                                     GLib.VariantType("(u)"), self.Gio.DBusCallFlags.NONE, 10_000, None)
        except Exception as exc:  # noqa: BLE001
            log(f"WARN notificação: {type(exc).__name__}: {exc}")
            return
        with self.lock:
            self.clicks[res.unpack()[0]] = click
            while len(self.clicks) > 500:
                self.clicks.pop(next(iter(self.clicks)))

    def item(self, r: dict) -> None:
        if sources.is_release(r["source"]):
            summary = f"📦 {_release_name(r)}"
            body = "Nova versão publicada no GitHub.\n" + _link(r.get("url"), "Ver notas da versão")
            origin = "GitHub"
        else:
            fire = "🔥 " if (r.get("importancia") or 0) >= 4 else ""
            summary = fire + (r.get("titulo_pt") or r.get("title") or "")
            body = _esc(r.get("resumo") or (r.get("title") if r.get("titulo_pt") else "") or "")
            domain = urlparse(r.get("url") or "").netloc.removeprefix("www.")
            body = (body + "\n" if body else "") + _link(r.get("url"), f"Ler em {domain}" if domain else "Ler")
            origin = r.get("label")
        self.send(summary, body, {"url": r.get("url"), "ids": [r["id"]]}, origin)

    def batch(self, rows: list[dict]) -> None:
        lines = []
        for r in rows[:BATCH_LINES]:
            if sources.is_release(r["source"]):
                lines.append("📦 " + _link(r.get("url"), _release_name(r)))
            else:
                fire = "🔥 " if (r.get("importancia") or 0) >= 4 else "• "
                lines.append(fire + _link(r.get("url"), r.get("titulo_pt") or r.get("title") or ""))
        more = len(rows) - BATCH_LINES
        lines.append(_link(APP_URL, f"… e mais {more} no Radar" if more > 0 else "Ver tudo no Radar"))
        self.send(f"{len(rows)} novidades de IA e software", "\n".join(lines), {"url": None})


NOTIFIER: Notifier | None = None


def notify_new(con) -> None:
    mark = get_setting(con, "notified_until")
    newest = con.execute("SELECT MAX(seen_at) AS m FROM items").fetchone()["m"]
    if mark is None:                      # primeira execução: não notifica o passado
        set_setting(con, "notified_until", newest or utcnow().isoformat(timespec="seconds"))
        return
    if not newest or newest <= mark:
        return
    mode = get_setting(con, "notify_mode", "todas")
    rows = [dict(r) for r in con.execute(f"""
        SELECT i.*, e.titulo_pt, e.resumo, e.importancia FROM items i LEFT JOIN enrich e ON e.id = i.id
        WHERE i.seen_at > ? AND i.source NOT LIKE '{sources.STUDY}%'
        ORDER BY COALESCE(e.importancia, 0) DESC, i.seen_at DESC""", (mark,))]
    # espera o resumo dos artigos novos (até 10 min) para a notificação já sair em PT-BR
    waiting = [r for r in rows if not sources.is_release(r["source"]) and not r["titulo_pt"]]
    if waiting and digest.gpu_ok():
        oldest = min(r["seen_at"] for r in waiting)
        if utcnow() - datetime.fromisoformat(oldest) < timedelta(minutes=10):
            return
    set_setting(con, "notified_until", newest)
    if mode == "desligadas" or NOTIFIER is None:
        return
    if mode == "destaques":
        rows = [r for r in rows if sources.is_release(r["source"]) or sources.is_launch(r["source"])
                or (r["importancia"] or 0) >= 4]
    # sites de notícia geral publicam muito: no desktop só o que importa
    news_min = 5
    rows = [r for r in rows if not sources.is_high_volume(r["source"]) or (r["importancia"] or 0) >= news_min]
    if not rows:
        return
    if len(rows) <= PER_ITEM_MAX:
        for r in reversed(rows):          # a mais importante chega por último e fica no topo
            NOTIFIER.item(r)
    else:
        NOTIFIER.batch(rows)


# ---------------------------------------------------------------------------
# API
# ---------------------------------------------------------------------------

LOCAL_TZ = datetime.now().astimezone().tzinfo


def local_day(iso: str) -> str:
    return datetime.fromisoformat(iso).astimezone(LOCAL_TZ).date().isoformat()


def load_rows(con, where: str = "", params: tuple | list = ()) -> list[dict]:
    rows = [dict(r) for r in con.execute(f"""
        SELECT i.*, e.titulo_pt, e.resumo, e.categoria, e.importancia, e.descricao, s.data AS ai_json,
               {relevance.COLUMNS_SQL}
        FROM items i LEFT JOIN enrich e ON e.id = i.id LEFT JOIN ai_summary s ON s.id = i.id
        {relevance.JOIN_SQL}
        {where} ORDER BY i.seen_at DESC""", params)]
    for r in rows:
        r["kind"] = sources.kind(r["source"])
        if r["kind"] == "release":
            repo = r["source"].removeprefix(sources.GITHUB)
            r["repo"] = repo
            r["repo_name"] = sources.repo_name(repo)
            r["tag"] = unquote((r["url"] or "").rsplit("/", 1)[-1]) or r["title"]
        elif r["categoria"] not in digest.CATEGORIES:
            r["categoria"] = digest.fallback_category(r)
        if r["kind"] == "study":
            r["video"], default = sources.is_video(r["source"]), sources.STUDY_TOPICS.get(r["source"])
            # Video descriptions mix ads and speaker bios: the channel's topic is a better guess.
            summary = "" if r["video"] and default else r["summary"] or ""
            r["topics"] = topics.classify(r["title"] or "", summary, default)
        r["pts"] = digest.prescore(r) if r["source"] == sources.HACKER_NEWS else None
        r["launch"] = sources.is_launch(r["source"])
        r["also"] = []
        r["ai"] = json.loads(r.pop("ai_json")) if r.get("ai_json") else None
        r["rel"] = relevance.pop_rating(r)
        # Study material is filed by publication date: the first fetch brings months of it at once.
        r["day"] = local_day((r["published"] if r["kind"] == "study" else None) or r["seen_at"])
    group_duplicates(con, [r for r in rows if r["kind"] == "article"])
    return [r for r in rows if not r.get("dup_of")]


def day_hash(rows: list[dict]) -> str:
    return hashlib.sha1("|".join(sorted(r["id"] for r in rows)).encode()).hexdigest()[:16]


def parse_days(value: object) -> int | None:
    """Reader period: "all" or a number of days (raises ValueError otherwise)."""
    return None if value == "all" else max(1, min(int(str(value)), 3650))


def window_rows(con, days: int | None) -> list[dict]:
    """What the reader lists for a period: items seen in it, plus starred ones and study material of any age."""
    if not days:
        return load_rows(con)
    since = (utcnow() - timedelta(days=days)).isoformat(timespec="seconds")
    return load_rows(con, f"WHERE i.seen_at >= ? OR i.starred = 1 OR i.source LIKE '{sources.STUDY}%'", (since,))


def list_items(days: int | None) -> dict:
    con = db()
    try:
        rows = window_rows(con, days)
        profile = current_profile(con)
        settings = {"notify_mode": get_setting(con, "notify_mode", "todas")}
        day_rows = con.execute("SELECT id, data FROM ai_summary WHERE id LIKE 'day:%'").fetchall()
    finally:
        con.close()
    radar = radar_summary(rows, profile)

    by_day: dict[str, list[dict]] = {}
    for r in rows:
        if r["kind"] == "study":
            continue
        by_day.setdefault(r["day"], []).append(r)
    days_ai = {}
    for row in day_rows:
        day = row["id"][4:]
        if day in by_day:
            data = json.loads(row["data"])
            current = by_day[day]
            data["novas"] = max(1, len(current) - data.get("total", 0)) if data.get("hash") != day_hash(current) else 0
            days_ai[day] = data
    with status_lock:
        status = dict(STATUS)
    return {"items": rows, "status": status, "settings": settings, "days_ai": days_ai, "radar": radar,
            "topics": topics.LABELS,
            "now": utcnow().isoformat(timespec="seconds"),
            "ui_version": int(HTML_FILE.stat().st_mtime)}


# ---------------------------------------------------------------------------
# IA sob demanda (resumo de notícia e do dia)
# ---------------------------------------------------------------------------

ai_locks: dict[str, threading.Lock] = {}
ai_locks_guard = threading.Lock()


def _ai_lock(key: str) -> threading.Lock:
    with ai_locks_guard:
        return ai_locks.setdefault(key, threading.Lock())


def _check_llm() -> None:
    if not digest.gpu_ok():
        raise radar_ai.SummaryError("a GPU não está disponível agora (o Gemma na CPU travaria o PC)")
    if not digest.llm_ready():
        raise radar_ai.SummaryError("o modelo local não está respondendo (o Ollama está ligado?)")


def _save_ai(con, key: str, data: dict) -> None:
    with con:
        con.execute("INSERT INTO ai_summary(id, data, created_at) VALUES(?, ?, ?) "
                    "ON CONFLICT(id) DO UPDATE SET data=excluded.data, created_at=excluded.created_at",
                    (key, json.dumps(data, ensure_ascii=False), utcnow().isoformat(timespec="seconds")))


def ai_item(item_id: str, force: bool) -> dict:
    with _ai_lock(item_id):                  # dois cliques no mesmo item = um resumo só
        con = db()
        try:
            rows = load_rows(con, "WHERE i.id = ?", (item_id,))
            if not rows:
                raise radar_ai.SummaryError("notícia não encontrada")
            row = rows[0]
            if row["ai"] and not force:
                return row["ai"]
            _check_llm()
            started = time.monotonic()
            data = radar_ai.summarize_item(row, digest.MODEL, digest.OLLAMA_URL)
            _save_ai(con, item_id, data)
            log(f"INFO resumo IA ({data['origem']}) em {time.monotonic() - started:.0f}s: {row['title'][:60]}")
            return data
        finally:
            con.close()


def ai_day(day: str, force: bool) -> dict:
    datetime.strptime(day, "%Y-%m-%d")       # valida o formato
    key = f"day:{day}"
    with _ai_lock(key):
        con = db()
        try:
            start = datetime.fromisoformat(day).replace(tzinfo=LOCAL_TZ)
            bounds = (start.astimezone(timezone.utc).isoformat(timespec="seconds"),
                      (start + timedelta(days=1)).astimezone(timezone.utc).isoformat(timespec="seconds"))
            rows = [r for r in load_rows(con, "WHERE i.seen_at >= ? AND i.seen_at < ?", bounds)
                    if r["kind"] != "study"]
            if not rows:
                raise radar_ai.SummaryError("não há notícias nesse dia")
            h = day_hash(rows)
            cached = con.execute("SELECT data FROM ai_summary WHERE id = ?", (key,)).fetchone()
            if cached and not force:
                data = json.loads(cached["data"])
                if data.get("hash") == h:
                    return {**data, "novas": 0}
            _check_llm()
            ranked = sorted(rows, key=lambda r: ((r["importancia"] or 0), digest.prescore(r)), reverse=True)
            started = time.monotonic()
            data = radar_ai.summarize_day(ranked[:60], digest.MODEL, digest.OLLAMA_URL)
            data.update(hash=h, total=len(rows))
            _save_ai(con, key, data)
            log(f"INFO resumo do dia {day} ({len(rows)} itens) em {time.monotonic() - started:.0f}s")
            return {**data, "novas": 0}
        finally:
            con.close()


# ---------------------------------------------------------------------------
# Personal relevance radar ("Para mim")
# ---------------------------------------------------------------------------

def _ask_local_llm(system: str, user: str, schema: dict) -> dict:
    return radar_ai.ollama_json(digest.MODEL, digest.OLLAMA_URL, system, user, schema)


RADAR = relevance.RelevanceRadar(_ask_local_llm, db, digest.MODEL,
                                 on_error=lambda message: log(f"ERROR radar: {message}"))
STORIES = stories.StoryVerifier(_ask_local_llm, db, digest.MODEL)


def current_profile(con) -> str:
    return get_setting(con, PROFILE_SETTING) or relevance.DEFAULT_PROFILE


def radar_backlog(rows: list[dict], profile: str) -> list[dict]:
    """Articles without a rating for the current profile, in the given (newest first) order."""
    key = relevance.profile_key(profile)
    return [r for r in rows if r["kind"] == "article" and not relevance.is_current(r["rel"], key)]


def radar_summary(rows: list[dict], profile: str) -> dict:
    """Counts for the reader's radar bar. Also swaps each rating's profile key for a "stale" flag."""
    backlog = radar_backlog(rows, profile)
    key = relevance.profile_key(profile)
    for r in rows:
        if r["rel"]:
            r["rel"]["stale"] = r["rel"].pop("profile") != key
    return {"articles": sum(r["kind"] == "article" for r in rows), "pending": len(backlog),
            "profile": profile, "default_profile": relevance.DEFAULT_PROFILE, "progress": RADAR.progress()}


def start_radar(days: int | None) -> dict:
    con = db()
    try:
        profile = current_profile(con)
        backlog = radar_backlog(window_rows(con, days), profile)
    finally:
        con.close()
    if backlog:
        _check_llm()
    started = RADAR.start(backlog, profile)
    if started:
        log(f"INFO radar: rating {len(backlog)} articles")
    return {"ok": True, "started": started, "progress": RADAR.progress()}


def top_up_ratings(con) -> None:
    """Rate a batch of recent arrivals, so "Para mim" stays current without pressing the button."""
    profile = current_profile(con)
    backlog = radar_backlog(window_rows(con, TOP_UP_DAYS), profile)
    if not backlog or not digest.llm_ready():
        return
    try:
        rated = RADAR.top_up(backlog, profile)
    except Exception as exc:  # noqa: BLE001 — a model hiccup must not break the cycle
        log(f"WARN radar top-up: {type(exc).__name__}: {exc}")
        return
    if rated:
        log(f"INFO radar: rated {rated} new articles")


def save_settings(data: dict) -> str | None:
    """Store the settings present in the request. Returns an error message for the UI, or None."""
    updates: dict[str, str] = {}
    if "notify_mode" in data:
        if data["notify_mode"] not in NOTIFY_MODES:
            return "modo inválido"
        updates["notify_mode"] = data["notify_mode"]
    if "profile" in data:
        if not isinstance(data["profile"], str):
            return "perfil inválido"
        updates[PROFILE_SETTING] = relevance.normalize_profile(data["profile"])
    if not updates:
        return "nada para salvar"
    con = db()
    try:
        for key, value in updates.items():
            set_setting(con, key, value)
    finally:
        con.close()
    return None


def group_duplicates(con, articles: list[dict]) -> None:
    """Same story from different outlets becomes one card ("também em: …"), headed by the best-ranked one."""
    ranked = sorted(articles, key=lambda r: ((r["importancia"] or 0), digest.prescore(r)), reverse=True)
    heads = stories.story_heads(con, ranked)
    by_id = {r["id"]: r for r in ranked}
    for r in ranked:
        head = heads[r["id"]]
        if head != r["id"]:
            r["dup_of"] = head
            by_id[head]["also"].append({"id": r["id"], "label": r["label"], "url": r["url"]})


def mark_read(ids: list[str], read: bool) -> None:
    con = db()
    try:
        with con:
            con.executemany("UPDATE items SET read=? WHERE id=?", [(int(read), i) for i in ids])
    finally:
        con.close()


def set_star(item_id: str, starred: bool) -> None:
    con = db()
    try:
        with con:
            con.execute("UPDATE items SET starred=? WHERE id=?", (int(starred), item_id))
    finally:
        con.close()


def run_collector() -> None:
    """Run ai_news_watch.py in its own process. Its output is the WhatsApp message, which has no reader here."""
    subprocess.run([sys.executable, "-I", str(HERE / "ai_news_watch.py")], check=True, capture_output=True,
                   timeout=300, env={**os.environ, "NEWS_WATCH_NO_LLM": "1"})   # the cycle asks for the summaries


def fetch_due(last_attempt: float, now: float) -> bool:
    """Whether the server should poll by itself: OpenClaw is not here and the last collection is old."""
    if openclaw_cli.in_charge():
        return False
    try:
        last_attempt = max(last_attempt, watch.STATE_FILE.stat().st_mtime)
    except FileNotFoundError:
        pass                              # first run
    return now - last_attempt >= AUTO_FETCH_SECONDS


def auto_fetch_loop() -> None:
    last_attempt = 0.0
    while True:
        if fetch_due(last_attempt, time.time()):
            last_attempt = time.time()
            fetch_now()
        time.sleep(LOOP_SECONDS)


def fetch_now() -> None:
    """Busca as fontes agora: pelo job do OpenClaw (que avisa no WhatsApp) ou, sem ele, direto."""
    with status_lock:
        if STATUS["fetching"]:
            return
        STATUS["fetching"] = True
    try:
        if openclaw_cli.in_charge():
            subprocess.run(openclaw_cli.command("automations", "run", openclaw_cli.ALERT_JOB_ID),
                           capture_output=True, timeout=120)
            time.sleep(15)                # o job leva alguns segundos para gravar o histórico
        else:
            run_collector()
    except Exception as exc:  # noqa: BLE001
        log(f"WARN fetch_now: {type(exc).__name__}: {exc}")
    finally:
        with status_lock:
            STATUS["fetching"] = False
        wake.set()


class Handler(BaseHTTPRequestHandler):
    server_version = "RadarIA/1.0"

    def log_message(self, *args) -> None:  # silencia o log de acesso
        pass

    def _host_ok(self) -> bool:
        return self.headers.get("Host") in {f"127.0.0.1:{PORT}", f"localhost:{PORT}"}

    def _send(self, code: int, body: bytes, ctype: str) -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, obj, code: int = 200) -> None:
        self._send(code, json.dumps(obj, ensure_ascii=False).encode(), "application/json; charset=utf-8")

    def do_GET(self) -> None:
        if not self._host_ok():
            return self._send(403, b"forbidden", "text/plain")
        url = urlparse(self.path)
        if url.path == "/":
            return self._send(200, HTML_FILE.read_bytes(), "text/html; charset=utf-8")
        if url.path == "/icon.svg":
            return self._send(200, ICON_FILE.read_bytes(), "image/svg+xml")
        if url.path == "/api/ping":
            return self._json({"ok": True})
        if url.path == "/api/items":
            try:
                days = parse_days(parse_qs(url.query).get("days", ["14"])[0])
            except ValueError:
                return self._json({"error": "período inválido"}, 400)
            return self._json(list_items(days))
        if url.path == "/api/radar/progress":
            return self._json({"progress": RADAR.progress()})
        return self._send(404, b"not found", "text/plain")

    def do_POST(self) -> None:
        # Host + cabeçalho próprio: outro site aberto no navegador não consegue chamar a API.
        if not self._host_ok() or self.headers.get("X-Radar") != "1":
            return self._send(403, b"forbidden", "text/plain")
        try:
            length = min(int(self.headers.get("Content-Length") or 0), 1_000_000)
            data = json.loads(self.rfile.read(length) or b"{}")
        except (ValueError, json.JSONDecodeError):
            return self._json({"error": "json inválido"}, 400)
        path = urlparse(self.path).path
        if path == "/api/read":
            ids = [str(i) for i in data.get("ids", [])][:5000]
            mark_read(ids, bool(data.get("read", True)))
        elif path == "/api/star":
            set_star(str(data.get("id")), bool(data.get("starred")))
        elif path == "/api/settings":
            error = save_settings(data)
            if error:
                return self._json({"error": error}, 400)
        elif path == "/api/radar/run":
            try:
                return self._json(start_radar(parse_days(data.get("days", "14"))))
            except ValueError:
                return self._json({"error": "período inválido"}, 400)
            except radar_ai.SummaryError as exc:
                return self._json({"error": str(exc)}, 502)
        elif path == "/api/fetch":
            threading.Thread(target=fetch_now, daemon=True).start()
        elif path in ("/api/ai/item", "/api/ai/day"):
            try:
                if path == "/api/ai/item":
                    data = ai_item(str(data.get("id")), bool(data.get("force")))
                else:
                    data = ai_day(str(data.get("day")), bool(data.get("force")))
            except radar_ai.SummaryError as exc:
                return self._json({"error": str(exc)}, 502)
            except ValueError:
                return self._json({"error": "pedido inválido"}, 400)
            except Exception as exc:  # noqa: BLE001
                log(f"ERROR IA: {type(exc).__name__}: {exc}")
                return self._json({"error": f"falha inesperada ({type(exc).__name__})"}, 500)
            return self._json({"ok": True, "ai": data})
        else:
            return self._send(404, b"not found", "text/plain")
        return self._json({"ok": True})


def main() -> int:
    global NOTIFIER
    db().close()
    NOTIFIER = Notifier()
    threading.Thread(target=loop, daemon=True).start()
    threading.Thread(target=auto_fetch_loop, daemon=True).start()
    server = ThreadingHTTPServer((HOST, PORT), Handler)
    log(f"INFO servidor em {APP_URL}")
    server.serve_forever()
    return 0


if __name__ == "__main__":
    sys.exit(main())
