#!/usr/bin/env python3
"""ai_news_watch — coleta novidades de IA/software e imprime só o que é novo.

Feito para rodar como job `--command` do OpenClaw (a cada 15 min):
  - stdout = itens novos formatados para WhatsApp, ou `NO_REPLY` quando não
    há novidade (o OpenClaw suprime a entrega nesse caso);
  - exit 1 + stderr só quando TODAS as fontes falham (vira alerta de falha);
  - falhas parciais vão para o log, nunca para stderr (senão o OpenClaw
    enviaria um bloco stdout/stderr no chat).

Também mantém `last24h.md` no workspace do agente, lido pelo job de digest.

Uso:
  ai_news_watch.py              # execução normal (grava estado)
  ai_news_watch.py --dry-run    # mostra o que seria enviado, sem gravar nada

Na primeira vez que uma fonte aparece, ela é "semeada": tudo o que já existe
nela é marcado como visto sem notificar, para não disparar uma enxurrada.
"""

from __future__ import annotations

import argparse
import concurrent.futures as cf
import email.utils
import fcntl
import gzip
import html
import json
import os
import re
import sys
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.append(str(HERE))   # com `python3 -I` a pasta do script não entra no sys.path

import sources

# ---------------------------------------------------------------------------
# Regras das fontes (a lista de fontes fica em sources.toml)
# ---------------------------------------------------------------------------

STUDY_INTERVAL = timedelta(hours=6)     # feeds grandes e de baixa frequência: não a cada 15 min
STUDY_MAX_AGE = timedelta(days=180)     # estudo não envelhece como notícia
STUDY_MAX_PER_FEED = 10                 # por coleta; na 1ª, traz os mais recentes de cada fonte

# Fontes de volume (notícias e Reddit): tudo vai para o Radar IA; para o WhatsApp
# só o que o LLM marcar com importância >= NEWS_ALERT_MIN_IMPORTANCE (5 = lançamento
# grande, incidente grave, regulação) e que ainda não foi avisado.
MAX_GATED_PER_DAY = 8   # teto diário de alertas no WhatsApp vindos de fontes de volume
NEWS_ALERT_MIN_IMPORTANCE = 5
# promoções/achados de preço (comuns no Tecnoblog) não são notícia
NEWS_SKIP_RE = re.compile(r"\d+\s*% ?OFF|\bOFF\b|descontos?\b|ofertas?\b|cupom|promoção|promoções|"
                          r"Black Friday|menor preço|imperdível|achadinhos?|\bdeal(s)?\b|\b(cai|baixa)\s+\d+\s*%|"
                          r"para comprar|R\$\s?\d", re.IGNORECASE)
ALERT_MEMORY = timedelta(hours=48)    # não repete no WhatsApp a mesma história

# Lançamento de modelos: OpenRouter recebe os modelos fechados (GPT, Claude,
# Gemini…) logo após o anúncio; o Hugging Face, os abertos.
OPENROUTER_URL = "https://openrouter.ai/api/v1/models"
# variantes quantizadas/derivadas não interessam
HF_SKIP_RE = re.compile(r"gguf|awq|gptq|fp8|fp4|nvfp4|mxfp4|int4|int8|w4a16|w8a8|mlx|bnb|"
                        r"4bit|8bit|exl2|onnx|quantized|eagle|draft", re.IGNORECASE)

