"""Verify the redistributable V5.8 / V6.4 B package without the live workspace."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from replay_attribution import FROZEN


PACKAGE = Path(__file__).resolve().parents[1] / "GoldTrend_PaperPair"
APP = {
    "model.py", "cash_rule.py", "supplement.json", "feeds.py", "report.py",
    "runner.py", "selfcheck.py", "2026.json", "seed.json",
}


class PaperPairPackage(unittest.TestCase):
    def test_deployment_manifest(self):
        allowed = {"app/" + name for name in APP} | {
            "README.md", "setup_pair.py", "01-Install.cmd", "02-Report.cmd",
            "03-Update.cmd", "04-Check.cmd",
        }
        manifest = json.loads((PACKAGE / "files.json").read_bytes())
        self.assertEqual(set(manifest), allowed)
        for name, expected in manifest.items():
            with self.subTest(file=name):
                self.assertEqual(hashlib.sha256((PACKAGE / name).read_bytes()).hexdigest(), expected)

    def test_engine_matches_research(self):
        for name, expected in FROZEN.items():
            with self.subTest(file=name):
                self.assertEqual(hashlib.sha256((PACKAGE / "app" / name).read_bytes()).hexdigest(), expected)

    def test_standalone_selfcheck(self):
        with TemporaryDirectory() as tmp:
            app = Path(tmp) / "pair" / "app"
            app.mkdir(parents=True)
            for name in APP:
                (app / name).write_bytes((PACKAGE / "app" / name).read_bytes())
            run = subprocess.run(
                [sys.executable, "-E", "-s", "-B", "-X", "utf8", "selfcheck.py"],
                cwd=app, capture_output=True, encoding="utf-8", timeout=45,
            )
            self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
            self.assertIn("Self-test OK", run.stdout)
            self.assertFalse((app.parent / "data").exists())
