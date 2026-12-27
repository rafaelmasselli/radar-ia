"""Tests for ai_news_watch.py. Run from the repo root: python3 -m unittest discover -s server/tests"""

from __future__ import annotations

import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import ai_news_watch as watch
import sources

NOW = datetime(2026, 12, 13, 12, 0, tzinfo=timezone.utc)

RSS = b"""<rss><channel>
  <item><title> Model  X
    launched </title><link>https://example.com/x</link><guid>x-1</guid>
    <pubDate>Sun, 13 Dec 2026 08:00:00 -0300</pubDate></item>
  <item><title>No guid</title><link>https://example.com/y</link></item>
  <item><title></title><link>https://example.com/untitled</link></item>
</channel></rss>"""

ATOM = b"""<feed xmlns="http://www.w3.org/2005/Atom"><entry>
  <title>Post</title><id>tag:1</id>
  <link rel="self" href="https://example.com/self"/>
  <link rel="alternate" href="https://example.com/post"/>
  <updated>2026-12-13T10:00:00Z</updated></entry></feed>"""


def atom(*entries: tuple[str, str]) -> bytes:
    body = "".join(f'<entry><title>{title}</title><id>{url}</id><link href="{url}"/></entry>' for title, url in entries)
    return f'<feed xmlns="http://www.w3.org/2005/Atom">{body}</feed>'.encode()


def item(key: str, source: str = "feed:a", title: str | None = None, **age) -> watch.Item:
    published = (NOW - timedelta(**age)).isoformat(timespec="seconds") if age else None
    return watch.Item(source, "Label", key, title or f"title {key}", f"https://example.com/{key}", published)


def rated(items: list[watch.Item], score: int) -> dict:
    return {(i.source, i.key): {**watch.asdict(i), "importancia": score} for i in items}


