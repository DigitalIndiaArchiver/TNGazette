"""Offline checks for the Daily TN pages and archive."""

import json
import sys
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import patch

from scripts import build_daily


class TestDailyCounts(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.docs = root / "daily"
        self.docs.mkdir()
        self.cache = root / "sources.json"
        paths = patch.multiple(
            build_daily, DATA=root, DAILY_DOCS=self.docs, CACHE=self.cache,
            STATE_PATH=root / "state.json", SENT_PATH=root / "sent.json",
            DIGEST_PATH=root / "digest.json")
        paths.start()
        self.addCleanup(paths.stop)
        self.feeds = {s: [] for s in build_daily.ORDER}

    def build(self, *args):
        self.cache.write_text("SOURCES_JSON_BEGIN\n" + json.dumps(self.feeds)
                              + "\nSOURCES_JSON_END", encoding="utf-8")
        with patch.object(sys, "argv", ["build_daily.py", *args]):
            self.assertEqual(build_daily.main(), 0)
        return (self.docs / f"{date.today()}.html").read_text(encoding="utf-8")

    def test_pending_rows_count_toward_header_on_repeat_run(self):
        self.feeds["seco"] = [{"URL": "https://example.org/a"},
                              {"URL": "https://example.org/b"}]
        self.feeds["gcc_cr"] = [{"URL": "https://example.org/c"}]
        self.build()
        page = self.build()  # No fresh rows, three still awaiting delivery.
        self.assertEqual(page.count("<li>"), 3)
        self.assertIn("3 new document(s) across 2 source(s)", page)

    def test_index_counts_each_day_including_empty_days(self):
        yesterday = date.today() - timedelta(days=1)
        (self.docs / f"{yesterday}.html").write_text(
            "<ul><li>A</li><li>B</li></ul>", encoding="utf-8")
        self.build()
        index = (self.docs / "index.html").read_text(encoding="utf-8")
        for day, count in [(date.today(), 0), (yesterday, 2)]:
            self.assertIn(f'{day.strftime("%d %b %Y")}</a> — {count} item(s)', index)

    def test_baseline_inventory_is_displayed_but_not_queued(self):
        self.feeds["seco"] = [{"URL": "https://example.org/a"}]
        page = self.build("--init")
        self.assertIn("1 document(s) across 1 source(s)", page)
        digest = json.loads(build_daily.DIGEST_PATH.read_text(encoding="utf-8"))
        self.assertEqual(digest["urls"], [])