# Hacker News (front page), três faixas:
#   IA            >= HN_AI_MIN_POINTS
#   software/dev  >= HN_SOFTWARE_MIN_POINTS
#   qualquer tema >= HN_ANY_MIN_POINTS (só notícias enormes)
HN_AI_MIN_POINTS = 120
HN_SOFTWARE_MIN_POINTS = 250
HN_ANY_MIN_POINTS = 700
HN_AI_RE = re.compile(
    r"\b(AI|A\.I\.|LLMs?|GPT[-\w.]*|ChatGPT|Claude|Anthropic|OpenAI|Gemini|DeepMind|"
    r"Llama|Mistral|Qwen|DeepSeek|Kimi|Grok|xAI|Copilot|Cursor|agents?|agentic|MCP|RAG|"
    r"transformers?|diffusion|inference|fine-?tun\w*|embeddings?|neural|"
    r"machine learning|deep learning|foundation model|model weights|open[- ]weights?|"
    r"Hugging ?Face|Ollama|vLLM|NVIDIA|GPU|CUDA|Amodei|Altman|Hassabis)\b",
    re.IGNORECASE,
)
HN_SOFTWARE_RE = re.compile(
    r"\b(Show HN|open[- ]source|release[ds]?|launch(es|ed)?|Linux|kernel|Rust|Python|"
    r"Golang|TypeScript|JavaScript|Node(\.js)?|Postgres(QL)?|SQLite|database|compiler|"
    r"programming|developers?|GitHub|GitLab|API|SDK|framework|browser|Chrom(e|ium)|"
    r"Firefox|WebAssembly|Wasm|Docker|Kubernetes|Terraform|AWS|GCP|Azure|Cloudflare|"
    r"security|vulnerabilit(y|ies)|CVE|exploit|breach|unauthorized access|encryption|"
    r"cryptograph\w*|outage|LibreOffice|Ubuntu|macOS|Windows|Android|iOS|dbt|BigQuery)\b",
    re.IGNORECASE,
)

# ---------------------------------------------------------------------------
# Ajustes
# ---------------------------------------------------------------------------

MAX_ITEMS_PER_MESSAGE = 10   # o excedente vira "+N outros" (e entra no digest)
MAX_ITEM_AGE = timedelta(days=7)      # item com data mais velha não alerta
SEEN_RETENTION = timedelta(days=45)   # esquece chaves que saíram do feed
LOG_RETENTION = timedelta(days=14)    # histórico usado pelo digest
DIGEST_WINDOW = timedelta(hours=24)
HTTP_TIMEOUT = 20
USER_AGENT = "Mozilla/5.0 (X11; Linux x86_64) ai-news-watch/1.0"

PRERELEASE_RE = re.compile(
    r"(alpha|beta|\brc\d*\b|-rc|nightly|canary|preview|-dev|\bdev\d*\b|pre-?release)",
    re.IGNORECASE,
)

STATE_DIR = Path(os.environ.get(
    "NEWS_WATCH_STATE_DIR", Path.home() / ".openclaw" / "news-watch"))
DIGEST_FILE = Path(os.environ.get(
    "NEWS_WATCH_DIGEST_FILE",
    Path.home() / ".openclaw" / "workspace" / "news-watch" / "last24h.md"))
STATE_FILE = STATE_DIR / "state.json"
ITEMS_FILE = STATE_DIR / "items.jsonl"
LOG_FILE = STATE_DIR / "news-watch.log"
LOCK_FILE = STATE_DIR / ".lock"

ATOM = "{http://www.w3.org/2005/Atom}"
MEDIA = "{http://search.yahoo.com/mrss/}"
# onde os feeds põem a descrição: primeiro os campos de resumo, depois o texto completo
SUMMARY_TAGS = ("description", f"{ATOM}summary", "{http://purl.org/rss/1.0/modules/content/}encoded", f"{ATOM}content")
VIDEO_SUMMARY_TAG = f"{MEDIA}group/{MEDIA}description"        # YouTube
VIDEO_NOISE_RE = re.compile(r"^.*(?:https?://|\b\d?\d:\d\d\b).*$", re.MULTILINE)   # propaganda, links e capítulos
SUMMARY_CHARS = 240
SUMMARY_MIN_CHARS = 20          # menos que isso é ruído (ex.: "Comments", no Lobsters)
FEED_FOOTER_RE = re.compile(r"\s*The post .{1,300}? (?:appeared first on|first appeared on) .*$")


# ---------------------------------------------------------------------------
# Modelo
# ---------------------------------------------------------------------------

@dataclass
class Item:
    source: str      # id estável da fonte (chave do estado)
    label: str       # rótulo exibido
    key: str         # id estável do item dentro da fonte
    title: str
    url: str
    published: str | None = None   # ISO-8601 UTC, quando conhecido
    extra: str = ""                # ex.: "512 pts"
    summary: str = ""              # descrição curta que veio no feed

    def published_dt(self) -> datetime | None:
        return datetime.fromisoformat(self.published) if self.published else None


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def log(msg: str) -> None:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    with LOG_FILE.open("a", encoding="utf-8") as fh:
        fh.write(f"{now_utc().isoformat(timespec='seconds')} {msg}\n")


