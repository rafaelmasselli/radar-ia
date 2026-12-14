#!/usr/bin/env python3
"""ai_news_digest — digest diário das novidades de IA/software para WhatsApp.

Feito para rodar como job `--command` do OpenClaw. Lê o histórico gravado por
ai_news_watch.py (items.jsonl), e:

  1. separa releases do GitHub (viram uma linha só, sem LLM);
  2. busca a descrição (og:description) de cada artigo, para o resumo não
     depender só da manchete;
  3. pede ao LLM, em JSON com schema fixo, só o texto: título em PT-BR,
     resumo de 1 frase, categoria e importância (1–5);
  4. monta a mensagem de forma determinística (destaques + seções).

Se o LLM falhar, a mensagem sai do mesmo jeito, só sem os resumos.

Backend do LLM (variáveis de ambiente):
  NEWS_DIGEST_BACKEND = ollama (padrão) | openrouter
  NEWS_DIGEST_MODEL   = gemma4:e4b (ollama) | anthropic/claude-haiku-5.5 (openrouter)
  OPENROUTER_API_KEY  = chave (ou arquivo ~/.openclaw/news-watch/openrouter.key)

Uso:
  ai_news_digest.py            # imprime o digest (stdout)
  ai_news_digest.py --no-llm   # só a parte determinística (teste rápido)
"""

from __future__ import annotations

import argparse
import concurrent.futures as cf
import html
import importlib.util
import json
import os
import re
import sqlite3
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent

# Reaproveita caminhos e helpers do watcher (import explícito: roda com -I).
_spec = importlib.util.spec_from_file_location("ai_news_watch", HERE / "ai_news_watch.py")
watch = importlib.util.module_from_spec(_spec)
sys.modules["ai_news_watch"] = watch      # dataclasses exige o módulo registrado
_spec.loader.exec_module(watch)

# Same-story grouping shared with the reader (verdicts cached in radar.db).
_stories_spec = importlib.util.spec_from_file_location("stories", HERE / "stories.py")
stories = importlib.util.module_from_spec(_stories_spec)
sys.modules["stories"] = stories
_stories_spec.loader.exec_module(stories)

# ---------------------------------------------------------------------------
# Ajustes
# ---------------------------------------------------------------------------

MAX_HIGHLIGHTS = 5
MIN_HIGHLIGHTS = 3
LINKS_IN_SECTIONS = False     # True = link também nos itens fora dos destaques
SECTION_MAX = 8               # notícias por seção; o resto fica no Radar IA
META_FETCH_TIMEOUT = 8
META_MAX_BYTES = 400_000
LLM_TIMEOUT = 600             # CPU é lento; com GPU leva segundos
ENRICH_BATCH = 15            # itens por chamada ao LLM
MAX_ATTEMPTS = 3             # item que o LLM ignora 3x fica só com o título original
DB_FILE = HERE / "radar.db"  # cache de resumos (compartilhado com o Radar IA)

BACKEND = os.environ.get("NEWS_DIGEST_BACKEND", "ollama")
MODEL = os.environ.get(
    "NEWS_DIGEST_MODEL",
    "anthropic/claude-haiku-5.5" if BACKEND == "openrouter" else "gemma4:e4b",
)
OLLAMA_URL = os.environ.get("OLLAMA_URL", "http://127.0.0.1:11434")

RELEASE_NAMES = {
    "anthropics/claude-code": "Claude Code",
    "openclaw/openclaw": "OpenClaw",
    "ollama/ollama": "Ollama",
    "vllm-project/vllm": "vLLM",
    "dbt-labs/dbt-core": "dbt-core",
    "anomalyco/opencode": "opencode",
    "QwenLM/qwen-code": "Qwen Code",
}

# Peso da fonte no desempate (HN usa os pontos).
SOURCE_WEIGHT = {
    "Anthropic": 400, "OpenAI": 300, "Google DeepMind": 300, "Meta AI": 300,
    "Mistral": 300, "Google AI": 200, "Hugging Face": 80,
}

