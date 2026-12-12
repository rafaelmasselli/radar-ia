"""Tests for relevance.py. Run from the repo root: python3 -m unittest discover -s tests"""

from __future__ import annotations

import importlib.util
import json
import sqlite3
import sys
import threading
import unittest
from pathlib import Path

_spec = importlib.util.spec_from_file_location("relevance", Path(__file__).resolve().parent.parent / "relevance.py")
relevance = importlib.util.module_from_spec(_spec)
sys.modules["relevance"] = relevance
_spec.loader.exec_module(relevance)


def article(n: int, **extra) -> dict:
    return {"id": f"hn|{n}", "title": f"Story {n}", "label": "Hacker News", **extra}


def memory_db() -> sqlite3.Connection:
    con = sqlite3.connect(":memory:", check_same_thread=False)
    con.row_factory = sqlite3.Row
    relevance.ensure_schema(con)
    return con


class _Unclosable:
    """Shares one in-memory database across "connections" the radar opens and closes."""

    def __init__(self, con: sqlite3.Connection) -> None:
        self._con = con

    def __getattr__(self, name):
        return getattr(self._con, name)

    def __enter__(self):
        return self._con.__enter__()

    def __exit__(self, *exc):
        return self._con.__exit__(*exc)

    def close(self) -> None:
        pass


def sent_articles(user: str) -> list[dict]:
    return json.loads(user.split("<articles>\n", 1)[1].rsplit("\n</articles>", 1)[0])


def fake_rater(score: int = 5, skip_titles: frozenset[str] = frozenset()):
    """Rates every article it receives, except the ones whose title is in skip_titles."""
    calls: list[str] = []

    def rate(_system: str, user: str, _schema: dict) -> dict:
        calls.append(user)
        return {"items": [{"id": a["id"], "score": score, "kind": "tool", "reason": "Útil."}
                          for a in sent_articles(user) if a["title"] not in skip_titles]}

    return rate, calls


class ProfileTest(unittest.TestCase):
    def test_default_profile_and_blank_text_mean_default(self):
        self.assertEqual(relevance.normalize_profile("  \n "), "")
        self.assertEqual(relevance.normalize_profile(f"\n{relevance.DEFAULT_PROFILE}\n"), "")

    def test_tidies_whitespace_and_caps_length(self):
        self.assertEqual(relevance.normalize_profile("a  \n\n\n\nb"), "a\n\nb")
        self.assertEqual(len(relevance.normalize_profile("x" * 5000)), relevance.MAX_PROFILE_CHARS)

    def test_key_changes_with_profile(self):
        self.assertNotEqual(relevance.profile_key("a"), relevance.profile_key("b"))
        self.assertEqual(relevance.profile_key("a"), relevance.profile_key("a"))


class RequestTest(unittest.TestCase):
    def test_uses_translated_title_and_keeps_original(self):
        req = relevance.build_request("perfil", [article(1, titulo_pt="História", resumo="R", pts=120)])
        self.assertIn("<profile>\nperfil\n</profile>", req)
        view = sent_articles(req)[0]
        self.assertEqual(view, {"id": 0, "title": "História", "source": "Hacker News",
                                "original_title": "Story 1", "summary": "R", "hacker_news_points": 120})

    def test_trims_long_descriptions(self):
        req = relevance.build_request("p", [article(1, descricao="d" * 1000)])
        self.assertIn("d" * relevance.MAX_DESCRIPTION_CHARS + '"', req)
        self.assertNotIn("d" * (relevance.MAX_DESCRIPTION_CHARS + 1), req)


class ParseTest(unittest.TestCase):
    batch = [article(1), article(2)]

    def test_maps_ids_back_to_items(self):
        got = relevance.parse_ratings({"items": [{"id": 1, "score": 4, "kind": "model", "reason": " Novo  modelo. "}]},
                                      self.batch)
        self.assertEqual(got, [relevance.Rating("hn|2", 4, "model", "Novo modelo.")])

    def test_drops_bad_entries_and_clamps(self):
        answer = {"items": [
            {"id": 7, "score": 5}, {"id": "0", "score": 5}, {"id": 0, "score": True}, "junk",
            {"id": 0, "score": 9, "kind": "gossip", "reason": None},
            {"id": 0, "score": 1, "kind": "tool", "reason": "duplicate id: first one wins"},
        ]}
        self.assertEqual(relevance.parse_ratings(answer, self.batch), [relevance.Rating("hn|1", 5, "news", "")])

    def test_survives_malformed_answers(self):
        for answer in (None, [], {"items": None}, {"items": "x"}):
            self.assertEqual(relevance.parse_ratings(answer, self.batch), [])