# ---------------------------------------------------------------------------
# Coleta
# ---------------------------------------------------------------------------

def http_get(url: str) -> bytes:
    req = urllib.request.Request(url, headers={
        "User-Agent": USER_AGENT,
        "Accept-Encoding": "gzip",
    })
    with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT) as resp:
        body = resp.read()
    # Decide pelo conteúdo, não pelo header: alguns CDNs (ex.: deepmind.google)
    # às vezes mandam o corpo comprimido sem Content-Encoding.
    if body[:2] == b"\x1f\x8b":
        body = gzip.decompress(body)
    elif body[:4] == b"\x28\xb5\x2f\xfd":
        from compression import zstd  # Python >= 3.14
        body = zstd.decompress(body)
    return body


def parse_date(text: str | None) -> str | None:
    if not text:
        return None
    text = text.strip()
    dt = None
    try:
        dt = email.utils.parsedate_to_datetime(text)          # RSS (RFC 822)
    except (TypeError, ValueError):
        try:
            dt = datetime.fromisoformat(text.replace("Z", "+00:00"))  # Atom
        except ValueError:
            return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).isoformat(timespec="seconds")


def clean(text: str | None) -> str:
    return re.sub(r"\s+", " ", text or "").strip()


def feed_summary(node: ET.Element, title: str) -> str:
    """Descrição do item em texto puro, cortada em SUMMARY_CHARS; vazia se não acrescentar nada ao título."""
    raw = next((text for tag in SUMMARY_TAGS if (text := clean(node.findtext(tag)))), "")
    raw = raw or clean(VIDEO_NOISE_RE.sub("", node.findtext(VIDEO_SUMMARY_TAG) or ""))
    text = re.sub(r"<(script|style)\b.*?</\1>|<[^>]*>", " ", raw[:50_000], flags=re.IGNORECASE)
    text = FEED_FOOTER_RE.sub("", clean(html.unescape(text)))
    if len(text) < SUMMARY_MIN_CHARS or text.casefold() == title.casefold():
        return ""
    if len(text) <= SUMMARY_CHARS:
        return text
    return text[:SUMMARY_CHARS].rsplit(" ", 1)[0].rstrip(" ,.;:–—-") + "…"


def parse_feed(source: str, label: str, raw: bytes) -> list[Item]:
    root = ET.fromstring(raw)
    items: list[Item] = []
    for node in root.iter("item"):                          # RSS 2.0
        title = clean(node.findtext("title"))
        link = clean(node.findtext("link"))
        guid = clean(node.findtext("guid")) or link or title
        if title and (link or guid):
            items.append(Item(source, label, guid, title, link or guid,
                              parse_date(node.findtext("pubDate")), summary=feed_summary(node, title)))
    for node in root.iter(f"{ATOM}entry"):                  # Atom
        title = clean(node.findtext(f"{ATOM}title"))
        link_el = node.find(f"{ATOM}link[@rel='alternate']")
        if link_el is None:
            link_el = node.find(f"{ATOM}link")
        link = link_el.get("href", "") if link_el is not None else ""
        key = clean(node.findtext(f"{ATOM}id")) or link or title
        date = node.findtext(f"{ATOM}published") or node.findtext(f"{ATOM}updated")
        if title and (link or key):
            items.append(Item(source, label, key, title, link or key, parse_date(date),
                              summary=feed_summary(node, title)))
    return items


def fetch_lab(feed: sources.Feed) -> list[Item]:
    return parse_feed(f"{sources.LAB}{feed.url}", feed.name, http_get(feed.url))


def fetch_github(repo: sources.Repo) -> list[Item]:
    url = f"https://github.com/{repo.repo}/releases.atom"
    items = parse_feed(f"{sources.GITHUB}{repo.repo}", f"GitHub · {repo.repo}", http_get(url))
    tag_re = re.compile(repo.tags) if repo.tags else None
    kept = []
    for i in items:
        tag = urllib.parse.unquote(i.url.rsplit("/", 1)[-1])
        if PRERELEASE_RE.search(i.title) or PRERELEASE_RE.search(tag):
            continue
        if tag_re and not tag_re.search(tag):
            continue
        kept.append(i)
    return kept