class WatchTest(unittest.TestCase):
    """Freezes the clock and keeps the log out of the real state folder."""

    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        for name, value in {"now_utc": lambda: NOW, "STATE_DIR": Path(folder.name),
                            "LOG_FILE": Path(folder.name) / "test.log"}.items():
            patcher = mock.patch.object(watch, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def fetch(self, body: bytes, fetcher, *args) -> list[str]:
        with mock.patch.object(watch, "http_get", return_value=body):
            return [i.title for i in fetcher(*args)]


class ParseFeedTest(WatchTest):
    def test_rss(self) -> None:
        first, second = watch.parse_feed("feed:a", "A", RSS)
        self.assertEqual((first.title, first.key, first.published),
                         ("Model X launched", "x-1", "2026-12-13T11:00:00+00:00"))
        self.assertEqual((second.key, second.published), ("https://example.com/y", None))

    def test_atom_prefers_the_alternate_link_and_falls_back_to_updated(self) -> None:
        [post] = watch.parse_feed("feed:a", "A", ATOM)
        self.assertEqual((post.key, post.url, post.published),
                         ("tag:1", "https://example.com/post", "2026-12-13T10:00:00+00:00"))

    def test_unreadable_date(self) -> None:
        self.assertIsNone(watch.parse_date("yesterday"))
        self.assertIsNone(watch.parse_date(None))


class FeedSummaryTest(WatchTest):
    def summary(self, description: str, title: str = "Title") -> str:
        body = f"<rss><item><title>{title}</title><link>https://e.com</link>{description}</item></rss>".encode()
        [parsed] = watch.parse_feed("news:a", "A", body)
        return parsed.summary

    def test_html_becomes_plain_text(self) -> None:
        self.assertEqual(self.summary("<description><![CDATA[<style>p{}</style><p>Caching &amp; queues,</p> <b>explained</b>"
                                      " simply]]></description>"), "Caching & queues, explained simply")

    def test_long_text_is_cut_at_a_word(self) -> None:
        text = self.summary(f"<description>{'word ' * 200}</description>")
        self.assertLessEqual(len(text), watch.SUMMARY_CHARS + 1)
        self.assertTrue(text.endswith("word…"))

    def test_noise_is_dropped(self) -> None:
        title = "A title long enough to be a summary"
        self.assertEqual(self.summary("<description>Comments</description>"), "")
        self.assertEqual(self.summary(f"<description>{title}</description>", title), "")
        self.assertEqual(self.summary("<description>A useful description here. The post X appeared first on Y.</description>"),
                         "A useful description here.")

    def test_full_content_is_the_fallback(self) -> None:
        content = "{http://purl.org/rss/1.0/modules/content/}encoded"
        node = watch.ET.Element("item")
        watch.ET.SubElement(node, "description").text = " "
        watch.ET.SubElement(node, content).text = "<p>The whole article text</p>"
        self.assertEqual(watch.feed_summary(node, "Title"), "The whole article text")


class FetchFilterTest(WatchTest):
    def test_github_skips_prereleases_and_unwanted_tags(self) -> None:
        repo = sources.Repo("QwenLM/qwen-code", "Qwen Code", tags=r"^v\d+\.\d+\.\d+$")
        base = "https://github.com/QwenLM/qwen-code/releases/tag/"
        body = atom(("v1.2.3", base + "v1.2.3"), ("v1.3.0-rc1", base + "v1.3.0-rc1"), ("sdk", base + "sdk-v1.0.0"))
        self.assertEqual(self.fetch(body, watch.fetch_github, repo), ["v1.2.3"])

    def test_news_skips_shopping_deals(self) -> None:
        body = atom(("Notebook com 30% OFF", "https://e.com/1"), ("OpenAI launches a model", "https://e.com/2"))
        self.assertEqual(self.fetch(body, watch.fetch_news, sources.Feed("Tecnoblog", "https://e.com/feed")),
                         ["OpenAI launches a model"])

    def test_broad_feeds_keep_only_ai_and_software(self) -> None:
        body = atom(("A new restaurant opens", "https://e.com/1"), ("OpenAI launches a model", "https://e.com/2"))
        broad = sources.Feed("Techmeme", "https://e.com/feed", topic_filter=True)
        self.assertEqual(self.fetch(body, watch.fetch_news, broad), ["OpenAI launches a model"])
        focused = sources.Feed("The Verge", "https://e.com/feed")
        self.assertEqual(len(self.fetch(body, watch.fetch_news, focused)), 2)


class UpdateStateTest(WatchTest):
    def test_new_source_is_seeded_silently(self) -> None:
        state = {"sources": {}}
        alert, quiet = watch.update_state(state, {"feed:a": [item("1", hours=1)]})
        self.assertEqual((alert, [i.key for i in quiet]), ([], ["1"]))
        alert, quiet = watch.update_state(state, {"feed:a": [item("1", hours=1), item("2", hours=1)]})
        self.assertEqual(([i.key for i in alert], quiet), (["2"], []))

    def test_old_items_never_alert(self) -> None:
        alert, quiet = watch.update_state({"sources": {"feed:a": {}}}, {"feed:a": [item("old", days=8)]})
        self.assertEqual((alert, [i.key for i in quiet]), ([], ["old"]))

    def test_forgets_only_stale_keys_that_left_the_feed(self) -> None:
        stale, recent = (NOW - timedelta(days=60)).isoformat(), (NOW - timedelta(days=5)).isoformat()
        state = {"sources": {"feed:a": {"1": stale, "gone": stale, "recent": recent}}}
        watch.update_state(state, {"feed:a": [item("1", hours=1)]})
        self.assertEqual(set(state["sources"]["feed:a"]), {"1", "recent"})


class SelectAlertsTest(WatchTest):
    def test_news_needs_top_importance_but_core_sources_do_not(self) -> None:
        core, news, reddit = item("c", "feed:a"), item("n", "news:a", "alpha bravo"), item("r", "reddit:a", "delta echo")
        self.assertEqual(watch.select_alerts({}, [core, news, reddit], rated([news, reddit], 4)), [core])
        self.assertEqual(watch.select_alerts({}, [core, news, reddit], rated([news, reddit], 5)), [core, news, reddit])

    def test_a_story_is_not_repeated(self) -> None:
        state: dict = {}
        first = item("1", "news:a", "OpenAI launches Orion model today")
        again = item("2", "news:b", "OpenAI launches Orion model worldwide")
        self.assertEqual(watch.select_alerts(state, [first], rated([first], 5)), [first])
        self.assertEqual(watch.select_alerts(state, [again], rated([again], 5)), [])

    def test_daily_cap_on_news(self) -> None:
        news = [item(str(n), "news:a", f"alpha{n} bravo{n} charlie{n}") for n in range(watch.MAX_GATED_PER_DAY + 3)]
        self.assertEqual(len(watch.select_alerts({}, news, rated(news, 5))), watch.MAX_GATED_PER_DAY)


class FormatMessageTest(WatchTest):
    def test_groups_models_and_folds_the_excess(self) -> None:
        posts = [item(str(n), hours=n + 1) for n in range(watch.MAX_ITEMS_PER_MESSAGE + 2)]
        models = [item(name, "hf:Qwen", name) for name in ("Qwen-A", "Qwen-B")]
        text = watch.format_message(posts + models)
        self.assertIn("🤗 *Hugging Face · Qwen* — modelo(s) novo(s): Qwen-A, Qwen-B\nhttps://huggingface.co/Qwen", text)
        self.assertIn("+2 outro(s)", text)
        self.assertIn("title 0\n", text)
        self.assertNotIn("title 11\n", text)


if __name__ == "__main__":
    unittest.main()