SECTIONS = [("ia", "🤖", "IA"), ("seguranca", "🔒", "Segurança"), ("software", "💻", "Software")]
SECURITY_RE = re.compile(
    r"\b(security|vulnerab\w*|CVE|exploit|breach|unauthori[sz]ed|attack\w*|malware|"
    r"RCE|flaw|leak\w*|NSA|encryption|cryptograph\w*)\b", re.IGNORECASE)

WEEKDAYS = ["seg", "ter", "qua", "qui", "sex", "sáb", "dom"]

SYSTEM_PROMPT = """Você é o editor de um boletim diário de IA e software, escrito em português do Brasil, para um desenvolvedor brasileiro que trabalha com dados e IA.

Para CADA item recebido, devolva:
- id: o mesmo id recebido.
- titulo: manchete em português do Brasil, natural e curta (até 80 caracteres). Mantenha nomes de empresas, produtos e modelos como estão (ex.: "Claude Mythos 5", "HCP Terraform"). Não traduza literalmente expressões idiomáticas: traduza o sentido.
- resumo: UMA frase (até 150 caracteres) dizendo o que aconteceu e por que importa. Use SOMENTE o título e a descrição recebidos. Se a descrição estiver vazia, não invente detalhes: só explique o título com outras palavras.
- categoria: "ia", "seguranca" ou "software".
- importancia, de 1 a 5:
  5 = lançamento de modelo ou produto relevante de um grande lab; incidente de segurança grave; regulação que afeta IA ou software
  4 = notícia de IA/dev com repercussão (ex.: 300+ pontos no Hacker News); pesquisa ou benchmark notável
  3 = interessante, mas de nicho
  2 = marketing, parceria corporativa ou caso de cliente
  1 = irrelevante para quem trabalha com IA e software

Responda apenas com o JSON pedido."""

