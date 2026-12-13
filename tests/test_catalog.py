"""Tests for scripts/build_catalog.py (separate agent catalog index).

Builds from the real data/tngazette.db (read-only). Totals are always
derived from the DB at test time — the weekly bot changes them.
"""
import gzip
import json
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import build_catalog  # noqa: E402
import gazette_db  # noqa: E402

DB = ROOT / "data" / "tngazette.db"


def db_counts():
    conn = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
    ex = conn.execute("SELECT COUNT(*) FROM extraordinary").fetchone()[0]
    gz = conn.execute("SELECT COUNT(*) FROM gazettes").fetchone()[0]
    urls = conn.execute(
        "SELECT COUNT(DISTINCT url) FROM ("
        "  SELECT url FROM extraordinary WHERE url IS NOT NULL AND url != ''"
        "  UNION ALL SELECT url FROM gazettes WHERE url IS NOT NULL AND url != '')"
    ).fetchone()[0]
    by_year = {}
    for y, n in conn.execute(
            "SELECT CAST(substr(issue_date,1,4) AS INTEGER), COUNT(*) "
            "FROM extraordinary GROUP BY 1"):
        by_year[y] = by_year.get(y, 0) + n
    for y, n in conn.execute(
            "SELECT year, COUNT(*) FROM gazettes WHERE year IS NOT NULL GROUP BY 1"):
        by_year[y] = by_year.get(y, 0) + n
    conn.close()
    return ex, gz, urls, by_year


class TestBuildCatalog(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not DB.exists():
            raise unittest.SkipTest("database fixture missing")
        cls._tmp = tempfile.TemporaryDirectory()
        cls.out = Path(cls._tmp.name) / "_site"
        cls.manifest = build_catalog.build_catalog(DB, cls.out)

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def test_totals_match_db(self):
        ex, gz, urls, _ = db_counts()
        t = self.manifest["totals"]
        self.assertEqual(t["extraordinary"], ex)
        self.assertEqual(t["gazettes"], gz)
        self.assertEqual(t["entries"], ex + gz)
        self.assertEqual(t["distinct_pdfs"], urls)
        self.assertEqual(t["reachable"] + t["unreachable"], t["entries"])

    def test_shards_cover_every_year(self):
        _, _, _, by_year = db_counts()
        total = 0
        for year, meta in self.manifest["years"].items():
            rows = json.loads((self.out / meta["file"]).read_text(encoding="utf-8"))
            self.assertEqual(len(rows), meta["entries"], year)
            self.assertEqual(len(rows), by_year.get(int(year), 0), year)
            self.assertEqual(meta["bytes"], (self.out / meta["file"]).stat().st_size)
            self.assertEqual(meta["sha256"],
                             build_catalog.sha256_of(self.out / meta["file"]))
            total += len(rows)
            for r in rows:
                self.assertIn(r["status"], ("live", "archived", "dead", "unchecked"))
                self.assertEqual(r["reachable"], r["status"] in ("live", "archived"))
                self.assertEqual(r["year"], int(year))
        self.assertEqual(total, self.manifest["totals"]["entries"])

    def test_no_url_dedupe_one_row_per_notification(self):
        # Regression guard for the prompt experiment: PDF .../86_... carries
        # many notifications; deduping by URL kept only one and hid the
        # Dindigul bypass notice VI(1)/172(a-5)/2023.
        conn = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
        found = conn.execute(
            "SELECT url, COUNT(*) FROM extraordinary "
            "WHERE notification_no LIKE '%172(a-5)/2023%' GROUP BY url").fetchone()
        if not found:
            conn.close()
            self.skipTest("DB lacks notification text (CSV-imported upstream DB)")
        url, n = found
        self.assertGreater(n, 0)
        db_n = conn.execute(
            "SELECT COUNT(*) FROM extraordinary WHERE url = ?", (url,)).fetchone()[0]
        conn.close()
        shard = json.loads((self.out / "catalog" / "2023.json").read_text(encoding="utf-8"))
        rows = [r for r in shard if r["url"] == url]
        self.assertEqual(len(rows), db_n)
        self.assertGreater(len(rows), 1, "notifications must not be deduped by URL")
        self.assertTrue(any("172(a-5)" in r["notification_no"] for r in rows))

    def test_gzip_roundtrip_and_manifest(self):
        info = self.manifest["catalog_jsonl_gz"]
        self.assertIsNotNone(info)
        path = self.out / info["file"]
        self.assertEqual(info["sha256"], build_catalog.sha256_of(path))
        raw = gzip.decompress(path.read_bytes()).decode("utf-8")
        self.assertEqual(len(raw.encode("utf-8")), info["uncompressed_bytes"])
        lines = [json.loads(x) for x in raw.splitlines() if x.strip()]
        self.assertEqual(len(lines), self.manifest["totals"]["entries"])
        self.assertEqual(self.manifest["db_sha256"], build_catalog.sha256_of(DB))
        on_disk = json.loads((self.out / "catalog" / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(on_disk["totals"], self.manifest["totals"])
        self.assertEqual(self.manifest["schema_version"], build_catalog.SCHEMA_VERSION)


class TestStatusLogic(unittest.TestCase):
    def test_status_mapping(self):
        s = build_catalog.row_status
        self.assertEqual(s(200, ""), "live")
        self.assertEqual(s(404, "https://web.archive.org/x"), "archived")
        self.assertEqual(s(404, ""), "dead")
        self.assertEqual(s(-1, ""), "dead")
        self.assertEqual(s(None, ""), "unchecked")
        self.assertEqual(s(None, "https://web.archive.org/x"), "archived")


if __name__ == "__main__":
    unittest.main()
