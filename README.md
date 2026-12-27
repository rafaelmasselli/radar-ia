# Radar IA

Real-time AI and software news on a Linux desktop: alerts on WhatsApp, desktop
notifications, and a local reader app with on-demand summaries from a local LLM.

<picture>
  <source media="(prefers-color-scheme: light)" srcset="docs/reader-light.png">
  <img alt="Radar IA reader: news grouped by day, each with a PT-BR summary, source and category" src="docs/reader-dark.png">
</picture>

- **~70 sources** polled every 15 minutes: lab blogs, GitHub releases, Hacker News, Hugging Face,
  OpenRouter and tech news sites.
- **Study view** ("Estudo"): architecture, best practices and engineering case studies from ~40 blogs
  and, under "Vídeos", 12 YouTube channels. Kept apart from the news (no alerts, digest or unread
  badge) and filtered by topic.
- **Local LLM** (Ollama + Gemma on the GPU) for PT-BR titles, summaries and the daily digest.
- **Personal radar**: rates every article 1–5 against a focus you write in plain text.
- **Reader app** with keyboard shortcuts, favorites, unread tracking, and a desktop shell with
  tray icon and unread badge.

## How it fits together

```
                 ┌──────────────────────────── OpenClaw gateway ───────────────────────────┐
                 │  every 15 min: ai_news_watch.py ──► WhatsApp alerts                      │
                 │  daily 08:00:  ai_news_digest.py ──► WhatsApp digest                      │
                 └─────────────────────────────────────────────────────────────────────────┘
                                     │ items.jsonl / state.json
                                     ▼
 radar-ia.service ── radar_app.py (127.0.0.1:18795) ── radar.html (reader UI)
                        │   ├─ radar.db (90-day archive, stars, AI summaries)
                        │   ├─ Ollama (gemma4) for PT-BR titles and summaries, GPU only
                        │   └─ KDE notifications over D-Bus
                        ▼
              electron/ ── "Radar IA" desktop app: window, tray, unread badge, autostart
```

| Path                    | What it is                                                                 |
| ----------------------- | -------------------------------------------------------------------------- |
| `sources.toml`          | Every source polled: edit this file to add or remove one.                   |
| `topics.py`             | Study topics: keyword rules behind the "Estudo" filter.                    |
| `sources.py`            | Loads and validates `sources.toml`; decides how each kind of source is treated. |
| `ai_news_watch.py`      | Polls ~70 sources (lab blogs, GitHub releases, HN, Hugging Face, OpenRouter, news sites) and prints WhatsApp alerts. |
| `ai_news_digest.py`     | Daily digest; owns the shared LLM enrichment cache.                        |
| `radar_app.py`          | Local server: archive, enrichment loop, desktop notifications, JSON API.   |
| `radar_ai.py`           | On-demand article, release and daily summaries.                            |
| `relevance.py`          | Personal radar: rates each article 1–5 against the reader's focus ("Para mim"). |
| `stories.py`            | Same-story grouping: folds one event covered by several outlets into one card. |
| `radar.html`            | Reader UI (vanilla JS), served by `radar_app.py`.                          |
| `openclaw_cli.py`       | Finds the OpenClaw CLI and its job ids (override with `OPENCLAW_NODE_DIR`, `OPENCLAW_ALERT_JOB_ID`, `OPENCLAW_DIGEST_JOB_ID`). |
| `whatsapp_watchdog.py`  | Restarts the gateway when WhatsApp gets stuck, and re-runs a daily digest whose delivery was lost. |
| `reddit-setup.sh`       | Wizard for Reddit API credentials (optional; Reddit is skipped without them). |
| `electron/`             | Desktop shell in TypeScript (see below).                                   |
| `deploy/`               | systemd units, AppArmor profile, menu entry template and `install.sh`.     |

## Install

The repo must live at `~/.openclaw/news-watch` (the systemd units and OpenClaw jobs point there).

```sh
./deploy/install.sh
```

It installs the systemd user units, builds the desktop app into `~/.local/opt/radar-ia`,
and adds the menu entry. On Ubuntu 24.04+ it also prints a one-time `sudo` command that
installs an AppArmor profile, so Electron can keep Chromium's sandbox enabled.