def fetch_news(feed: sources.Feed) -> list[Item]:
    items = [i for i in parse_feed(f"{sources.NEWS}{feed.url}", feed.name, http_get(feed.url))
             if not NEWS_SKIP_RE.search(i.title)]
    if feed.topic_filter:   # feeds de assunto amplo: só títulos de IA/software (mesmos filtros do HN)
        items = [i for i in items if HN_AI_RE.search(i.title) or HN_SOFTWARE_RE.search(i.title)]
    return items


def fetch_study(feed: sources.Feed | sources.Channel) -> list[Item]:
    items = parse_feed(f"{sources.STUDY}{feed.url}", feed.name, http_get(feed.url))
    return [i for i in items if not (sources.is_video(i.source) and "/shorts/" in i.url)]


def due_study_feeds(state: dict) -> list[sources.Feed | sources.Channel]:
    """Fontes de estudo nunca coletadas ou coletadas há mais de STUDY_INTERVAL."""
    checked = state.get("study_checked", {})
    cutoff = now_utc() - STUDY_INTERVAL
    return [feed for feed in sources.CATALOG.study_feeds
            if (ts := checked.get(f"{sources.STUDY}{feed.url}")) is None or datetime.fromisoformat(ts) <= cutoff]


def pick_study(items: list[Item]) -> list[Item]:
    """Os itens de estudo que entram no Radar: os mais recentes de cada fonte, até STUDY_MAX_AGE."""
    cutoff = now_utc() - STUDY_MAX_AGE
    by_source: dict[str, list[Item]] = {}
    for i in items:
        if sources.is_study(i.source) and (i.published_dt() or now_utc()) >= cutoff:
            by_source.setdefault(i.source, []).append(i)
    return [i for group in by_source.values()
            for i in sorted(group, key=lambda i: i.published or "", reverse=True)[:STUDY_MAX_PER_FEED]]


def _fmt_ctx(n) -> str:
    if not isinstance(n, int) or n <= 0:
        return ""
    return f"{n // 1_000_000}M" if n >= 1_000_000 else f"{round(n / 1024)}K"


def _fmt_price(p: dict) -> str:
    try:
        inp, out = float(p["prompt"]) * 1e6, float(p["completion"]) * 1e6
    except (KeyError, TypeError, ValueError):
        return ""
    if inp < 0 or out < 0:
        return ""
    if inp == 0 and out == 0:
        return "grátis"
    f = lambda x: f"${x:.2f}".rstrip("0").rstrip(".") if x >= 0.01 else f"${x:.3f}"
    return f"{f(inp)}/{f(out)} por 1M tokens"


def fetch_openrouter() -> list[Item]:
    data = json.loads(http_get(OPENROUTER_URL))["data"]
    items: list[Item] = []
    for m in data:
        mid = m.get("id") or ""
        if not mid or ":" in mid or mid.startswith("~"):      # variantes (:free, :tee…) e aliases
            continue
        created = m.get("created")
        pub = datetime.fromtimestamp(created, timezone.utc).isoformat(timespec="seconds") if created else None
        extra = " · ".join(x for x in (_fmt_ctx(m.get("context_length")) and f"{_fmt_ctx(m.get('context_length'))} ctx",
                                       _fmt_price(m.get("pricing") or {})) if x)
        items.append(Item(sources.OPENROUTER, "OpenRouter", mid, clean(m.get("name")) or mid,
                          f"https://openrouter.ai/{mid}", pub, extra))
    return items


def fetch_hf(entry: sources.Organization) -> list[Item]:
    org = entry.org
    url = (f"https://huggingface.co/api/models?author={urllib.parse.quote(org)}"
           "&sort=createdAt&direction=-1&limit=30")
    items: list[Item] = []
    for m in json.loads(http_get(url)):
        mid = m.get("id") or m.get("modelId") or ""
        if not mid or m.get("private") or HF_SKIP_RE.search(mid) or (m.get("likes") or 0) < entry.min_likes:
            continue
        items.append(Item(f"{sources.HUGGING_FACE}{org}", f"Hugging Face · {org}", mid, mid.split("/", 1)[-1],
                          f"https://huggingface.co/{mid}", parse_date(m.get("createdAt")),
                          f"{m.get('likes') or 0} likes"))
    return items