class StorageTest(unittest.TestCase):
    def test_saves_upserts_and_reads_back(self):
        con = memory_db()
        relevance.save_ratings(con, [relevance.Rating("a", 3, "news", "x")], "k1", "m")
        relevance.save_ratings(con, [relevance.Rating("a", 5, "tool", "y")], "k2", "m")
        con.execute("CREATE TABLE items (id TEXT)")
        con.execute("INSERT INTO items VALUES ('a'), ('b')")
        rows = [dict(r) for r in con.execute(
            f"SELECT i.id, {relevance.COLUMNS_SQL} FROM items i {relevance.JOIN_SQL} ORDER BY i.id")]
        ratings = [relevance.pop_rating(r) for r in rows]
        self.assertEqual(ratings, [{"score": 5, "kind": "tool", "reason": "y", "profile": "k2"}, None])
        self.assertEqual(rows, [{"id": "a"}, {"id": "b"}])
        self.assertTrue(relevance.is_current(ratings[0], "k2"))
        self.assertFalse(relevance.is_current(ratings[0], "k1"))
        self.assertFalse(relevance.is_current(None, "k2"))


class RadarTest(unittest.TestCase):
    def setUp(self):
        self.con = memory_db()

    def radar(self, rater, **kw):
        return relevance.RelevanceRadar(rater, lambda: _Unclosable(self.con), "gemma", batch_size=2, **kw)

    def stored(self) -> dict[str, tuple]:
        return {r["id"]: (r["score"], r["profile"]) for r in self.con.execute("SELECT * FROM relevance")}

    def wait(self, radar) -> dict:
        for _ in range(200):
            p = radar.progress()
            if not p["running"]:
                return p
            threading.Event().wait(0.01)
        self.fail("radar run did not finish")

    def test_start_rates_everything_in_batches(self):
        rate, calls = fake_rater()
        radar = self.radar(rate)
        self.assertTrue(radar.start([article(n) for n in range(5)], "perfil"))
        p = self.wait(radar)
        self.assertEqual((p["done"], p["todo"], p["error"]), (5, 5, None))
        self.assertEqual(len(calls), 3)
        key = relevance.profile_key("perfil")
        self.assertEqual(self.stored(), {f"hn|{n}": (5, key) for n in range(5)})

    def test_start_with_nothing_to_do(self):
        rate, calls = fake_rater()
        self.assertFalse(self.radar(rate).start([], "p"))
        self.assertEqual(calls, [])

    def test_only_one_run_at_a_time(self):
        gate = threading.Event()
        rate, _ = fake_rater()

        def slow(*args):
            gate.wait(2)
            return rate(*args)

        radar = self.radar(slow)
        self.assertTrue(radar.start([article(1)], "p"))
        self.assertFalse(radar.start([article(2)], "p"))
        self.assertEqual(radar.top_up([article(3)], "p"), 0)
        gate.set()
        self.wait(radar)
        self.assertEqual(set(self.stored()), {"hn|1"})

    def test_error_stops_the_run_and_frees_it(self):
        errors = []

        def broken(*_args):
            raise RuntimeError("o modelo local não respondeu")

        radar = self.radar(broken, on_error=errors.append)
        radar.start([article(1), article(2), article(3)], "p")
        p = self.wait(radar)
        self.assertEqual((p["done"], p["error"]), (0, "o modelo local não respondeu"))
        self.assertEqual(errors, ["RuntimeError: o modelo local não respondeu"])
        rate, _ = fake_rater()
        radar._rater = rate
        self.assertTrue(radar.start([article(1)], "p"))
        self.assertIsNone(self.wait(radar)["error"])

    def test_top_up_rates_one_batch_and_gives_up_on_skipped_items(self):
        rate, calls = fake_rater(skip_titles=frozenset({"Story 1"}))
        radar = self.radar(rate)
        rows = [article(1), article(2), article(3)]
        self.assertEqual(radar.top_up(rows, "p"), 1)       # hn|1 skipped by the model, hn|2 rated
        radar.top_up([article(1), article(3)], "p")        # hn|1 skipped again
        radar.top_up([article(1), article(4)], "p")        # hn|1 is out now: hn|4 is sent alone
        self.assertEqual([a["title"] for a in sent_articles(calls[-1])], ["Story 4"])
        self.assertEqual(set(self.stored()), {"hn|2", "hn|3", "hn|4"})


if __name__ == "__main__":
    unittest.main()
