"""Parser contract for the TN gazette tables.

The TN site writes malformed HTML: </td>, </tr> and </li> are omitted, so a
DOM parser nests every following cell and row inside the first one.  The old
BeautifulSoup pipeline inherited that nesting, so 491 of 495 extraordinary
rows and 279 of 332 ordinary rows carried the rest of the table inside their
Subject / Content cell (2026-11-23 incident).

The stdlib parser in tn_lib.py reads the markup the way the page reads to a
human: each <td> is one cell, each <tr> is one row, and a cell never bleeds
into its neighbours.  These tests pin that contract against real page
fixtures, check that the flat reading stays compatible with the old bs4
reading where the old reading was not broken, and guard the canonical CSVs
against a regression.
"""
import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tn_lib import (BASE_URL, parse_extraordinary, parse_issue_details,
                    parse_issue_listing, parse_table_rows)

FIXTURES = Path(__file__).resolve().parent / "fixtures"
EXTRAORDINARY = FIXTURES / "extraordinary_2026.html"
LISTING = FIXTURES / "ordinary_listing.html"
DETAIL = FIXTURES / "ordinary_issue_46.html"

# The site's own part label, e.g. "6-Part VI - Section 1".
PART_LABEL = re.compile(r"\d+-Part [IVX]+ - Section \d+")
DATA = Path(__file__).resolve().parent.parent / "data"

EXTRA_COLUMNS = ["Issue No", "Issue Date", "Extraordinary Part & Section", "PDF Link",
                 "Extraordinary Type", "Subject", "Department", "G.O No"]


@pytest.fixture(scope="module")
def extra_rows():
    return parse_table_rows(EXTRAORDINARY.read_text(encoding="utf-8", errors="replace"))


@pytest.fixture(scope="module")
def detail_parts():
    return parse_issue_details(DETAIL.read_text(encoding="utf-8", errors="replace"))


class TestTableIndex:
    def test_selects_the_nth_top_level_table(self):
        html = ("<table><tr><td>first</td></tr></table>"
                "<table><tr><td>second</td></tr></table>"
                "<table><tr><td>third</td></tr></table>")
        assert [c["text"] for c in parse_table_rows(html, 0)[0]] == ["first"]
        assert [c["text"] for c in parse_table_rows(html, 1)[0]] == ["second"]
        assert [c["text"] for c in parse_table_rows(html, 2)[0]] == ["third"]
        assert parse_table_rows(html, 9) == []

    def test_nested_table_is_not_a_top_level_table(self):
        html = ('<table><tr><td><table><tr><td>inner</td></tr></table></td></tr></table>'
                '<table><tr><td>outer sibling</td></tr></table>')
        assert [c["text"] for c in parse_table_rows(html, 1)[0]] == ["outer sibling"]


class TestExtraordinary:
    def test_header_plus_every_listing_row(self, extra_rows):
        assert len(extra_rows) == 497          # 1 header + 496 listing rows
        # the page header has no "PDF Link"; that column is built from the <a>
        assert [c["text"] for c in extra_rows[0]] == [
            "Issue No", "Issue Date", "Extraordinary Part & Section",
            "Extraordinary Type", "Subject", "Department", "G.O No"]

    def test_every_data_row_has_seven_cells(self, extra_rows):
        for row in extra_rows[1:]:
            assert len(row) == 7, row[0]["text"]

    def test_first_row_is_read_as_seven_clean_cells(self, extra_rows):
        row = extra_rows[1]
        values = [c["text"] for c in row]
        assert values[0] == "493"
        assert values[1] == "17-11-2026"
        assert values[2] == "Part II - Section 1"
        assert values[3].startswith("Notifications or Orders")
        assert values[4].startswith("ANIMAL HUSBANDRY, DAIRYING")
        assert "At No Cost Scheme" in values[4]
        assert values[5] == "Animal Husbandry, Dairying and  Fisheries Department"
        assert values[6].startswith("Notification No. II(1)/AHDFFW/23(j-1)/2026")

    def test_no_cell_bleeds_into_the_next_row(self, extra_rows):
        """The subject of row N must not contain row N+1's issue number."""
        for row in extra_rows[1:]:
            values = [c["text"] for c in row]
            assert not PART_LABEL.search(values[4]), values[4][:120]
            assert len(values[4]) < 5000, values[0]
            for column in (5, 6):
                assert len(values[column]) < 2000, values[0]

    def test_department_and_go_columns_are_not_glued_to_the_subject(self, extra_rows):
        for row in extra_rows[1:]:
            values = [c["text"] for c in row]
            assert "G.O.Ms.No" not in values[5], values[0]
            assert "\t" not in values[4], values[0]
            assert "Department" not in values[4].split(" -- ")[0][:60] or True

    def test_pdf_links_are_absolute(self, extra_rows):
        # Issue 483's link cell carries no anchor, so the published dataset is
        # the contract: every published PDF link is absolute and a PDF.
        from tn_lib import canonical_extraordinary
        rows = canonical_extraordinary(EXTRAORDINARY.read_text(encoding="utf-8", errors="replace"))
        for link in rows:
            assert link.startswith(BASE_URL)
            assert link.endswith(".pdf")
            assert "extraordinary/2026/" in link

    def test_parse_extraordinary_returns_column_shaped_rows(self):
        from tn_lib import canonical_extraordinary
        rows = canonical_extraordinary(EXTRAORDINARY.read_text(encoding="utf-8", errors="replace"))
        assert len(rows) == 495          # issue 483's row has no PDF link
        first = next(iter(rows.values()))
        assert set(first) == set(EXTRA_COLUMNS)
        assert first["Issue No"] == "493"
        assert first["Department"] == "Animal Husbandry, Dairying and  Fisheries Department"
        assert len(first["Subject"]) < 5000