REDDIT_ENV = STATE_DIR / "reddit.env"
REDDIT_TOKEN = STATE_DIR / ".reddit-token.json"


def reddit_creds() -> dict | None:
    if not REDDIT_ENV.exists():
        return None
    creds = {}
    for line in REDDIT_ENV.read_text().splitlines():
        if "=" in line and not line.lstrip().startswith("#"):
            k, v = line.split("=", 1)
            creds[k.strip()] = v.strip().strip("'\"")
    need = ("REDDIT_CLIENT_ID", "REDDIT_CLIENT_SECRET", "REDDIT_USERNAME")
    return creds if all(creds.get(k) for k in need) else None


def reddit_get(path: str) -> dict:
    """GET autenticado em oauth.reddit.com (token app-only, renovado sozinho)."""
    import base64
    creds = reddit_creds()
    if not creds:
        raise RuntimeError("reddit.env ausente")
    ua = f"linux:radar-ia:1.0 (by /u/{creds['REDDIT_USERNAME']})"
    token = None
    try:
        cached = json.loads(REDDIT_TOKEN.read_text())
        if cached.get("expires_at", 0) > time.time() + 60:
            token = cached["access_token"]
    except (OSError, ValueError, KeyError):
        pass
    if not token:
        basic = base64.b64encode(f"{creds['REDDIT_CLIENT_ID']}:{creds['REDDIT_CLIENT_SECRET']}".encode()).decode()
        req = urllib.request.Request("https://www.reddit.com/api/v1/access_token",
                                     data=b"grant_type=client_credentials",
                                     headers={"User-Agent": ua, "Authorization": f"Basic {basic}"})
        with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT) as resp:
            data = json.loads(resp.read())
        token = data["access_token"]
        old = os.umask(0o077)
        try:
            atomic_write(REDDIT_TOKEN, json.dumps({"access_token": token,
                                                   "expires_at": time.time() + int(data.get("expires_in", 3600))}))
        finally:
            os.umask(old)
    req = urllib.request.Request(f"https://oauth.reddit.com{path}",
                                 headers={"User-Agent": ua, "Authorization": f"Bearer {token}"})
    with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT) as resp:
        return json.loads(resp.read())


def fetch_reddit(entry: sources.Subreddit) -> list[Item]:
    sub = entry.sub
    data = reddit_get(f"/r/{sub}/hot?limit=50&raw_json=1")
    items: list[Item] = []
    for child in data.get("data", {}).get("children", []):
        d = child.get("data") or {}
        if d.get("stickied") or d.get("over_18") or (d.get("score") or 0) < entry.min_score:
            continue
        created = d.get("created_utc")
        items.append(Item(
            f"{sources.REDDIT}{sub}", f"Reddit · r/{sub}", d["id"], clean(d.get("title")),
            f"https://www.reddit.com{d.get('permalink', '')}",
            datetime.fromtimestamp(created, timezone.utc).isoformat(timespec="seconds") if created else None,
            f"{d.get('score', 0)} pts"))
    return items


def fetch_hn() -> list[Item]:
    url = "https://hn.algolia.com/api/v1/search?tags=front_page&hitsPerPage=60"
    data = json.loads(http_get(url))
    items: list[Item] = []
    for hit in data.get("hits", []):
        title = clean(hit.get("title"))
        points = hit.get("points") or 0
        if not title or not (
            (points >= HN_AI_MIN_POINTS and HN_AI_RE.search(title))
            or (points >= HN_SOFTWARE_MIN_POINTS and HN_SOFTWARE_RE.search(title))
            or points >= HN_ANY_MIN_POINTS
        ):
            continue
        hn_url = f"https://news.ycombinator.com/item?id={hit['objectID']}"
        items.append(Item(
            sources.HACKER_NEWS, "Hacker News", hit["objectID"], title,
            hit.get("url") or hn_url,
            parse_date(hit.get("created_at")),
            f"{points} pts",
        ))
    return items


