"""Tests for sources.py and sources.toml. Run from the repo root: python3 -m unittest discover -s server/tests"""

from __future__ import annotations

import re
import sys
import unittest
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import sources
import topics


class CatalogFileTest(unittest.TestCase):
    """Guards the file people edit by hand."""

    def test_every_section_has_sources(self) -> None:
        for section in sources.ENTRY_TYPES:
            self.assertTrue(getattr(sources.CATALOG, section), section)

    def test_feeds_are_unique_and_use_https(self) -> None:
        for section in ("labs", "news", "study", "videos"):
            feeds = getattr(sources.CATALOG, section)
            for field in ("name", "url"):
                repeated = [v for v, n in Counter(getattr(f, field) for f in feeds).items() if n > 1]
                self.assertEqual(repeated, [], section)
            self.assertEqual([f.name for f in feeds if not f.url.startswith("https://")], [])

    def test_study_topics_exist(self) -> None:
        self.assertEqual([f.name for f in sources.CATALOG.study_feeds if f.topic and f.topic not in topics.LABELS], [])

    def test_channels_use_the_id_not_the_handle(self) -> None:
        self.assertEqual([c.name for c in sources.CATALOG.videos if not re.fullmatch(r"UC[\w-]{22}", c.channel)], [])

    def test_tag_filters_compile(self) -> None:
        for repo in sources.CATALOG.github:
            re.compile(repo.tags or "")


class LoadCatalogTest(unittest.TestCase):
    def test_missing_sections_are_empty(self) -> None:
        catalog = sources.load_catalog('news = [{ name = "A", url = "https://a.com" }]')
        self.assertEqual(catalog.news, (sources.Feed("A", "https://a.com"),))
        self.assertEqual(catalog.study, ())

    def test_typos_are_errors(self) -> None:
        for text in ('newz = []', 'news = [{ name = "A", link = "https://a.com" }]', 'news = [{ name = "A" }]'):
            with self.assertRaisesRegex(ValueError, "sources.toml"):
                sources.load_catalog(text)


class KindTest(unittest.TestCase):
    def test_treatment_of_each_source(self) -> None:
        expected = {   # source: (kind, launch, high volume)
            "feed:https://a.com": ("article", False, False),
            "news:https://a.com": ("article", False, True),
            "reddit:OpenAI": ("article", False, True),
            "study:https://a.com": ("study", False, False),
            "gh:ollama/ollama": ("release", False, False),
            "hf:Qwen": ("article", True, False),
            "openrouter": ("article", True, False),
            "hn": ("article", False, False),
        }
        for source, treatment in expected.items():
            self.assertEqual((sources.kind(source), sources.is_launch(source), sources.is_high_volume(source)),
                             treatment, source)

    def test_only_youtube_study_feeds_are_videos(self) -> None:
        self.assertTrue(all(sources.is_video(sources.STUDY + c.url) for c in sources.CATALOG.videos))
        self.assertFalse(any(sources.is_video(sources.STUDY + f.url) for f in sources.CATALOG.study))

    def test_repo_name_falls_back_to_the_repo(self) -> None:
        self.assertEqual(sources.repo_name("ollama/ollama"), "Ollama")
        self.assertEqual(sources.repo_name("someone/tool"), "someone/tool")


if __name__ == "__main__":
    unittest.main()
