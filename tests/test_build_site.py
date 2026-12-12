"""Tests for scripts/build_site.py (GitHub Pages dashboard generator)."""
import json
import re
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import build_site  # noqa: E402


class TestNormaliseRuns(unittest.TestCase):
    def test_api_dict_and_duration(self):
        raw = {"workflow_runs": [{
            "name": "Weekly Gazette Refresh", "status": "completed",
            "conclusion": "success", "event": "schedule", "head_branch": "main",
            "created_at": "2026-12-14T06:00:00Z", "updated_at": "2026-12-14T06:42:00Z",
            "html_url": "https://example.invalid/runs/1", "run_number": 7}]}
        out = build_site.normalise_runs(raw)
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0]["duration_min"], 42.0)
        self.assertEqual(out[0]["run_number"], 7)

    def test_empty_inputs(self):
        self.assertEqual(build_site.normalise_runs(None), [])
        self.assertEqual(build_site.normalise_runs({}), [])
        self.assertEqual(build_site.normalise_runs([]), [])


class TestBuildSite(unittest.TestCase):
    def test_build_end_to_end(self):
        if not (ROOT / "data" / "tngazette.db").exists():
            self.skipTest("database fixture missing")
        with tempfile.TemporaryDirectory() as d:
            out = Path(d) / "_site"
            rc = build_site.main(["--out", str(out), "--artifacts", "none",
                                  "--no-probe", "--repo", "srikanthlogic/TNGazette"])
            self.assertEqual(rc, 0)
            page = (out / "index.html").read_text(encoding="utf-8")
            self.assertEqual(re.findall(r"__[A-Z_]+__", page), [], "unfilled template tokens")
            self.assertIn("12,162", page)          # extraordinary total
            self.assertIn("8,182", page)           # gazettes total
            self.assertIn("Coverage by year", page)
            self.assertIn("Data artifacts", page)
            self.assertIn("tngazette.db", page)
            payload = json.loads((out / "data.json").read_text(encoding="utf-8"))
            self.assertEqual(payload["stats"]["extraordinary"]["total"], 12162)
            self.assertEqual(payload["stats"]["extraordinary"]["reachable"], 12039)
            self.assertEqual(len(payload["stats"]["years"]), 19)
            self.assertTrue(all(a["sha256"] for a in payload["artifacts"]))
            self.assertFalse((out / "artifacts").exists(), "artifacts=none must not copy files")


if __name__ == "__main__":
    unittest.main()