def collect(study_feeds: list[sources.Feed | sources.Channel]) -> tuple[dict[str, list[Item]], list[str]]:
    """Retorna (itens por fonte, fontes que falharam)."""
    catalog = sources.CATALOG
    jobs = {f"{sources.LAB}{f.url}": (fetch_lab, f) for f in catalog.labs}
    jobs |= {f"{sources.GITHUB}{r.repo}": (fetch_github, r) for r in catalog.github}
    jobs[sources.HACKER_NEWS] = (fetch_hn,)
    jobs |= {f"{sources.NEWS}{f.url}": (fetch_news, f) for f in catalog.news}
    jobs |= {f"{sources.STUDY}{f.url}": (fetch_study, f) for f in study_feeds}
    jobs[sources.OPENROUTER] = (fetch_openrouter,)
    jobs |= {f"{sources.HUGGING_FACE}{o.org}": (fetch_hf, o) for o in catalog.hugging_face}
    if reddit_creds():
        jobs |= {f"{sources.REDDIT}{s.sub}": (fetch_reddit, s) for s in catalog.reddit}

    results: dict[str, list[Item]] = {}
    failed: list[str] = []
    with cf.ThreadPoolExecutor(max_workers=12) as pool:
        futures = {pool.submit(fn, *args): src for src, (fn, *args) in jobs.items()}
        for fut in cf.as_completed(futures):
            src = futures[fut]
            try:
                results[src] = fut.result()
            except Exception as exc:  # noqa: BLE001 — qualquer falha de fonte é isolada
                failed.append(src)
                log(f"WARN {src}: {type(exc).__name__}: {exc}")
    return results, failed


# ---------------------------------------------------------------------------
# Estado
# ---------------------------------------------------------------------------

def load_state() -> dict:
    if STATE_FILE.exists():
        return json.loads(STATE_FILE.read_text(encoding="utf-8"))
    return {"sources": {}}


def atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def update_state(state: dict, results: dict[str, list[Item]]) -> tuple[list[Item], list[Item]]:
    """Marca itens como vistos. Retorna (novos para alertar, novos silenciosos).

    Silenciosos = itens de uma fonte semeada agora, ou velhos demais para alertar
    (ainda vão para o histórico se forem das últimas 24h, para o digest).
    """
    now = now_utc()
    alert: list[Item] = []
    quiet: list[Item] = []
    for src, items in results.items():
        bucket = state["sources"].get(src)
        seeding = bucket is None
        if seeding:
            bucket = state["sources"][src] = {}
        current = set()
        for item in items:
            current.add(item.key)
            if item.key in bucket:
                bucket[item.key] = now.isoformat(timespec="seconds")
                continue
            bucket[item.key] = now.isoformat(timespec="seconds")
            pub = item.published_dt()
            too_old = pub is not None and now - pub > MAX_ITEM_AGE
            (quiet if seeding or too_old else alert).append(item)
        # Esquece só chaves que sumiram do feed E não aparecem há muito tempo.
        cutoff = now - SEEN_RETENTION
        for key in [k for k, ts in bucket.items()
                    if k not in current and datetime.fromisoformat(ts) < cutoff]:
            del bucket[key]
    return alert, quiet


def append_history(items: list[Item]) -> None:
    if not items:
        return
    ITEMS_FILE.parent.mkdir(parents=True, exist_ok=True)
    ts = now_utc().isoformat(timespec="seconds")
    with ITEMS_FILE.open("a", encoding="utf-8") as fh:
        for item in items:
            fh.write(json.dumps({"seen_at": ts, **asdict(item)}, ensure_ascii=False) + "\n")


def load_history() -> list[dict]:
    if not ITEMS_FILE.exists():
        return []
    rows = []
    for line in ITEMS_FILE.read_text(encoding="utf-8").splitlines():
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return rows


