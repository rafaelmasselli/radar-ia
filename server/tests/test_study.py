"""Tests for the study feeds. Run from the repo root: python3 -m unittest discover -s server/tests"""

from __future__ import annotations

import sys
import unittest
from datetime import timedelta
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import ai_news_watch as watch
import sources

FEEDS = list(sources.CATALOG.study_feeds)
SOURCE = sources.STUDY + FEEDS[0].url


def ago(**delta) -> str:
    return (watch.now_utc() - timedelta(**delta)).isoformat(timespec="seconds")


def item(key: str, published: str | None, source: str = SOURCE):
    return watch.Item(source, "Blog", key, f"title {key}", f"https://example.com/{key}", published)


class PickStudyTest(unittest.TestCase):
    def test_keeps_the_newest_of_each_feed(self) -> None:
        items = [item(str(d), ago(days=d)) for d in range(watch.STUDY_MAX_PER_FEED + 5, 0, -1)]
        items.append(item("other", ago(days=100), "study:other"))
        picked = [i.key for i in watch.pick_study(items)]
        self.assertEqual(picked, [str(d) for d in range(1, watch.STUDY_MAX_PER_FEED + 1)] + ["other"])

    def test_skips_news_and_old_posts_but_keeps_undated_ones(self) -> None:
        items = [item("news", ago(days=1), "news:x"), item("old", ago(days=400)), item("undated", None)]
        self.assertEqual([i.key for i in watch.pick_study(items)], ["undated"])


class DueStudyFeedsTest(unittest.TestCase):
    def test_new_and_stale_feeds_are_due(self) -> None:
        self.assertEqual(watch.due_study_feeds({}), FEEDS)
        fresh = {sources.STUDY + feed.url: ago(minutes=5) for feed in FEEDS}
        self.assertEqual(watch.due_study_feeds({"study_checked": fresh}), [])
        stale = {**fresh, SOURCE: ago(hours=7)}
        self.assertEqual(watch.due_study_feeds({"study_checked": stale}), [FEEDS[0]])


class VideoTest(unittest.TestCase):
    CHANNEL = sources.Channel("GOTO", "UCs_tLP3AiwYKwdUHpltJPuA")
    FEED = b"""<feed xmlns="http://www.w3.org/2005/Atom" xmlns:media="http://search.yahoo.com/mrss/">
        <entry><id>yt:video:a</id><title>Talk</title><published>2026-12-20T10:00:00+00:00</published>
          <link rel="alternate" href="https://www.youtube.com/watch?v=a"/>
          <media:group><media:description>Get our book: https://example.com/book
How to keep a modular monolith healthy
0:00 Intro
12:30 Modules</media:description></media:group></entry>
        <entry><id>yt:video:b</id><title>Teaser</title>
          <link rel="alternate" href="https://www.youtube.com/shorts/b"/></entry></feed>"""

    def test_keeps_videos_with_their_description_and_drops_shorts(self) -> None:
        with mock.patch.object(watch, "http_get", return_value=self.FEED) as http_get:
            [video] = watch.fetch_study(self.CHANNEL)
        http_get.assert_called_once_with(self.CHANNEL.url)
        self.assertEqual((video.title, video.url, video.summary),
                         ("Talk", "https://www.youtube.com/watch?v=a", "How to keep a modular monolith healthy"))
        self.assertTrue(sources.is_study(video.source) and sources.is_video(video.source))


class IsolationTest(unittest.TestCase):
    def test_digest_ignores_study_items(self) -> None:
        rows = [{"source": s, "key": "k", "seen_at": ago(hours=1), "published": ago(hours=1)}
                for s in (SOURCE, "news:x")]
        self.assertEqual([r["source"] for r in watch.recent_for_digest(rows)], ["news:x"])


if __name__ == "__main__":
    unittest.main()
