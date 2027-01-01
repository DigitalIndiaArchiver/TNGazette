"""Regression tests for the stabilization fixes. Run: python -m unittest discover -s tests -v"""
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import gazette_db
from gazette_db import init_db, make_extraordinary_uid
from url_patterns import construct_extraordinary_url, construct_gazette_url, parse_gazette_number
from scraper import make_soup, parse_extraordinary_listing, parse_gazette_detail


class TestConstructEraGating(unittest.TestCase):
    def test_extraordinary_first_url_matches_era(self):
        self.assertTrue(construct_extraordinary_url(358, "VI", "1", 2008)[0].endswith("/358-Ex-VI-1.pdf"))
        self.assertTrue(construct_extraordinary_url(100, "II", "2", 2020)[0].endswith("/100_Ex_II_2.pdf"))
        self.assertTrue(construct_extraordinary_url(116, "IV", "2", 2023)[0].endswith("/116_Ex_IV_2_2023.pdf"))

    def test_gazette_first_url_matches_era(self):
        self.assertTrue(construct_gazette_url(10, "II", "2", 2010)[0].endswith("/10-II-2.pdf"))
        self.assertTrue(construct_gazette_url(10, "II", "2", 2020)[0].endswith("/10_II_2.pdf"))
        self.assertTrue(construct_gazette_url(16, "III", "1b", 2023)[0].endswith("/16_III_1b_2023.pdf"))

    def test_parse_gazette_number(self):
        ps = parse_gazette_number("Part IV-Section 2")
        self.assertEqual((ps.part, ps.section), ("IV", "2"))
        self.assertIsNone(parse_gazette_number(""))


MODERN_HTML = """
<table border="1">
<tr><td>Issue No</td><td>Issue Date</td><td>Part &amp; Section</td><td>Extraordinary Type</td>
<td>Subject</td><td>Department</td><td>Notification No</td></tr>
<tr><td><a href=gazette\\2026\\49_VI_4_2026.pdf>49</a></td><td>09-12-2026</td><td>Part VI-Section 4</td>
<td>Extraordinary</td><td>Land acquisition</td><td>Revenue</td><td>G.O. 12</td></tr>
</table>"""


class TestParsers(unittest.TestCase):
    def test_modern_extraordinary_layout(self):
        entries = parse_extraordinary_listing(make_soup(MODERN_HTML), 2026)
        self.assertEqual(len(entries), 1)
        e = entries[0]
        self.assertEqual(e["issue_date"], "2026-12-09")
        self.assertEqual(e["subject"], "Land acquisition")
        self.assertEqual(e["notification_no"], "G.O. 12")
        self.assertEqual(e["url"], "https://www.stationeryprinting.tn.gov.in/gazette/2026/49_VI_4_2026.pdf")
        self.assertTrue(e["uid"])

    def test_uid_stable_and_subject_sensitive(self):
        a = make_extraordinary_uid(1, "2026-01-01", "Part VI-1", "Subj", "1")
        self.assertEqual(a, make_extraordinary_uid(1, "2026-01-01", "Part VI-1", "Subj", "1"))
        self.assertNotEqual(a, make_extraordinary_uid(1, "2026-01-01", "Part VI-1", "Other", "1"))

    def test_detail_directory_link_becomes_empty_url(self):
        html = """<table border="1"><tr><td>Part</td><td>Content</td></tr>
        <tr><td><a href="gazette/2010/">1. Part VI--Section 4</a></td><td>X</td></tr></table>"""
        parts = parse_gazette_detail(make_soup(html))
        self.assertEqual(parts[0]["url"], "")


class TmpDbTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = str(Path(self.tmp.name) / "test.db")
        self._old_path, self._old_dir = gazette_db.DB_PATH, gazette_db.DATA_DIR
        gazette_db.DB_PATH = Path(self.db)
        gazette_db.DATA_DIR = Path(self.tmp.name)
        init_db(self.db)

    def tearDown(self):
        gazette_db.DB_PATH, gazette_db.DATA_DIR = self._old_path, self._old_dir
        self.tmp.cleanup()