def prune_history(rows: list[dict]) -> list[dict]:
    cutoff = now_utc() - LOG_RETENTION
    kept = [r for r in rows if datetime.fromisoformat(r["seen_at"]) >= cutoff]
    if len(kept) != len(rows):
        atomic_write(ITEMS_FILE, "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in kept))
    return kept


def recent_for_digest(rows: list[dict]) -> list[dict]:
    cutoff = now_utc() - DIGEST_WINDOW
    out = []
    seen: set[tuple[str, str]] = set()
    for r in rows:
        if sources.is_study(r["source"]):
            continue
        # Item semeado entra no digest só se a própria data for das últimas 24h.
        when = r.get("published") or r["seen_at"]
        ident = (r["source"], r["key"])
        if datetime.fromisoformat(when) >= cutoff and ident not in seen:
            seen.add(ident)
            out.append(r)
    return out


def write_digest_file(rows: list[dict]) -> None:
    generated = now_utc().astimezone().strftime("%Y-%m-%d %H:%M %Z")
    lines = [
        "# Novidades de IA e software — últimas 24h",
        "",
        f"Gerado em {generated} por ai_news_watch.py. {len(rows)} item(ns).",
        "",
    ]
    by_label: dict[str, list[dict]] = {}
    for r in rows:
        by_label.setdefault(r["label"], []).append(r)
    for label in sorted(by_label):
        lines.append(f"## {label}")
        for r in by_label[label]:
            extra = f" ({r['extra']})" if r.get("extra") else ""
            lines.append(f"- {r['title']}{extra} — {r['url']}")
        lines.append("")
    if not rows:
        lines.append("Nenhuma novidade registrada nas últimas 24h.")
    atomic_write(DIGEST_FILE, "\n".join(lines) + "\n")


# ---------------------------------------------------------------------------
# Saída
# ---------------------------------------------------------------------------

def _digest_module():
    """ai_news_digest.py, importado sob demanda (LLM + cache de resumos no radar.db)."""
    import ai_news_digest
    return ai_news_digest


def enrich_items(items: list[Item]) -> dict[tuple[str, str], dict]:
    """Título/resumo em PT-BR + importância via LLM (mesmo cache do Radar).
    Vazio se o LLM/GPU estiver indisponível — aí o alerta sai em inglês."""
    rows = [asdict(i) for i in items if not sources.is_release(i.source)]
    if not rows or os.environ.get("NEWS_WATCH_NO_LLM"):
        return {}
    try:
        _digest_module().enrich_cached(rows)
    except Exception as exc:  # noqa: BLE001 — alerta nunca depende do LLM
        log(f"WARN enriquecimento: {type(exc).__name__}: {exc}")
        return {}
    return {(r["source"], r["key"]): r for r in rows if r.get("titulo_pt")}


def select_alerts(state: dict, alert: list[Item], enrich: dict) -> list[Item]:
    """Fontes principais sempre avisam; sites de notícia só com importância alta,
    e nunca repetindo uma história já avisada nas últimas 48h."""
    core = [i for i in alert if not sources.is_high_volume(i.source)]
    news = [i for i in alert if sources.is_high_volume(i.source)
            and ((enrich.get((i.source, i.key)) or {}).get("importancia") or 0) >= NEWS_ALERT_MIN_IMPORTANCE]
    if not news:
        remember_alerts(state, core, enrich)
        return core
    digest = _digest_module()
    as_row = lambda i: enrich.get((i.source, i.key)) or asdict(i)
    cutoff = now_utc() - ALERT_MEMORY
    memory = [m for m in state.get("recent_alerts", []) if datetime.fromisoformat(m["ts"]) >= cutoff]
    seen_tokens = [set(m["tokens"]) for m in memory] + [digest._tokens(as_row(i)) for i in core]
    picked = []
    news.sort(key=lambda i: (enrich.get((i.source, i.key)) or {}).get("importancia") or 0, reverse=True)
    day_ago = now_utc() - timedelta(hours=24)
    budget = MAX_GATED_PER_DAY - sum(1 for m in memory if m.get("gated") and datetime.fromisoformat(m["ts"]) >= day_ago)
    for i in news:
        if len(picked) >= budget:
            break
        toks = digest._tokens(as_row(i))
        if any(toks and s and len(toks & s) / min(len(toks), len(s)) >= digest.DUP_THRESHOLD for s in seen_tokens):
            continue
        seen_tokens.append(toks)
        picked.append(i)
    chosen = core + picked
    remember_alerts(state, chosen, enrich)
    return chosen


def remember_alerts(state: dict, items: list[Item], enrich: dict) -> None:
    cutoff = now_utc() - ALERT_MEMORY
    memory = [m for m in state.get("recent_alerts", []) if datetime.fromisoformat(m["ts"]) >= cutoff]
    if items:
        try:
            digest = _digest_module()
            ts = now_utc().isoformat(timespec="seconds")
            for i in items:
                memory.append({"ts": ts, "gated": sources.is_high_volume(i.source),
                               "tokens": sorted(digest._tokens(enrich.get((i.source, i.key)) or asdict(i)))})
        except Exception as exc:  # noqa: BLE001
            log(f"WARN memória de alertas: {type(exc).__name__}: {exc}")
    state["recent_alerts"] = memory[-500:]


def format_message(items: list[Item], enrich: dict | None = None) -> str:
    enrich = enrich or {}
    hf: dict[str, list[Item]] = {}
    others: list[Item] = []
    for i in items:
        is_hf = i.source.startswith(sources.HUGGING_FACE)
        (hf.setdefault(i.source.removeprefix(sources.HUGGING_FACE), []) if is_hf else others).append(i)
    others.sort(key=lambda i: i.published or "", reverse=True)
    shown, rest = others[:MAX_ITEMS_PER_MESSAGE], others[MAX_ITEMS_PER_MESSAGE:]
    lines = [f"🤖 *Novidades de IA/software* ({len(items)})", ""]
    for i in shown:
        e = enrich.get((i.source, i.key)) or {}
        icon = "🆕 " if i.source == sources.OPENROUTER else "🔥 " if (e.get("importancia") or 0) >= 5 else ""
        extra = f" ({i.extra})" if i.extra else ""
        lines.append(f"{icon}*{i.label}*{extra} — {e.get('titulo_pt') or i.title}")
        if e.get("resumo"):
            lines.append(f"_{e['resumo']}_")
        lines.append(i.url)
        lines.append("")
    for org, models in hf.items():
        names = ", ".join(m.title for m in models[:5]) + (f" (+{len(models) - 5})" if len(models) > 5 else "")
        lines.append(f"🤗 *Hugging Face · {org}* — modelo(s) novo(s): {names}")
        lines.append(models[0].url if len(models) == 1 else f"https://huggingface.co/{org}")
        lines.append("")
    if rest:
        lines.append(f"+{len(rest)} outro(s) — veja no Radar IA ou no digest de amanhã.")
    return "\n".join(lines).rstrip()


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--dry-run", action="store_true",
                    help="não grava estado; mostra o que seria enviado")
    args = ap.parse_args()

    STATE_DIR.mkdir(parents=True, exist_ok=True)
    lock = LOCK_FILE.open("w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        print("NO_REPLY")       # outra execução em andamento
        return 0

    started = time.monotonic()
    state = load_state()
    study_feeds = due_study_feeds(state)
    results, failed = collect(study_feeds)
    if not results:
        print(f"ai_news_watch: todas as {len(failed)} fontes falharam; ver {LOG_FILE}",
              file=sys.stderr)
        return 1

    alert, quiet = update_state(state, results)
    study = pick_study(alert + quiet)
    alert = [i for i in alert if not sources.is_study(i.source)]
    quiet = [i for i in quiet if not sources.is_study(i.source)]
    checked_at = now_utc().isoformat(timespec="seconds")
    state.setdefault("study_checked", {}).update(
        {src: checked_at for src in results if sources.is_study(src)})

    if args.dry_run:
        os.environ["NEWS_WATCH_NO_LLM"] = "1"
        to_send = select_alerts(state, alert, {})
        print(format_message(to_send) if to_send else "NO_REPLY")
        print(f"\n[dry-run] fontes ok={len(results)} falhas={failed} "
              f"alertas={len(alert)} silenciosos={len(quiet)} estudo={len(study)} "
              f"({time.monotonic() - started:.1f}s)", file=sys.stderr)
        return 0

    cutoff = now_utc() - DIGEST_WINDOW
    quiet_recent = [i for i in quiet if i.published_dt() and i.published_dt() >= cutoff]
    append_history(alert + quiet_recent + study)
    write_digest_file(recent_for_digest(prune_history(load_history())))
    enrich = enrich_items(alert)
    to_send = select_alerts(state, alert, enrich)
    atomic_write(STATE_FILE, json.dumps(state, ensure_ascii=False, indent=1))
    log(f"INFO ok={len(results)} failed={len(failed)} alert={len(alert)} sent={len(to_send)} "
        f"quiet={len(quiet)} study={len(study)} {time.monotonic() - started:.1f}s")

    print(format_message(to_send, enrich) if to_send else "NO_REPLY")
    return 0


if __name__ == "__main__":
    sys.exit(main())
