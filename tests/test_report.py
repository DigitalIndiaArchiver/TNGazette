"""Exercise every report format through the CLI without touching the archive."""
import csv
import io
import json
import sys
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

import scraper


class TestReport(unittest.TestCase):
    stats = {
        "extraordinary_total": 7, "extraordinary_live": 4,
        "extraordinary_404": 1, "extraordinary_unchecked": 2,
        "extraordinary_by_year": {"2024": 7},
        "gazettes_total": 3, "gazettes_live": 2,
        "gazettes_404": 0, "gazettes_unchecked": 1,
        "gazettes_by_year": {2025: 3},
        "gazette_issues_total": 2,
    }

    def report(self, fmt):
        output = io.StringIO()
        with patch.object(sys, "argv", ["scraper.py", "report", "--format", fmt]), \
                patch.object(scraper, "init_db"), \
                patch.object(scraper, "get_stats", return_value=self.stats), \
                redirect_stdout(output):
            scraper.main()
        return output.getvalue()

    def test_csv_has_one_row_per_table(self):
        rows = list(csv.reader(io.StringIO(self.report("csv"))))
        self.assertEqual(rows, [
            ["table", "total", "live", "deleted_404", "unchecked"],
            ["extraordinary", "7", "4", "1", "2"],
            ["gazettes", "3", "2", "0", "1"],
            ["gazette_issues", "2", "", "", ""],
        ])

    def test_json_and_text_keep_yearly_counts(self):
        stats = json.loads(self.report("json"))
        self.assertEqual(stats["gazettes_by_year"], {"2025": 3})
        text = self.report("text")
        self.assertIn("TN GAZETTE DATABASE REPORT", text)
        self.assertIn("2024: 7", text)
        self.assertIn("2025: 3", text)
