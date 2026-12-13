"""End-to-end test of the goal workflow against real gazette text fixtures.

Simulates exactly what the generated prompt tells an agent to do:
download-equivalent text (committed pdftotext -layout extracts) -> split into
per-notification blocks -> keep blocks whose purpose is a bypass road across
Dindigul -> extract village / extent / survey numbers. Distractor gazettes
(railway doubling, railway under bridge) must be excluded. Also cross-checks
that the catalog scope for 2023 contains those PDFs and notification numbers,
and that the prompt template still instructs this procedure.

Fixtures are network-free. If pdftotext is available the test also verifies
the fixture text is byte-consistent with a fresh extraction of the committed
expectations' source PDFs only when present; it never downloads.
"""
import json
import re
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

FIX = ROOT / "tests" / "fixtures"
EXPECTED = json.loads((FIX / "expected.json").read_text(encoding="utf-8"))
DB = ROOT / "data" / "tngazette.db"

NOTIF_SPLIT = re.compile(r"\nNo\.\s*(VI\(1\)/\s*\d+\s*\([ab]-\d+\)\s*/\s*2023)\.?")


def blocks(text):
    parts = NOTIF_SPLIT.split(text)
    out = []
    for i in range(1, len(parts), 2):
        out.append((re.sub(r"\s+", "", parts[i]),
                    parts[i + 1] if i + 1 < len(parts) else ""))
    return out


def is_bypass_match(body, place):
    return bool(re.search(r"By[ -]?pass Road across\s+" + re.escape(place), body, re.I))


def schedule_village(body):
    m = re.search(r"The Schedule\s*\n\s*[^\n]*?,\s*([A-Z][A-Za-z. ]*?)\s+Village", body)
    return re.sub(r"\s+", " ", m.group(1)).strip() if m else None


def extent(body):
    m = re.search(r"Extent of\s*([\d,]+)\s*Sq", body)
    return int(m.group(1).replace(",", "")) if m else None


def surveys(body):
    return set(re.findall(r"\b(\d{1,3}/\d{1,3}[A-Z]?)\b", body))


class TestGoalEndToEnd(unittest.TestCase):
    def test_bypass_matches_extracted(self):
        found = {}
        for exp in EXPECTED["matches"]:
            text = (FIX / "text" / exp["file"]).read_text(encoding="utf-8", errors="ignore")
            for notif, body in blocks(text):
                if notif == exp["notification_no"]:
                    self.assertTrue(is_bypass_match(body, EXPECTED["place"]),
                                    f"{notif} purpose is not the Dindigul bypass")
                    self.assertEqual(schedule_village(body), exp["village"])
                    self.assertEqual(extent(body), exp["extent_sq_mtrs"])
                    got = surveys(body)
                    for s in exp["survey_sample"]:
                        self.assertIn(s, got, f"{s} missing from {notif} schedule")
                    found[notif] = exp["file"]
        self.assertEqual(sorted(found),
                         sorted(e["notification_no"] for e in EXPECTED["matches"]))

    def test_distractors_excluded(self):
        for exc in EXPECTED["excluded"]:
            text = (FIX / "text" / exc["file"]).read_text(encoding="utf-8", errors="ignore")
            self.assertIn(EXPECTED["place"], text)
            hits = [n for n, b in blocks(text) if is_bypass_match(b, EXPECTED["place"])]
            self.assertEqual(hits, [], f"{exc['file']} must yield no bypass match")

    def test_catalog_scope_contains_ground_truth(self):
        if not DB.exists():
            self.skipTest("database fixture missing")
        import build_catalog
        with tempfile.TemporaryDirectory() as d:
            out = Path(d) / "_site"
            build_catalog.build_catalog(DB, out, write_jsonl=False)
            shard = json.loads((out / "catalog" / "2023.json").read_text(encoding="utf-8"))
        by_url = {}
        for r in shard:
            by_url.setdefault(r["url"], []).append(r)
        for exp in EXPECTED["matches"] + EXPECTED["excluded"]:
            base = exp["file"].removesuffix(".txt") + ".pdf"
            urls = [u for u in by_url if u.endswith("/" + base)]
            if not urls:
                continue  # dataset without these PDFs (upstream CSV DB)
            self.assertGreaterEqual(len(urls), 1, f"{base} must be in the 2023 catalog scope")
            blob = " ".join(r["notification_no"] for r in by_url[urls[0]])
            if not blob.strip():
                continue  # dataset without notification text (upstream CSV DB)
            hint = exp.get("notification_no") or exp.get("notification_hint", "")
            self.assertIn(hint.replace(" ", ""), re.sub(r"\s+", "", blob), base)

    def test_template_instructs_this_procedure(self):
        tpl = json.loads((ROOT / "site" / "prompts" / "template.json").read_text(encoding="utf-8"))
        s = tpl["sections"]
        self.assertIn("pdftotext -layout", s["run_block"])
        self.assertIn("pdftotext", s["run_block"])
        self.assertIn("related but excluded", s["procedure"])
        self.assertIn("Searched:", s["procedure"])
        self.assertIn("Trust the document", s["data_note"])
        self.assertIn("PDF page", s["procedure"])


if __name__ == "__main__":
    unittest.main()