RESPONSE_SCHEMA = {
    "type": "object",
    "properties": {
        "itens": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "id": {"type": "integer"},
                    "titulo": {"type": "string"},
                    "resumo": {"type": "string"},
                    "categoria": {"type": "string", "enum": ["ia", "seguranca", "software"]},
                    "importancia": {"type": "integer", "minimum": 1, "maximum": 5},
                },
                "required": ["id", "titulo", "resumo", "categoria", "importancia"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["itens"],
    "additionalProperties": False,
}


def log(msg: str) -> None:
    watch.log(f"digest {msg}")


# ---------------------------------------------------------------------------
# Coleta do histórico
# ---------------------------------------------------------------------------

def load_recent() -> tuple[list[dict], list[dict]]:
    """Retorna (artigos, releases) das últimas 24h, sem duplicatas."""
    rows = watch.recent_for_digest(watch.load_history())
    articles = [r for r in rows if not r["source"].startswith("gh:")]
    releases = [r for r in rows if r["source"].startswith("gh:")]
    return articles, releases


def prescore(r: dict) -> int:
    if r["source"] == "hn":
        m = re.match(r"(\d+)", r.get("extra") or "")
        return int(m.group(1)) if m else 0
    return SOURCE_WEIGHT.get(r["label"], 100)


def release_line(releases: list[dict]) -> str:
    latest: dict[str, dict] = {}
    for r in releases:
        repo = r["source"][3:]
        cur = latest.get(repo)
        if cur is None or (r.get("published") or "") > (cur.get("published") or ""):
            latest[repo] = r
    parts = []
    for repo, r in sorted(latest.items(), key=lambda kv: RELEASE_NAMES.get(kv[0], kv[0]).lower()):
        tag = urllib.parse.unquote(r["url"].rsplit("/", 1)[-1])
        parts.append(f"{RELEASE_NAMES.get(repo, repo)} {tag}")
    return " · ".join(parts)


# ---------------------------------------------------------------------------
# Descrição dos artigos (og:description)
# ---------------------------------------------------------------------------

META_RES = [
    re.compile(r'<meta[^>]+(?:property|name)=["\'](?:og:description|description|twitter:description)["\'][^>]*content=["\']([^"\']+)', re.I),
    re.compile(r'<meta[^>]+content=["\']([^"\']+)["\'][^>]*(?:property|name)=["\'](?:og:description|description|twitter:description)["\']', re.I),
]


def fetch_description(url: str) -> str:
    if not url.startswith("http") or url.lower().endswith(".pdf"):
        return ""
    try:
        req = urllib.request.Request(url, headers={"User-Agent": watch.USER_AGENT, "Accept": "text/html"})
        with urllib.request.urlopen(req, timeout=META_FETCH_TIMEOUT) as resp:
            if "html" not in (resp.headers.get("Content-Type") or ""):
                return ""
            raw = resp.read(META_MAX_BYTES)
        text = raw.decode("utf-8", "replace")
        for rx in META_RES:
            m = rx.search(text)
            if m:
                return watch.clean(html.unescape(m.group(1)))[:300]
    except Exception:  # noqa: BLE001 — descrição é opcional
        pass
    return ""


def add_descriptions(articles: list[dict]) -> None:
    with cf.ThreadPoolExecutor(max_workers=8) as pool:
        for r, desc in zip(articles, pool.map(lambda r: fetch_description(r["url"]), articles)):
            r["descricao"] = desc


# ---------------------------------------------------------------------------
# LLM
# ---------------------------------------------------------------------------

def http_json(url: str, payload: dict, headers: dict | None = None) -> dict:
    req = urllib.request.Request(
        url, data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json", **(headers or {})})
    with urllib.request.urlopen(req, timeout=LLM_TIMEOUT) as resp:
        return json.loads(resp.read())


def call_ollama(user_msg: str) -> str:
    payload = {
        "model": MODEL,
        "messages": [{"role": "system", "content": SYSTEM_PROMPT},
                     {"role": "user", "content": user_msg}],
        "format": RESPONSE_SCHEMA,
        "stream": False,
        "think": False,
        "keep_alive": "5m",
        "options": {"temperature": 0.2, "num_ctx": 8192},
    }
    try:
        return http_json(f"{OLLAMA_URL}/api/chat", payload)["message"]["content"]
    except urllib.error.HTTPError as exc:
        if exc.code == 400:                 # modelo sem suporte a "think"
            payload.pop("think")
            return http_json(f"{OLLAMA_URL}/api/chat", payload)["message"]["content"]
        raise


def openrouter_key() -> str:
    key = os.environ.get("OPENROUTER_API_KEY", "").strip()
    if not key:
        path = HERE / "openrouter.key"
        key = path.read_text().strip() if path.exists() else ""
    if not key:
        raise RuntimeError("OPENROUTER_API_KEY ausente")
    return key


def call_openrouter(user_msg: str) -> str:
    payload = {
        "model": MODEL,
        "messages": [{"role": "system", "content": SYSTEM_PROMPT},
                     {"role": "user", "content": user_msg}],
        "temperature": 0.2,
        "response_format": {"type": "json_schema",
                            "json_schema": {"name": "digest", "strict": True,
                                            "schema": RESPONSE_SCHEMA}},
    }
    data = http_json("https://openrouter.ai/api/v1/chat/completions", payload,
                     {"Authorization": f"Bearer {openrouter_key()}"})
    return data["choices"][0]["message"]["content"]


def enrich_with_llm(articles: list[dict]) -> bool:
    """Preenche titulo_pt/resumo/categoria/importancia. True se o LLM respondeu."""
    items = [{
        "id": i,
        "fonte": r["label"],
        "titulo": r["title"],
        "descricao": r.get("descricao", ""),
        **({"pontos_hn": prescore(r)} if r["source"] == "hn" else {}),
    } for i, r in enumerate(articles)]
    user_msg = "Itens:\n" + json.dumps(items, ensure_ascii=False, indent=1)
    started = time.monotonic()
    try:
        raw = call_openrouter(user_msg) if BACKEND == "openrouter" else call_ollama(user_msg)
        out = json.loads(raw)["itens"]
    except Exception as exc:  # noqa: BLE001 — cai no modo sem LLM
        log(f"WARN llm {BACKEND}/{MODEL}: {type(exc).__name__}: {exc}")
        return False
    got = 0
    for o in out:
        idx = o.get("id")
        if isinstance(idx, int) and 0 <= idx < len(articles):
            r = articles[idx]
            r["titulo_pt"] = watch.clean(o.get("titulo"))[:110]
            r["resumo"] = watch.clean(o.get("resumo"))[:220]
            r["categoria"] = o.get("categoria")
            r["importancia"] = o.get("importancia")
            got += 1
    log(f"INFO llm {BACKEND}/{MODEL}: {got}/{len(articles)} itens em {time.monotonic() - started:.0f}s")
    return got > 0


# ---------------------------------------------------------------------------
# Cache de resumos (SQLite) — evita pedir ao LLM o que já foi resumido
# ---------------------------------------------------------------------------

def item_id(r: dict) -> str:
    return f"{r['source']}|{r['key']}"


def db_connect() -> sqlite3.Connection:
    con = sqlite3.connect(DB_FILE, timeout=30)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("""CREATE TABLE IF NOT EXISTS enrich (
        id TEXT PRIMARY KEY, descricao TEXT, titulo_pt TEXT, resumo TEXT,
        categoria TEXT, importancia INTEGER, attempts INTEGER NOT NULL DEFAULT 0,
        updated_at TEXT)""")
    return con


def gpu_ok() -> bool:
    """Com Ollama, só resume se a GPU estiver de pé: na CPU o PC trava."""
    if BACKEND != "ollama":
        return True
    try:
        return subprocess.run(["nvidia-smi", "-L"], capture_output=True, timeout=15).returncode == 0
    except Exception:  # noqa: BLE001
        return False


def enrich_cached(articles: list[dict]) -> bool:
    """Aplica o cache e chama o LLM só para o que falta. True se algum item tem resumo."""
    if not articles:
        return False
    con = db_connect()
    ids = [item_id(r) for r in articles]
    cached = {row["id"]: row for row in con.execute(
        f"SELECT * FROM enrich WHERE id IN ({','.join('?' * len(ids))})", ids)}
    pending = []
    for r in articles:
        row = cached.get(item_id(r))
        if row and row["titulo_pt"]:
            r.update(descricao=row["descricao"] or "", titulo_pt=row["titulo_pt"],
                     resumo=row["resumo"], categoria=row["categoria"], importancia=row["importancia"])
        elif not row or row["attempts"] < MAX_ATTEMPTS:
            pending.append(r)
    if pending and not gpu_ok():
        log(f"WARN gpu indisponível: {len(pending)} itens ficam sem resumo por enquanto")
        pending = []
    now = datetime.now().astimezone().isoformat(timespec="seconds")
    for i in range(0, len(pending), ENRICH_BATCH):
        chunk = pending[i:i + ENRICH_BATCH]
        add_descriptions(chunk)
        if not enrich_with_llm(chunk):
            break                       # LLM fora do ar: tenta de novo no próximo ciclo
        with con:
            for r in chunk:
                con.execute("""INSERT INTO enrich (id, descricao, titulo_pt, resumo, categoria, importancia, attempts, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, 1, ?)
                    ON CONFLICT(id) DO UPDATE SET descricao=excluded.descricao, titulo_pt=excluded.titulo_pt,
                      resumo=excluded.resumo, categoria=excluded.categoria, importancia=excluded.importancia,
                      attempts=enrich.attempts + 1, updated_at=excluded.updated_at""",
                    (item_id(r), r.get("descricao", ""), r.get("titulo_pt"), r.get("resumo"),
                     r.get("categoria"), r.get("importancia"), now))
    con.close()
    return any(r.get("titulo_pt") for r in articles)


# ---------------------------------------------------------------------------
# Montagem da mensagem
# ---------------------------------------------------------------------------

def fallback_category(r: dict) -> str:
    if SECURITY_RE.search(r["title"]):
        return "seguranca"
    if r["label"] in SOURCE_WEIGHT or watch.HN_AI_RE.search(r["title"]):
        return "ia"
    return "software"


STOPWORDS = set("""para pela pelo pelos pelas com sem como mais menos sobre entre
    seus suas este esta isso essa esse novo nova novos novas agora após ainda
    from with that this your their about into have will what when more than""".split())
# STOPWORDS, DUP_THRESHOLD and _tokens back ai_news_watch.py's memory of stories it already alerted.
DUP_THRESHOLD = 0.55


def _tokens(r: dict) -> set[str]:
    text = " ".join([r.get("titulo_pt") or "", r.get("resumo") or "", r["title"]]).lower()
    return {w for w in re.findall(r"\w+", text) if len(w) >= 4 and w not in STOPWORDS}


def drop_duplicates(ranked: list[dict]) -> list[dict]:
    """Same story from different outlets (e.g. five headlines about one launch): keep the best-ranked one.

    Uses the same-story verdicts the reader's background loop stores in radar.db.
    """
    for r in ranked:
        r.setdefault("id", item_id(r))
    con = db_connect()
    try:
        heads = stories.story_heads(con, ranked)
    finally:
        con.close()
    kept = [r for r in ranked if heads[r["id"]] == r["id"]]
    for r in ranked:
        if heads[r["id"]] != r["id"]:
            log(f"INFO duplicate dropped: {r['title'][:70]}")
    return kept


def build_message(articles: list[dict], releases: list[dict], llm_ok: bool) -> str:
    now = datetime.now()
    lines = [f"📰 *Digest IA & software* · {WEEKDAYS[now.weekday()]} {now:%d/%m}"]

    if not articles and not releases:
        return lines[0] + "\n\nSem novidades relevantes nas últimas 24h."

    for r in articles:
        r.setdefault("categoria", fallback_category(r))
        r.setdefault("importancia", 0)
        if r["categoria"] not in {"ia", "seguranca", "software"}:
            r["categoria"] = fallback_category(r)

    ranked = drop_duplicates(
        sorted(articles, key=lambda r: (r["importancia"] or 0, prescore(r)), reverse=True))
    highlights = [r for r in ranked if (r["importancia"] or 0) >= 4][:MAX_HIGHLIGHTS]
    for r in ranked:                         # completa até o mínimo pelo prescore
        if len(highlights) >= MIN_HIGHLIGHTS:
            break
        if r not in highlights:
            highlights.append(r)

    if highlights:
        lines += ["", "🔥 *Destaques*"]
        for n, r in enumerate(highlights, 1):
            lines += ["", f"*{n}. {r.get('titulo_pt') or r['title']}*"]
            if r.get("resumo"):
                lines.append(r["resumo"])
            lines.append(r["url"])

    rest = [r for r in ranked if r not in highlights and (r["importancia"] or 3) >= 2]
    hidden = 0
    for key, emoji, name in SECTIONS:
        sec = [r for r in rest if r["categoria"] == key]
        if not sec:
            continue
        hidden += max(0, len(sec) - SECTION_MAX)
        sec = sec[:SECTION_MAX]
        lines += ["", f"{emoji} *{name}*"]
        for r in sec:
            pts = f" _({r['extra'].replace(' pts', ' pts HN')})_" if r.get("extra") else ""
            lines.append(f"• {r.get('titulo_pt') or r['title']}{pts}")
            if LINKS_IN_SECTIONS:
                lines.append(f"  {r['url']}")

    if releases:
        lines += ["", f"📦 *Releases:* {release_line(releases)}"]
    if hidden:
        lines += ["", f"_+{hidden} notícias de menor destaque no Radar IA_"]

    if not llm_ok and articles:
        lines += ["", "_(resumos indisponíveis hoje: o modelo não respondeu)_"]
    return "\n".join(lines)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--no-llm", action="store_true", help="não chama o LLM")
    args = ap.parse_args()

    articles, releases = load_recent()
    llm_ok = False
    if articles and not args.no_llm:
        llm_ok = enrich_cached(articles)
    print(build_message(articles, releases, llm_ok or args.no_llm))
    return 0


if __name__ == "__main__":
    sys.exit(main())
