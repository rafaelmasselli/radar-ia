"""Tests for the study feeds. Run from the repo root: python3 -m unittest discover -s tests"""

from __future__ import annotations

import importlib.util
import sys
import unittest
from datetime import timedelta
from pathlib import Path

_spec = importlib.util.spec_from_file_location(
    "study_radar_app", Path(__file__).resolve().parent.parent / "radar_app.py")
app = importlib.util.module_from_spec(_spec)
sys.modules["study_radar_app"] = app
_spec.loader.exec_module(app)
watch = app.watch

URL = watch.STUDY_FEEDS[0][1]
SOURCE = watch.STUDY_PREFIX + URL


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
        self.assertEqual(watch.due_study_feeds({}), watch.STUDY_FEEDS)
        fresh = {watch.STUDY_PREFIX + url: ago(minutes=5) for _, url in watch.STUDY_FEEDS}
        self.assertEqual(watch.due_study_feeds({"study_checked": fresh}), [])
        stale = {**fresh, SOURCE: ago(hours=7)}
        self.assertEqual(watch.due_study_feeds({"study_checked": stale}), [watch.STUDY_FEEDS[0]])


class IsolationTest(unittest.TestCase):
    def test_digest_ignores_study_items(self) -> None:
        rows = [{"source": s, "key": "k", "seen_at": ago(hours=1), "published": ago(hours=1)}
                for s in (SOURCE, "news:x")]
        self.assertEqual([r["source"] for r in watch.recent_for_digest(rows)], ["news:x"])

    def test_item_kind(self) -> None:
        self.assertEqual([app.item_kind(s) for s in ("gh:a/b", SOURCE, "news:x", "hn")],
                         ["release", "study", "article", "article"])


if __name__ == "__main__":
    unittest.main()
