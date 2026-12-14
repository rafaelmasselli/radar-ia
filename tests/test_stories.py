"""Tests for stories.py. Run from the repo root: python3 -m unittest discover -s tests"""

from __future__ import annotations

import importlib.util
import json
import sqlite3
import sys
import unittest
from pathlib import Path

_spec = importlib.util.spec_from_file_location("stories", Path(__file__).resolve().parent.parent / "stories.py")
stories = importlib.util.module_from_spec(_spec)
sys.modules["stories"] = stories
_spec.loader.exec_module(stories)


def article(item_id: str, title: str, seen_at: str = "2026-12-11T20:00:00+00:00", **extra) -> dict:
    return {"id": item_id, "title": title, "seen_at": seen_at, **extra}


def filler(n: int) -> list[dict]:
    """Unrelated articles, so token rarity looks like a real feed; half of them mention OpenAI."""
    return [article(f"x|{i}", f"{'OpenAI ' if i % 2 else ''}topic{i} detail{i}") for i in range(n)]


def memory_db() -> sqlite3.Connection:
    con = sqlite3.connect(":memory:")
    con.row_factory = sqlite3.Row
    con.execute("CREATE TABLE items (id TEXT PRIMARY KEY)")
    stories.ensure_schema(con)
    return con


class _Unclosable:
    """Shares one in-memory database across the "connections" the verifier opens and closes."""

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


def sent_pairs(user: str) -> list[dict]:
    return json.loads(user.split("<pairs>\n", 1)[1].rsplit("\n</pairs>", 1)[0])


class TokensTest(unittest.TestCase):
    def test_folds_accents_and_keeps_model_names_whole(self):
        toks = stories.tokens(article("a", "Chegou GPT‑6.3 Astra", titulo_pt="Lançamento após teste"))
        self.assertIn("gpt6.3", toks)
        self.assertIn("astra", toks)
        self.assertIn("lancamento", toks)
        self.assertNotIn("apos", toks)       # stopword, once folded

    def test_drops_short_words_and_bare_numbers(self):
        toks = stories.tokens(article("a", "AI in 2026 is big"))
        self.assertEqual(toks, frozenset())


class CandidatesTest(unittest.TestCase):
    def test_shared_rare_name_outweighs_common_words(self):
        feed = filler(30) + [
            article("a", "OpenAI launches Astra model with native video"),
            article("b", "Astra model understands video natively"),
            article("c", "Kernel scheduler report from OpenAI"),
        ]
        pairs = {c.pair for c in stories.find_candidates(feed, minimum=0.3)}
        self.assertIn(("a", "b"), pairs)
        self.assertNotIn(("a", "c"), pairs)

    def test_pairs_outside_the_window_are_not_candidates(self):
        feed = filler(10) + [
            article("a", "Astra model ships", seen_at="2026-12-10T00:00:00+00:00"),
            article("b", "Astra model ships", seen_at="2026-12-12T00:00:01+00:00"),
        ]
        self.assertEqual(stories.find_candidates(feed), [])

    def test_pair_ids_are_ordered(self):
        feed = filler(10) + [article("z", "Astra model ships"), article("m", "Astra model ships")]
        (candidate,) = [c for c in stories.find_candidates(feed) if "z" in c.pair]
        self.assertEqual(candidate.pair, ("m", "z"))


class ParseVerdictsTest(unittest.TestCase):
    batch = [stories.Candidate("a", "b", 0.3), stories.Candidate("c", "d", 0.2)]

    def test_valid_answer(self):
        answer = {"pairs": [{"id": 0, "same_event": True}, {"id": 1, "same_event": False}]}
        self.assertEqual(stories.parse_verdicts(answer, self.batch),
                         [stories.Verdict("a", "b", True), stories.Verdict("c", "d", False)])

    def test_garbled_entries_are_skipped_and_first_answer_wins(self):
        answer = {"pairs": [{"id": True, "same_event": True}, {"id": 5, "same_event": True},
                            {"id": 0, "same_event": "yes"}, "junk",
                            {"id": 1, "same_event": True}, {"id": 1, "same_event": False}]}
        self.assertEqual(stories.parse_verdicts(answer, self.batch), [stories.Verdict("c", "d", True)])

    def test_not_an_object(self):
        self.assertEqual(stories.parse_verdicts(["nope"], self.batch), [])


