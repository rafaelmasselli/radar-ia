"""Tests for ai_news_digest.py. Run from the repo root: python3 -m unittest discover -s server/tests"""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import ai_news_digest as digest


def row(title: str, source: str = "news:a", label: str = "The Verge", **extra) -> dict:
    return {"source": source, "key": title, "label": label, "title": title, "url": f"https://example.com/{title}",
            "seen_at": "2026-12-13T12:00:00+00:00", **extra}


def release(repo: str, tag: str, published: str) -> dict:
    return row(tag, f"gh:{repo}", published=published, url=f"https://github.com/{repo}/releases/tag/{tag}")


class ClassificationTest(unittest.TestCase):
    def test_fallback_category(self) -> None:
        self.assertEqual(digest.fallback_category(row("Critical vulnerability in OpenAI SDK")), "seguranca")
        self.assertEqual(digest.fallback_category(row("Our plans", label="Anthropic")), "ia")
        self.assertEqual(digest.fallback_category(row("Claude gets faster")), "ia")
        self.assertEqual(digest.fallback_category(row("Postgres 19 is out")), "software")

    def test_prescore_uses_points_or_the_source_weight(self) -> None:
        self.assertEqual(digest.prescore(row("x", "hn", "Hacker News", extra="512 pts")), 512)
        self.assertEqual(digest.prescore(row("x", label="Anthropic")), 400)
        self.assertEqual(digest.prescore(row("x")), 100)


class LocalModelTest(unittest.TestCase):
    def test_pages_are_not_downloaded_while_ollama_is_down(self) -> None:
        with (tempfile.TemporaryDirectory() as folder, mock.patch.object(digest, "DB_FILE", Path(folder) / "radar.db"),
              mock.patch.object(digest, "gpu_ok", return_value=True), mock.patch.object(digest, "log"),
              mock.patch.object(digest.urllib.request, "urlopen", side_effect=OSError("refused")),
              mock.patch.object(digest, "add_descriptions") as download):
            self.assertFalse(digest.enrich_cached([row("x")]))
        download.assert_not_called()

    def test_feed_summary_replaces_a_missing_page_description(self) -> None:
        articles = [row("a", summary="From the feed"), row("b", summary="From the feed"), row("c")]
        with mock.patch.object(digest, "fetch_description", side_effect=["From the page", "", ""]):
            digest.add_descriptions(articles)
        self.assertEqual([r["descricao"] for r in articles], ["From the page", "From the feed", ""])


class MessageTest(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        patcher = mock.patch.object(digest, "DB_FILE", Path(folder.name) / "radar.db")
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_release_line_keeps_the_latest_of_each_repo(self) -> None:
        releases = [release("ollama/ollama", "v1.0.0", "2026-12-12"), release("ollama/ollama", "v1.1.0", "2026-12-13"),
                    release("someone/tool", "v2", "2026-12-13")]
        self.assertEqual(digest.release_line(releases), "Ollama v1.1.0 · someone/tool v2")

    def test_highlights_sections_and_low_importance(self) -> None:
        digest_db = digest.db_connect()
        digest.stories.ensure_schema(digest_db)
        digest_db.close()
        rows = [row(f"top{n}", importancia=5, categoria="ia") for n in range(3)]
        rows += [row("breach", importancia=3, categoria="seguranca"), row("ad", importancia=1, categoria="software")]
        text = digest.build_message(rows, [], True)
        highlights, sections = text.split("🔒 *Segurança*")
        self.assertTrue(all(f"top{n}" in highlights for n in range(3)))
        self.assertIn("• breach", sections)
        self.assertNotIn("ad\n", text + "\n")

    def test_nothing_new(self) -> None:
        self.assertIn("Sem novidades relevantes", digest.build_message([], [], True))


if __name__ == "__main__":
    unittest.main()
