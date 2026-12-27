"""Tests for topics.py. Run from the repo root: python3 -m unittest discover -s server/tests"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import topics


class ClassifyTest(unittest.TestCase):
    def test_every_rule_has_a_label(self) -> None:
        self.assertEqual({*topics.KEYWORDS, topics.OTHER}, set(topics.LABELS))

    def test_titles(self) -> None:
        expected = {
            "Presentation: All Tech Debt is NOT Created Equal": ["arquitetura"],
            "Designing a reliable unplanned failover": ["system-design"],
            "Time travel for Apache Iceberg tables in Amazon Redshift": ["dados"],
            "Observing BGP during an RPKI outage": ["infra"],
            "Retiring P-256 and moving to post-quantum TLS": ["seguranca"],
            "Prompts aren't guardrails: securing AI agents at the API layer": ["ia", "seguranca"],
            "Como planejar workflows com agentes de IA": ["ia"],
        }
        for title, found in expected.items():
            self.assertEqual(topics.classify(title), found, title)

    def test_words_are_matched_whole(self) -> None:
        self.assertEqual(topics.classify("Said the maid about the detail"), [topics.OTHER])
        self.assertEqual(topics.classify("A tour of our data center"), [topics.OTHER])
        self.assertEqual(topics.classify("4,500 test tries on a laptop"), [topics.OTHER])

    def test_title_then_summary_then_feed_topic(self) -> None:
        self.assertEqual(topics.classify("Kafka 101", "About AI agents", "carreira"), ["dados"])
        self.assertEqual(topics.classify("Fragments", "About AI agents", "carreira"), ["ia"])
        self.assertEqual(topics.classify("Fragments", "Some notes", "carreira"), ["carreira"])
        self.assertEqual(topics.classify("Fragments"), [topics.OTHER])


if __name__ == "__main__":
    unittest.main()