class StorageTest(unittest.TestCase):
    def test_round_trip_only_returns_pairs_inside_the_ids(self):
        con = memory_db()
        stories.save_verdicts(con, [stories.Verdict("a", "b", True), stories.Verdict("a", "z", False)], "m")
        self.assertEqual(stories.load_verdicts(con, ["a", "b"]), {("a", "b"): True})

    def test_save_overwrites(self):
        con = memory_db()
        stories.save_verdicts(con, [stories.Verdict("a", "b", True)], "m")
        stories.save_verdicts(con, [stories.Verdict("a", "b", False)], "m")
        self.assertEqual(stories.load_verdicts(con, ["a", "b"]), {("a", "b"): False})

    def test_prune_drops_pairs_about_archived_articles(self):
        con = memory_db()
        con.execute("INSERT INTO items VALUES ('a'), ('b')")
        stories.save_verdicts(con, [stories.Verdict("a", "b", True), stories.Verdict("a", "gone", True)], "m")
        stories.prune(con)
        self.assertEqual(stories.load_verdicts(con, ["a", "b", "gone"]), {("a", "b"): True})


class GroupingTest(unittest.TestCase):
    def test_groups_are_transitive_and_headed_by_the_best_ranked(self):
        ranked = [article(i, i) for i in ("best", "mid", "low", "alone")]
        heads = stories.assign_heads(ranked, [("low", "mid"), ("best", "low")])
        self.assertEqual(heads, {"best": "best", "mid": "best", "low": "best", "alone": "alone"})

    def test_story_heads_uses_verdicts_and_near_identical_pairs(self):
        con = memory_db()
        ranked = filler(20) + [
            article("v1", "OpenAI ships Astra"), article("v2", "Astra lands in Copilot"),
            article("copy1", "Gemini Transcribe arrives today"), article("copy2", "Gemini Transcribe arrives today"),
            article("veto1", "Flux image model released"), article("veto2", "Flux image model released"),
        ]
        stories.save_verdicts(con, [stories.Verdict("v1", "v2", True),
                                    stories.Verdict("veto1", "veto2", False)], "m")
        heads = stories.story_heads(con, ranked)
        self.assertEqual(heads["v2"], "v1")              # the model said same
        self.assertEqual(heads["copy2"], "copy1")        # no verdict, but identical
        self.assertEqual(heads["veto2"], "veto2")        # identical, but the model said different


class VerifierTest(unittest.TestCase):
    def setUp(self):
        self.con = memory_db()
        self.calls: list[list[dict]] = []
        self.feed = filler(20) + [
            article("a", "OpenAI launches Astra model with video", resumo="Novo modelo"),
            article("b", "Astra model understands video"),
            article("c", "Astra model pricing announced"),
        ]

    def judge(self, answer_for):
        def run(system: str, user: str, schema: dict) -> dict:
            pairs = sent_pairs(user)
            self.calls.append(pairs)
            return {"pairs": [{"id": p["id"], "same_event": answer_for(p)} for p in pairs
                              if answer_for(p) is not None]}
        return run

    def verifier(self, answer_for, **kwargs):
        return stories.StoryVerifier(self.judge(answer_for), lambda: _Unclosable(self.con), "m", **kwargs)

    def test_stores_verdicts_and_never_asks_twice(self):
        verifier = self.verifier(lambda p: "video" in p["a"]["title"] and "video" in p["b"]["title"])
        stored = verifier.top_up(self.feed)
        self.assertGreaterEqual(stored, 2)
        self.assertTrue(stories.load_verdicts(self.con, ["a", "b"])[("a", "b")])
        self.assertIn("Novo modelo", json.dumps(self.calls[0], ensure_ascii=False))
        calls = len(self.calls)
        self.assertEqual(verifier.top_up(self.feed), 0)
        self.assertEqual(len(self.calls), calls)

    def test_respects_the_batch_budget(self):
        verifier = self.verifier(lambda p: True, batch_size=1, max_batches=2)
        self.assertEqual(verifier.top_up(self.feed), 2)
        self.assertEqual(len(self.calls), 2)

    def test_pairs_the_model_keeps_skipping_are_dropped(self):
        verifier = self.verifier(lambda p: None)
        for _ in range(stories.MAX_FAILURES + 1):
            verifier.top_up(self.feed)
        self.assertEqual(len(self.calls), stories.MAX_FAILURES)


if __name__ == "__main__":
    unittest.main()