class TestDbAndExport(TmpDbTestCase):
    def test_import_matches_parts_by_issue_date(self):
        # Two editions of the same issue can share a part and PDF URL.
        (gazette_db.DATA_DIR / "GazatteIssues.csv").write_text(
            "Issue No and Date,Particulars,URL\n"
            "13 - dt. 02-04-2025,Second,https://x/second\n"
            "13 - dt. 01-04-2025,First,https://x/first\n",
            encoding="utf-8",
        )
        (gazette_db.DATA_DIR / "Gazattes.csv").write_text(
            "Date,Issue,Part,Content,URL\n"
            "2025-04-01,13,Part I,First,https://x/13.pdf\n"
            "2025-04-02,13,Part I,Second,https://x/13.pdf\n",
            encoding="utf-8",
        )

        gazette_db.import_csvs(self.db)
        gazette_db.import_csvs(self.db)
        conn = sqlite3.connect(self.db)
        try:
            rows = conn.execute(
                "SELECT g.issue_date, i.issue_date FROM gazettes g "
                "LEFT JOIN gazette_issues i ON i.id = g.issue_id ORDER BY g.issue_date"
            ).fetchall()
        finally:
            conn.close()
        self.assertEqual(rows, [("2025-04-01", "2025-04-01"), ("2025-04-02", "2025-04-02")])

    def test_export_writes_all_three_csvs(self):
        conn = gazette_db.get_db(self.db)
        conn.execute("INSERT INTO extraordinary (issue_no,issue_date,gazette_number,category,uid,url) "
                     "VALUES (1,'2026-01-01','Part VI-1','Extraordinary','u1','https://x/1.pdf')")
        conn.execute("INSERT INTO gazette_issues (year,issue_no,issue_date,particulars,url) "
                     "VALUES (2026,1,'2026-01-05','P','https://x')")
        conn.execute("INSERT INTO gazettes (issue_id,part,content,url,issue_date,year,http_status) "
                     "VALUES (1,'Part VI--Section 1','C','https://x/1_VI_1_2026.pdf','2026-01-05',2026,200)")
        conn.commit(); conn.close()
        gazette_db.export_csvs(self.db)
        for name, rows in [("ExtraOrdinaryGazattes.csv", 2), ("Gazattes.csv", 2), ("GazatteIssues.csv", 2)]:
            lines = (Path(self.tmp.name) / name).read_text().strip().splitlines()
            self.assertEqual(len(lines), rows, name)
        self.assertIn('1 - dt. 05-01-2026', (Path(self.tmp.name) / "GazatteIssues.csv").read_text())


class TestBatchImportUid(TmpDbTestCase):
    def test_import_sets_uid_and_is_idempotent(self):
        import batch_import
        snap = Path(__file__).resolve().parent.parent / "data/wayback_snapshots/extraordinary_2024_20240226011630.html"
        if not snap.exists():
            self.skipTest("snapshot fixture missing")
        n1 = batch_import.import_extraordinary_from_html(str(snap), 2024)
        self.assertGreater(n1, 0)
        conn = sqlite3.connect(self.db)
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM extraordinary WHERE uid IS NULL").fetchone()[0], 0)
        conn.close()
        self.assertEqual(batch_import.import_extraordinary_from_html(str(snap), 2024), 0)


class TestCheck404BulkPath(unittest.TestCase):
    def test_db_path_is_repo_relative_not_hardcoded_root(self):
        import check_404_bulk
        src = Path(check_404_bulk.__file__).read_text()
        self.assertNotIn('"/root/TNGazette', src)
        self.assertTrue(str(check_404_bulk.DB_PATH).endswith("data/tngazette.db"))

    def test_mark_unreachable_only_touches_unchecked(self):
        import check_404_bulk
        with tempfile.TemporaryDirectory() as d:
            db = str(Path(d) / "t.db")
            init_db(db)
            conn = sqlite3.connect(db)
            for i, st in enumerate([200, 404, None]):
                conn.execute("INSERT INTO extraordinary (issue_no,issue_date,gazette_number,category,uid,url,http_status) "
                             "VALUES (?,?,?,?,?,?,?)", (i, "2026-01-01", "P", "C", f"u{i}", "https://x/y.pdf", st))
            conn.commit(); conn.close()
            old = check_404_bulk.DB_PATH
            check_404_bulk.DB_PATH = Path(db)
            try:
                check_404_bulk.mark_source_unreachable("extraordinary")
            finally:
                check_404_bulk.DB_PATH = old
            conn = sqlite3.connect(db)
            got = [r[0] for r in conn.execute("SELECT http_status FROM extraordinary ORDER BY issue_no")]
            conn.close()
            self.assertEqual(got, [200, 404, -1])


if __name__ == "__main__":
    unittest.main()