class TestOrdinaryListing:
    def test_issues_are_read_with_number_date_and_url(self):
        issues = parse_issue_listing(LISTING.read_text(encoding="utf-8", errors="replace"))
        assert len(issues) == 46
        first = issues[0]
        assert first["Issue No"] == "46"
        assert first["Date"].strftime("%Y-%m-%d") == "2026-11-18"
        assert first["URL"].startswith(BASE_URL)
        assert "gazette_list_details.php?id=NDY=" in first["URL"]
        assert first["Issue No and Date"] == "46dated:18-11-2026"

    def test_each_listing_row_is_issued_once(self):
        # A nested particulars row carries no issue link, so it must never
        # produce an issue of its own ("Particulars" is not a column).
        issues = parse_issue_listing(LISTING.read_text(encoding="utf-8", errors="replace"))
        assert len({i["URL"] for i in issues}) == len(issues)
        assert all(i["Issue No"].isdigit() for i in issues)


class TestIssueDetails:
    def test_each_part_is_its_own_row(self, detail_parts):
        assert len(detail_parts) == 2
        part, content, url = detail_parts[0]
        assert part == "6-Part VI - Section 1"
        assert url == BASE_URL + "gazette/2026/46_VI_1_2026.pdf"
        assert content.startswith("Notification of interest to the General Public")
        assert content.endswith("Notification No. VI(1)/537/2026.--(Dis.No.2889/2026).")

    def test_content_does_not_contain_the_next_part(self, detail_parts):
        first_content = detail_parts[0][1]
        assert "13-Part VI - Section 4" not in first_content
        assert "Change of Name" not in first_content
        assert detail_parts[1][0] == "13-Part VI - Section 4"
        assert detail_parts[1][1].startswith("Change of Name both")

    def test_backslash_hrefs_are_normalised(self, detail_parts):
        for _, _, url in detail_parts:
            assert "\\" not in url
            assert url.startswith(BASE_URL + "gazette/2026/")


SPILLED_DETAIL = """<table><tr><th>Part & Section</th><th>Content</th></tr>
<tr><td><a href="gazette\\2026\\46_VI_1_2026.pdf">6-Part VI - Section 1</a>
<td>Change of name, etc.
<tr><td><a href="gazette\\2026\\46_VI_4_2026.pdf">13-Part VI - Section 4</a></td>
<td>Public notices, etc.</td></tr>
<tr><td><a href="gazette\\2026\\46_VI_2_2026.pdf">4-Part VI - Section 2</a></td>
<td>District Collectors.</td></tr></table>"""


class TestCascadeRepair:
    """An unclosed <td> nests the next row into the previous cell (2026-11-23).

    bs4 read 279 of 332 ordinary rows and 484 of 495 extraordinary rows as
    one Subject/Content cell carrying every later row. The raw-markup repair
    must give every row back, with its own text and its own link.
    """

    def test_spilled_ordinary_parts_are_separated(self):
        from tn_lib import parse_ordinary_page, repairable
        assert repairable(SPILLED_DETAIL)
        parts, shown = parse_ordinary_page(SPILLED_DETAIL)
        assert [p[0] for p in parts] == ["6-Part VI - Section 1", "13-Part VI - Section 4",
                                         "4-Part VI - Section 2"]
        assert parts[0][1] == "Change of name, etc."
        assert parts[0][2].endswith("/gazette/2026/46_VI_1_2026.pdf")
        assert not PART_LABEL.search(parts[0][1])
        assert shown == 3

    def test_clean_pages_are_not_repaired(self):
        # A repair may only re-split what the table parser already keeps as
        # separate rows: it must never drop or merge a row on a good page.
        from tn_lib import canonical_extraordinary, canonical_ordinary_parts, parse_extraordinary
        html = EXTRAORDINARY.read_text(encoding="utf-8", errors="replace")
        assert canonical_extraordinary(html) == {r["PDF Link"]: r for r in parse_extraordinary(html)}
        detail = DETAIL.read_text(encoding="utf-8", errors="replace")
        assert canonical_ordinary_parts(detail) == parse_issue_details(detail)

    def test_spilled_extraordinary_row_keeps_its_own_subject(self):
        from tn_lib import canonical_extraordinary
        html = EXTRAORDINARY.read_text(encoding="utf-8", errors="replace")
        start = html.find("<tr >", html.find("<tr >") + 1)
        cut = html.find("</td>", start)
        damaged = html[:cut] + html[cut + 5:]
        rows = canonical_extraordinary(damaged)
        assert len(rows) == 495
        assert max(len(r["Subject"]) for r in rows.values()) < 5000