Requirements: Python 3.12+ (3.14 for feeds compressed with zstd), Node.js 24, KDE Plasma (other desktops work without the
notification extras), Ollama with `gemma4:e4b` on an NVIDIA GPU, and the OpenClaw gateway.

Without OpenClaw on the machine, the server polls the sources itself every 15 minutes (no WhatsApp
alerts or digest). Without Ollama, the reader shows the original titles and the feeds' own descriptions.

## Adding a source

Add a line to the right section of `sources.toml`:

```toml
study = [
  { name = "Martin Fowler", url = "https://martinfowler.com/feed.atom" },
]
```

A YouTube channel goes in `videos`, with the channel's "UC…" id instead of a URL:

```toml
videos = [
  { name = "GOTO Conferences", channel = "UCs_tLP3AiwYKwdUHpltJPuA" },
]
```

In `study` and `videos`, the optional `topic` is the fallback for articles whose title and description match no
keyword in `topics.py`.

The section decides the treatment: `labs` always alert, `news` and `reddit` alert only when very
important, `study` goes to the "Estudo" view and `videos` to "Vídeos". A misspelled field fails the tests instead of being ignored.

## Personal radar ("Para mim")

The reader's **Para mim** view lists the articles the local model rated 4 or 5 for the
reader's focus, each with a one-line reason. The focus is plain text, edited in the view
("Ajustar foco") and stored in `radar.db`; the default targets an AI engineer who wants new
tools, practical LLM techniques, models and applied ML research.

- **Analisar** rates every article of the selected period that has no rating for the current
  focus (batches of 12, about 5 s each on the GPU).
- The server loop rates new arrivals from the last two days by itself, one batch per minute.
- Ratings are keyed by a hash of the focus text: editing it makes them stale, and saving the
  form starts a new analysis. Releases are not rated (they have their own view).

## Same-story grouping

One launch shows up under a dozen headlines, so the reader and the digest fold them into one
card ("também em …"), headed by the best-ranked article:

1. **Candidates:** articles seen within 36 h whose tokens overlap, weighted by rarity (a shared
   model name counts far more than a shared "OpenAI"); accents are folded and model names stay
   whole (`GPT-6.3` → `gpt6.3`).
2. **Verdicts:** the local model answers "same event or not" per candidate pair; verdicts are
   stored in `radar.db`, so each pair is asked once. The server loop checks new pairs every minute.

Same-event pairs join transitively. Until a pair has a verdict, only near-identical articles
(syndicated copies) are grouped.

## Tests

```sh
python3 -m unittest discover -s tests   # unit tests (standard library only)
ruff check                              # lint
```

GitHub Actions runs both on every pull request, plus `npm run check` for the desktop app.

## Desktop app (`electron/`)

A thin shell over the local server; the server stays the single source of truth.

```
src/
  main.ts            composition root: builds the object graph, wires Electron events
  config.ts          immutable app configuration
  core/              pure logic, no Electron imports
    ports.ts         interfaces: RadarBackend, ServiceManager, Autostart, WindowStateStore, UnreadSink
    navigation.ts    which URLs stay in the window, which open in the browser
    unread.ts        unread count parsing and fan-out to every sink
    cli.ts           command-line options
  infra/             concrete adapters behind the ports
  ui/                Electron-facing classes: RadarApp, MainWindow, TrayController, AppBadge
  selftest.ts        offscreen end-to-end check
```

Design rules: UI classes depend on the interfaces in `core/ports.ts`, never on `infra/`;
every external effect (HTTP, systemd, filesystem, clock) is injected, so the logic is unit
tested without Electron; user-facing copy lives only in `ui/strings.ts` (pt-BR, matching
the reader UI).

```sh
cd electron
npm ci
npm run check      # prettier + eslint (strict, type-checked) + unit tests
npm start          # run from source
npm run selftest   # offscreen check: loads the Radar, screenshots it, verifies link routing
npm run dist       # check + build into dist/linux-unpacked
```

Links from news cards always open in the default browser; the window never navigates away
from the local server, and the page gets no Electron or Node.js access (context isolation,
sandbox, all permission requests denied).

## License

[MIT](LICENSE)
