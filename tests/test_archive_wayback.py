"""Tests for archive_wayback.py selection/recording logic (no network)."""
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import gazette_db
from gazette_db import init_db
import archive_wayback as aw


class TestSelectPending(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = str(Path(self.tmp.name) / "t.db")
        init_db(self.db)
        conn = gazette_db.get_db(self.db)
        # live + unbacked (pending), live + backed (skip), dead (skip), gazette (pending)
        conn.execute("INSERT INTO extraordinary (issue_no,issue_date,gazette_number,category,uid,url,http_status) "
                     "VALUES (1,'2023-01-05','Part II-1','C','u1','https://x/2023/a.pdf',200)")
        conn.execute("INSERT INTO extraordinary (issue_no,issue_date,gazette_number,category,uid,url,http_status,wayback_url) "
                     "VALUES (2,'2023-01-06','Part II-1','C','u2','https://x/2023/b.pdf',200,'https://web.archive.org/web/1/https://x/2023/b.pdf')")
        conn.execute("INSERT INTO extraordinary (issue_no,issue_date,gazette_number,category,uid,url,http_status) "
                     "VALUES (3,'2024-01-06','Part II-1','C','u3','https://x/2024/c.pdf',404)")
        conn.execute("INSERT INTO gazettes (part,url,year,http_status) VALUES ('Part I','https://x/2024/g.pdf',2024,200)")
        conn.commit(); conn.close()

    def tearDown(self):
        self.tmp.cleanup()

    def test_selects_only_live_unbacked_oldest_first(self):
        conn = gazette_db.get_db(self.db)
        pending = aw.select_pending(conn, [2023, 2024])
        conn.close()
        self.assertEqual(pending, [("https://x/2023/a.pdf", 2023),
                                   ("https://x/2024/g.pdf", 2024)])

    def test_record_wayback_updates_both_tables(self):
        conn = gazette_db.get_db(self.db)
        aw.record_wayback(conn, "https://x/2023/a.pdf", "https://web.archive.org/web/20260101000000/https://x/2023/a.pdf", "20260101000000")
        row = conn.execute("SELECT wayback_url FROM extraordinary WHERE uid='u1'").fetchone()
        conn.close()
        self.assertEqual(row[0], "https://web.archive.org/web/20260101000000/https://x/2023/a.pdf")

    def test_parse_snapshot(self):
        wb, ts = aw.parse_snapshot("https://web.archive.org/web/20261212134614/https://x/a.pdf")
        self.assertEqual(ts, "20261212134614")
        self.assertEqual(aw.parse_snapshot("https://web.archive.org/save/https://x/a.pdf"), (None, None))

    def test_parse_years(self):
        self.assertEqual(aw.parse_years("2023-2025"), [2023, 2024, 2025])
        self.assertEqual(aw.parse_years("2024,2026"), [2024, 2026])


if __name__ == "__main__":
    unittest.main()
