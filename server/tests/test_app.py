"""Tests for radar_app.py. Run from the repo root: python3 -m unittest discover -s server/tests"""

from __future__ import annotations

import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import radar_app as app
import sources

NOW = 1_800_000_000.0


class AppTest(unittest.TestCase):
    """Runs on a temporary database and state folder."""

    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.patch(app.digest, "DB_FILE", self.folder / "radar.db")
        self.patch(app.watch, "STATE_FILE", self.folder / "state.json")
        self.patch(app, "log", lambda message: None)

    def patch(self, target, name: str, value) -> None:
        patcher = mock.patch.object(target, name, value)
        patcher.start()
        self.addCleanup(patcher.stop)


class IconTest(unittest.TestCase):
    def test_logo_ships_with_the_repo(self) -> None:
        self.assertTrue(app.ICON_FILE.is_relative_to(app.digest.ROOT))   # served even without running deploy/install.sh
        self.assertIn(b"<svg", app.ICON_FILE.read_bytes())


class AutoFetchTest(AppTest):
    def collected(self, seconds_ago: float) -> None:
        app.watch.STATE_FILE.touch()
        os.utime(app.watch.STATE_FILE, (NOW - seconds_ago,) * 2)

    def test_polls_only_where_openclaw_is_not(self) -> None:
        self.patch(app.openclaw_cli, "in_charge", lambda: True)
        self.assertFalse(app.fetch_due(0, NOW))
        self.patch(app.openclaw_cli, "in_charge", lambda: False)
        self.assertTrue(app.fetch_due(0, NOW))

    def test_waits_for_the_interval(self) -> None:
        self.patch(app.openclaw_cli, "in_charge", lambda: False)
        self.collected(60)
        self.assertFalse(app.fetch_due(0, NOW))
        self.collected(app.AUTO_FETCH_SECONDS)
        self.assertTrue(app.fetch_due(0, NOW))
        self.assertFalse(app.fetch_due(NOW - 60, NOW))       # the last attempt failed: no retry storm

    def test_fetch_now_uses_whoever_is_in_charge(self) -> None:
        calls: list[str] = []
        for in_charge, expected in ((True, "openclaw"), (False, "collector")):
            calls.clear()
            with (mock.patch.object(app.openclaw_cli, "in_charge", return_value=in_charge),
                  mock.patch.object(app.openclaw_cli, "command", return_value=["openclaw"]),
                  mock.patch.object(app.subprocess, "run", side_effect=lambda argv, **kw: calls.append(argv[0])),
                  mock.patch.object(app, "run_collector", side_effect=lambda: calls.append("collector")),
                  mock.patch.object(app.time, "sleep")):
                app.fetch_now()
            self.assertEqual(calls, [expected])
            self.assertFalse(app.STATUS["fetching"])


class ReaderRowsTest(AppTest):
    def history(self, source: str, title: str, **extra) -> dict:
        return {"source": source, "key": title, "label": "L", "title": title, "url": "https://example.com",
                "published": None, "seen_at": app.utcnow().isoformat(timespec="seconds"), **extra}

    def test_old_database_gets_the_summary_column(self) -> None:
        old = sqlite3.connect(app.digest.DB_FILE)
        old.execute("""CREATE TABLE items (id TEXT PRIMARY KEY, source TEXT NOT NULL, label TEXT, key TEXT, title TEXT,
            url TEXT, published TEXT, seen_at TEXT NOT NULL, extra TEXT, read INTEGER NOT NULL DEFAULT 0,
            starred INTEGER NOT NULL DEFAULT 0)""")
        old.execute("INSERT INTO items(id, source, title, seen_at, read) VALUES('hn|1', 'hn', 'Old', '2026-12-13T12:00:00+00:00', 1)")
        old.commit()
        old.close()
        app.db().close()
        con = app.db()       # a second start must not try to add it again
        self.addCleanup(con.close)
        self.assertEqual([(r["title"], r["read"], r["summary"]) for r in app.load_rows(con)], [("Old", 1, None)])

    def test_videos_are_marked_and_use_the_channel_topic(self) -> None:
        source = sources.STUDY + sources.CATALOG.videos[0].url
        self.patch(app.watch, "load_history", lambda: [
            self.history(source, "Kafka 101"), self.history(source, "Untitled", summary="Our interview books")])
        con = app.db()
        app.sync_history(con)
        con.close()
        data = app.list_items(14)
        self.assertEqual({r["title"]: r["topics"] for r in data["items"]},
                         {"Kafka 101": ["dados"], "Untitled": ["ia"]})   # "ia": the channel's topic
        self.assertTrue(all(r["video"] for r in data["items"]))

    def test_summary_and_topics_reach_the_reader(self) -> None:
        rows = [self.history("study:x", "Kafka 101", summary="All about logs"), self.history("news:x", "Kafka news")]
        self.patch(app.watch, "load_history", lambda: rows)
        con = app.db()
        app.sync_history(con)
        con.close()
        found = {r["title"]: r for r in app.list_items(14)["items"]}
        self.assertEqual((found["Kafka 101"]["summary"], found["Kafka 101"]["topics"]), ("All about logs", ["dados"]))
        self.assertNotIn("topics", found["Kafka news"])
        self.assertEqual(found["Kafka news"]["summary"], "")


if __name__ == "__main__":
    unittest.main()
