"""Tests for scripts/build_go_index.py (G.O. index parsed from the archive)."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import build_go_index  # noqa: E402

DB = ROOT / "data" / "tngazette.db"


class TestParseGoRefs(unittest.TestCase):
    def test_variants(self):
        cases = [
            ("G.O. Ms. No. 116, Public (Law and Order-A), 14th February 2023",
             "Ms", 116, "2023-02-14", "Public (Law and Order-A)"),
            ("G.O.Ms.No. 370, Finance (Procurement Cell), 18th December 2023",
             "Ms", 370, "2023-12-18", "Finance (Procurement Cell)"),
            ("G.O. (Ms.) No. 346, Health (EAP II/2) Department, 5th June 2023",
             "Ms", 346, "2023-06-05", None),
            ("G.O. (D.) No. 360, Commercial Tax (M1), 2nd May 2023",
             "D", 360, "2023-05-02", None),
            ("G.O. (4D). No. 29, Municipal Administration and Water Supply (MC.2), 3rd July 2023",
             "4D", 29, "2023-07-03", "Municipal Administration and Water Supply (MC.2)"),
            ("G.O. Ms .No. 68, Social Welfare (SW6(1)), 21st December 2023",
             "Ms", 68, "2023-12-21", None),
        ]
        for text, typ, num, date, dept in cases:
            refs = build_go_index.parse_go_refs(text)
            self.assertEqual(len(refs), 1, text)
            self.assertEqual(refs[0]["type"], typ, text)
            self.assertEqual(refs[0]["number"], num, text)
            self.assertEqual(refs[0]["date"], date, text)
            if dept:
                self.assertEqual(refs[0]["department"], dept, text)

    def test_multiple_refs_and_non_matches(self):
        refs = build_go_index.parse_go_refs(
            "G.O. Ms. No. 90, Water (N2) Department, 13th December 2023; "
            "G.O. (D) No. 45, Revenue Department, 1st January 2024")
        self.assertEqual([r["number"] for r in refs], [90, 45])
        self.assertEqual(build_go_index.parse_go_refs("No order mentioned here."), [])
        self.assertEqual(build_go_index.parse_go_refs(""), [])
        self.assertEqual(build_go_index.parse_go_refs(None), [])


class TestBuildGoIndex(unittest.TestCase):
    def test_build_from_db(self):
        if not DB.exists():
            self.skipTest("database fixture missing")
        with tempfile.TemporaryDirectory() as d:
            out = Path(d) / "_site"
            m1 = build_go_index.build_go_index(DB, out, generated_at="2026-12-13T00:00:00+00:00")
            data1 = (out / "go" / "index.json").read_bytes()
            m2 = build_go_index.build_go_index(DB, out, generated_at="2026-12-13T00:00:00+00:00")
            data2 = (out / "go" / "index.json").read_bytes()
            self.assertEqual(data1, data2, "index.json must be deterministic")
            t = m1["totals"]
            if t["rows_scanned"] == 0:
                self.skipTest("DB has no G.O. references (CSV-imported upstream DB)")
            self.assertGreater(t["go_entries"], 3000)
            self.assertGreaterEqual(t["parse_rate"], 0.95)
            self.assertEqual(m1["sha256"], build_go_index.sha256_bytes(data1))
            entries = json.loads(data1)
            self.assertEqual(len(entries), t["go_entries"])
            self.assertEqual(sum(e["ref_count"] for e in entries), t["references"])
            hit = [e for e in entries if e["type"] == "Ms" and e["number"] == 116
                   and e["year"] == 2023 and "Public" in e["department"]]
            self.assertEqual(len(hit), 1)
            self.assertEqual(hit[0]["date"], "2023-02-14")
            self.assertTrue(any(r["url"].endswith("71_Ex_II_2_2023.pdf")
                                for r in hit[0]["refs"]))


if __name__ == "__main__":
    unittest.main()
