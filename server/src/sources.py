"""What Radar IA polls (sources.toml) and how each kind of source is treated.

Every item carries a source id made of a kind prefix plus a detail ("gh:ollama/ollama",
"news:https://…"). This is the only Python module that knows those prefixes.
"""

from __future__ import annotations

import tomllib
from dataclasses import dataclass
from pathlib import Path

LAB = "feed:"
NEWS = "news:"
STUDY = "study:"
GITHUB = "gh:"
HUGGING_FACE = "hf:"
REDDIT = "reddit:"
HACKER_NEWS = "hn"
OPENROUTER = "openrouter"
YOUTUBE_FEED = "https://www.youtube.com/feeds/videos.xml?channel_id="

DEFAULT_WEIGHT = 100


@dataclass(frozen=True)
class Feed:
    name: str
    url: str
    weight: int | None = None
    topic_filter: bool = False
    topic: str | None = None   # study only: fallback topic, one of topics.LABELS


@dataclass(frozen=True)
class Channel:
    """A YouTube channel: study material that is a video."""
    name: str
    channel: str   # the "UC…" id, not the @handle
    topic: str | None = None

    @property
    def url(self) -> str:
        return f"{YOUTUBE_FEED}{self.channel}"


@dataclass(frozen=True)
class Repo:
    repo: str
    name: str
    tags: str | None = None


@dataclass(frozen=True)
class Organization:
    org: str
    min_likes: int = 0


@dataclass(frozen=True)
class Subreddit:
    sub: str
    min_score: int


@dataclass(frozen=True)
class Catalog:
    labs: tuple[Feed, ...]
    news: tuple[Feed, ...]
    study: tuple[Feed, ...]
    videos: tuple[Channel, ...]
    github: tuple[Repo, ...]
    hugging_face: tuple[Organization, ...]
    reddit: tuple[Subreddit, ...]

    @property
    def study_feeds(self) -> tuple[Feed | Channel, ...]:
        return self.study + self.videos


ENTRY_TYPES = {"labs": Feed, "news": Feed, "study": Feed, "videos": Channel, "github": Repo,
               "hugging_face": Organization, "reddit": Subreddit}


def load_catalog(text: str) -> Catalog:
    """Parse sources.toml. A misspelled section or field raises instead of silently dropping a source."""
    data = tomllib.loads(text)
    if unknown := data.keys() - ENTRY_TYPES.keys():
        raise ValueError(f"sources.toml: unknown section {', '.join(sorted(unknown))}")
    sections = {}
    for section, entry_type in ENTRY_TYPES.items():
        try:
            sections[section] = tuple(entry_type(**entry) for entry in data.get(section, []))
        except TypeError as exc:
            raise ValueError(f"sources.toml: invalid entry in {section}: {exc}") from exc
    return Catalog(**sections)


CATALOG = load_catalog((Path(__file__).resolve().parent.parent / "sources.toml").read_text(encoding="utf-8"))
REPO_NAMES = {r.repo: r.name for r in CATALOG.github}
STUDY_TOPICS = {f"{STUDY}{f.url}": f.topic for f in CATALOG.study_feeds}
LAB_WEIGHTS = {f.name: f.weight for f in CATALOG.labs if f.weight is not None}


# ---------------------------------------------------------------------------
# Kinds
# ---------------------------------------------------------------------------

def is_release(source: str) -> bool:
    return source.startswith(GITHUB)


def is_study(source: str) -> bool:
    """Study material has its own view and is kept out of every news feature."""
    return source.startswith(STUDY)


def is_video(source: str) -> bool:
    return source.startswith(f"{STUDY}{YOUTUBE_FEED}")


def is_launch(source: str) -> bool:
    """A new model, from OpenRouter or Hugging Face."""
    return source == OPENROUTER or source.startswith(HUGGING_FACE)


def is_high_volume(source: str) -> bool:
    """Publishes a lot: only top-importance items may interrupt the reader."""
    return source.startswith((NEWS, REDDIT))


def kind(source: str) -> str:
    """How the reader shows an item: "release", "study" or "article"."""
    if is_release(source):
        return "release"
    return "study" if is_study(source) else "article"


def repo_name(repo: str) -> str:
    return REPO_NAMES.get(repo, repo)
