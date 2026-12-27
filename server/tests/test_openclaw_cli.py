"""Tests for openclaw_cli.py. Run from the repo root: python3 -m unittest discover -s server/tests"""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import openclaw_cli


class NodeDirTest(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.versions = Path(folder.name)
        for patcher in (mock.patch.object(openclaw_cli, "NVM_VERSIONS", self.versions),
                        mock.patch.object(openclaw_cli, "CONFIG_FILE", self.versions / "openclaw.json"),
                        mock.patch.object(openclaw_cli.shutil, "which", return_value=None),
                        mock.patch.dict(os.environ)):
            patcher.start()
            self.addCleanup(patcher.stop)
        os.environ.pop("OPENCLAW_NODE_DIR", None)

    def install(self, version: str, openclaw: bool = True) -> None:
        entry = self.versions / version / openclaw_cli.ENTRY_POINT
        entry.parent.mkdir(parents=True)
        if openclaw:
            entry.touch()

    def test_newest_node_with_openclaw(self) -> None:
        self.install("v9.0.0")
        self.install("v24.3.0")
        self.install("v26.0.0", openclaw=False)
        node = self.versions / "v24.3.0"
        self.assertEqual(openclaw_cli.command("cron", "run"),
                         [str(node / "bin/node"), str(node / openclaw_cli.ENTRY_POINT), "cron", "run"])

    def test_environment_wins(self) -> None:
        self.install("v24.3.0")
        os.environ["OPENCLAW_NODE_DIR"] = "/opt/node"
        self.assertEqual(openclaw_cli.node_dir(), Path("/opt/node"))

    def test_any_trace_of_openclaw_puts_it_in_charge(self) -> None:
        self.assertFalse(openclaw_cli.in_charge())
        openclaw_cli.CONFIG_FILE.touch()       # e.g. Node.js was just upgraded and OpenClaw not reinstalled yet
        self.assertTrue(openclaw_cli.in_charge())
        openclaw_cli.CONFIG_FILE.unlink()
        self.install("v24.3.0")
        self.assertTrue(openclaw_cli.in_charge())

    def test_not_installed(self) -> None:
        with self.assertRaisesRegex(FileNotFoundError, "OPENCLAW_NODE_DIR"):
            openclaw_cli.command()


if __name__ == "__main__":
    unittest.main()