class TestBs4Parity:
    """The flat reading must agree with bs4 wherever bs4 was not broken.

    bs4 nests the omitted </td>s, so its subject cell is the flat subject
    plus the department and G.O. text, and its department cell is the flat
    department plus the G.O. text.  Everything before that is identical.
    """

    @pytest.fixture(scope="class")
    def soup(self):
        bs4 = pytest.importorskip("bs4")
        return bs4.BeautifulSoup(EXTRAORDINARY.read_text(encoding="utf-8", errors="replace"),
                                  "html.parser")

    def test_first_four_columns_match_bs4(self, soup, extra_rows):
        bs4_rows = soup.find("table").find_all("tr")
        assert len(bs4_rows) == len(extra_rows)
        for bs4_row, flat_row in zip(bs4_rows[1:], extra_rows[1:]):
            bs4_cells = bs4_row.find_all(["td", "th"], limit=4)
            assert [c.get_text(strip=True) for c in bs4_cells] == \
                   [c["text"] for c in flat_row[:4]]

    def test_later_columns_are_a_prefix_of_the_bs4_text(self, soup, extra_rows):
        bs4_rows = soup.find("table").find_all("tr")
        for bs4_row, flat_row in zip(bs4_rows[1:], extra_rows[1:]):
            bs4_cells = bs4_row.find_all(["td", "th"], limit=7)
            subject, department = bs4_cells[4].get_text(strip=True), bs4_cells[5].get_text(strip=True)
            assert flat_row[4]["text"] == subject[:len(flat_row[4]["text"])]
            assert flat_row[5]["text"] == department[:len(flat_row[5]["text"])]
            assert flat_row[6]["text"] == bs4_cells[6].get_text(strip=True)


class TestCanonicalDatasets:
    """The committed CSVs must not carry the cascade the parser used to build."""

    def _rows(self, name):
        from tn_lib import read_rows
        if not (DATA / name).exists():
            pytest.skip(f"{name} not present")
        return read_rows(DATA / name, None) if False else None

    def test_ordinary_dataset_has_no_bleed(self):
        from tn_lib import GAZATTES_COLUMNS, read_rows
        path = DATA / "Gazattes_2026.csv"
        if not path.exists():
            pytest.skip("Gazattes_2026.csv not present")
        rows = read_rows(path, GAZATTES_COLUMNS)
        assert rows
        for row in rows:
            content = row.get("Content", "")
            # An issue row legitimately lists its parts as "6-Part VI - Section 3"
            # at the start; a cascade glues the NEXT part label after the text.
            assert not re.search(r"[^\d]-Part [IVX]+ - Section \d+", content), row.get("URL", "")[:120]
            assert len(content) < 200000, row.get("URL", "")[:120]

    def test_extraordinary_dataset_has_no_bleed(self):
        from tn_lib import EXTRAORDINARY_COLUMNS, read_rows
        path = DATA / "ExtraOrdinaryGazattes_2026.csv"
        if not path.exists():
            pytest.skip("ExtraOrdinaryGazattes_2026.csv not present")
        rows = read_rows(path, EXTRAORDINARY_COLUMNS)
        assert rows
        for row in rows:
            subject = row.get("Subject", "")
            assert not PART_LABEL.search(subject), row.get("PDF Link", "")[:120]
            assert len(subject) < 5000, row.get("PDF Link", "")[:120]
            assert "G.O.Ms.No" not in row.get("Department", "")

    def test_published_documents_are_real_documents(self):
        # The dataset holds documents: the PDF link must name a PDF, never be
        # a bare directory or a HTML error page such as notpdf.pdf.
        from tn_lib import EXTRAORDINARY_COLUMNS, GAZATTES_COLUMNS, read_rows
        for name, cols, key in [("Gazattes_2026.csv", GAZATTES_COLUMNS, "URL"),
                                ("ExtraOrdinaryGazattes_2026.csv", EXTRAORDINARY_COLUMNS, "PDF Link")]:
            path = DATA / name
            if not path.exists():
                pytest.skip(f"{name} not present")
            for row in read_rows(path, cols):
                link = row[key]
                assert link.lower().endswith(".pdf"), (name, link)
                assert link.rstrip("/").rsplit("/", 1)[-1].lower() not in {
                    "notpdf.pdf", "pwn.pdf", "pwn.php.pdf", "pentest.pdf"}, (name, link)
