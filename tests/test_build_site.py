"""Tests for scripts/build_site.py (GitHub Pages dashboard generator)."""
import json
import sqlite3
import re
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import build_site  # noqa: E402
import gazette_db  # noqa: E402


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
            self.assertEqual(re.findall(r"__[A-Z_]+__", page), [], "unfilled landing tokens")
            self.assertIn("Search the archive", page)       # end-user landing at root
            self.assertIn("Browse by year", page)
            self.assertIn("dashboard.html", page)           # link to separate repo dashboard
            self.assertNotIn("Recent commits", page)        # repo management stays off homepage
            self.assertIn('id="q-hero"', page)              # prominent hero search
            self.assertIn('id="year-filter"', page)         # year filter in search section
            _max_year = max(gazette_db.get_stats()["extraordinary_by_year"])
            self.assertIn(f'<option value="{_max_year}">{_max_year}</option>', page)

            dash = (out / "dashboard.html").read_text(encoding="utf-8")
            self.assertEqual(re.findall(r"__[A-Z_]+__", dash), [], "unfilled dashboard tokens")
            stats = gazette_db.get_stats()       # totals move weekly; never hardcode
            self.assertIn(f"{stats['extraordinary_total']:,}", dash)
            self.assertIn(f"{stats['gazettes_total']:,}", dash)
            self.assertIn("Coverage by year", dash)
            self.assertIn("Data artifacts", dash)
            self.assertIn("tngazette.db", dash)
            # em-dash sort bug regression: only when the DB has check timestamps
            _c = sqlite3.connect(gazette_db.DB_PATH)
            _checked = [r[0] for r in _c.execute(
                "SELECT MAX(last_checked) FROM extraordinary UNION ALL SELECT MAX(last_checked) FROM gazettes") if r[0]]
            _c.close()
            if _checked:
                self.assertNotIn("Data last URL-checked —", dash)

            index = json.loads((out / "search-index.json").read_text(encoding="utf-8"))
            self.assertEqual(len(index), stats["extraordinary_total"] + stats["gazettes_total"])
            self.assertTrue(all(r.get("u") is not None for r in index[:100]))
            payload = json.loads((out / "data.json").read_text(encoding="utf-8"))
            self.assertEqual(payload["stats"]["extraordinary"]["total"], stats["extraordinary_total"])
            self.assertGreaterEqual(payload["stats"]["extraordinary"]["reachable"], stats["extraordinary_live"])
            _years = {int(y) for y in stats["extraordinary_by_year"]} | {int(y) for y in stats["gazettes_by_year"] if y is not None}
            self.assertEqual(len(payload["stats"]["years"]), len(_years))
            self.assertTrue(all(a["sha256"] for a in payload["artifacts"]))
            self.assertFalse((out / "artifacts").exists(), "artifacts=none must not copy files")

            ta = (out / "ta" / "index.html").read_text(encoding="utf-8")
            self.assertIn('lang="ta"', ta)
            self.assertIn("தமிழ்", ta)
            self.assertIn("../assets/style.css", ta)
            self.assertEqual(re.findall(r"__[A-Z_]+__", ta), [], "unfilled TA tokens")
            self.assertIn('hreflang="ta"', page)
            self.assertIn('hreflang="en"', ta)
            for rel in ("llms.txt", "llms-full.txt", "robots.txt", "sitemap.xml",
                        "humans.txt", ".well-known/security.txt"):
                self.assertTrue((out / rel).exists(), rel)
            # Goal prompt builder + about page + separate catalog index.
            self.assertTrue((out / "goal.html").exists())
            goal = (out / "goal.html").read_text(encoding="utf-8")
            self.assertIn('id="prompt-out"', goal)
            self.assertIn("What this cannot do", goal)
            self.assertTrue((out / "assets" / "prompt.js").exists())
            self.assertTrue((out / "assets" / "goal.js").exists())
            self.assertTrue((out / "assets" / "drawer.js").exists())
            self.assertIn('data-drawer="drawer-browse"', page)
            self.assertIn('id="drawer-browse"', page)
            self.assertIn('data-drawer="drawer-guide"', goal)
            self.assertIn('popovertarget="tip-mode"', goal)
            self.assertIn('class="dash-nav"', dash)
            self.assertTrue((out / "prompts" / "template.json").exists())
            self.assertTrue((out / "about.html").exists())
            about = (out / "about.html").read_text(encoding="utf-8")
            self.assertEqual(re.findall(r"__[A-Z_]+__", about), [], "unfilled about tokens")
            self.assertIn("What this cannot do", about)
            self.assertIn('href="goal.html"', about)
            manifest = json.loads((out / "catalog" / "manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest["totals"]["entries"],
                             stats["extraordinary_total"] + stats["gazettes_total"])
            self.assertIsNone(manifest["catalog_jsonl_gz"],
                              "artifacts=none must not ship catalog.jsonl.gz")
            self.assertIn("goal.html", (out / "sitemap.xml").read_text(encoding="utf-8"))
            self.assertIn('id="issuer-q"', dash)
            self.assertIn("dashboard.html#issuers", page)
            if (out / "issuers.json").exists():  # embeddings need numpy (pandas pulls it in CI)
                issuers = json.loads((out / "issuers.json").read_text(encoding="utf-8"))
                self.assertGreaterEqual(len(issuers), 200)
                self.assertTrue(all(len(r["vector"]) == 256 for r in issuers[:20]))
                self.assertEqual(sum(r["count"] for r in issuers),
                                 stats["extraordinary_total"] + stats["gazettes_total"])
                counts = [r["count"] for r in issuers]
                self.assertEqual(counts, sorted(counts, reverse=True))

            llms = (out / "llms.txt").read_text(encoding="utf-8")
            self.assertIn("tngazette.db", llms)
            self.assertIn("goal.html", llms)
            self.assertIn("catalog.jsonl.gz", llms)
            self.assertIn("go/index.json", llms)
            self.assertTrue((out / "go.html").exists())
            self.assertTrue((out / "go" / "index.json").exists())
            self.assertTrue((out / "go" / "manifest.json").exists())
            self.assertIn("go.html", (out / "sitemap.xml").read_text(encoding="utf-8"))
            self.assertIn("Sitemap:", (out / "robots.txt").read_text(encoding="utf-8"))
            self.assertIn("Contact:", (out / ".well-known" / "security.txt").read_text(encoding="utf-8"))
            self.assertIn("/ta/", (out / "sitemap.xml").read_text(encoding="utf-8"))
            if (ROOT / "docs" / "index.html").exists():  # org docs merged into same site
                self.assertTrue((out / "overview.html").exists())
                self.assertTrue((out / "data.html").exists())
                self.assertTrue((out / "daily" / "index.html").exists())


if __name__ == "__main__":
    unittest.main()
