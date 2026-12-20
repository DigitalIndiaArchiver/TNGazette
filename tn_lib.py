"""Shared helpers for TN Gazette scrapers.

Pure parsing/merging functions plus one standard-library HTTP getter, so the
vantage-side fetcher needs nothing installed beyond Python itself.
"""
import base64
import re
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser

# This host's interpreter can answer module-level re.search with a digit
# class misread (and drop datetime.strptime); re_guard repairs both when it
# does, and is a no-op elsewhere. See AGENTS.md (2026-11-30, interpreter).
try:
    import re_guard
    re_guard.install([(r"(20[0-9])", "20x", False), (r"(20[0-9])", "a2024b", True),
                      (r"[0-9]", "x", False), (r"([0-9]{2}-[0-9]{4})", "a24-2024b", True)])
except ImportError:
    pass                     # CI and other machines: nothing to repair

BASE_URL = "https://www.stationeryprinting.tn.gov.in/"
USER_AGENT = "TNGazette Archiver (github.com/DigitalIndiaArchiver/TNGazette)"


def today_ist():
    """Today in Chennai. Every year file, issue date and alert window is IST;
    the host clock is UTC, so 00:00-05:29 UTC is already a new day there."""
    return datetime.now(timezone(timedelta(hours=5, minutes=30))).date()

GAZATTES_COLUMNS = [
    "Part", "Content", "URL", "Date", "Issue", "Deleted",
    "Archived URL", "Archived Date",
]
ISSUES_COLUMNS = ["Issue No", "Issue No and Date", "Date", "URL"]
LEGACY_ISSUES_COLUMNS = ["", "Issue No and Date", "Particulars", "URL"]
EXTRAORDINARY_COLUMNS = [
    "Issue No", "Issue Date", "Extraordinary Part & Section", "PDF Link",
    "Extraordinary Type", "Subject", "Department", "G.O No",
]

PART_LABEL = re.compile(r"\d+-Part [IVX]+ - Section \d+")
# The site's own part label, optionally followed by the glued-on part name
# ("13-Part VI - Section 4Change of Names and Notices"). Only the next part
# label is unambiguous; the part name is kept on the spilling row.
PART_SPLIT = re.compile(r"(?=\d+-Part [IVX]+ - Section \d+)")
MAX_REPAIR_CYCLES = 12

# One row of an extraordinary listing before any grader has run, in the site's
# own field order: issue, date, part label, PDF, type, subject, department,
# G.O. text. Each field is "tail of row i followed by the whole of rows i+1..N".
# A top-graded "Subject" cell once spread every later row over 215 KB.
EXTRA_FIELDS = ("Issue No", "Issue Date", "Extraordinary Part & Section",
                "PDF Link", "Extraordinary Type", "Subject", "Department",
                "G.O No")
# The fields that carry the next row's text in a grading. The others (same
# date, same type, a link built from the issue number) repeat from row to
# row, so their ends say nothing about where a row began.
UNIQUE_FIELDS = ("Subject", "Department", "G.O No")
# "DD-MM-YYYY" as the site writes dates. EXTRA_DATE finds one anywhere in a
# cell; ISSUE_DATE finds an issue number followed straight by the date the
# next row started inside the cell. That glued case is widened one run of
# digits at a time in _issue_split, so a boundary such as 423|24-12-2024
# needs no assertion on the digit before it (the host's 3.12.1 misclassifies
# \d and ignores a lookbehind in exactly these spots).
# This host's 3.12.1 sometimes answers a fresh re.compile(pattern).search()
# of a digit class as if any string of that length matched (it wrongly reads
# as a no-op). The same compile answers correctly in the same process, so the
# match goes through a helper bound to re.compile rather than re's cached
# module-level search.
_compile = re.compile


def _matches(pattern, text):
    """True when ``pattern`` occurs in ``text`` on this host (see _compile)."""
    return _compile(pattern).search(text) is not None


# A date the site appends twice within a short span (its receiver's stamp,
# then the line's own date), and a prose date ("dated 22-02-2024").
DOUBLE_DATE = re.compile(r"([0-9]{2}-[0-9]{2}-[0-9]{4}).{0,60}?\1")
PROSE_DATE = re.compile(r"dated [0-9]{2}-[0-9]{2}-[0-9]{4}")
SUBJECT_LIMIT = 5000      # the limit tests and the guard already enforce


def b64_year(year):
    """Encode a year the way the redesigned site does in ?id= params."""
    return base64.b64encode(str(year).encode()).decode()


def listing_url(year):
    """Ordinary gazette issue listing URL (latest ~38 issues, year-agnostic)."""
    return f"{BASE_URL}gazette.php?id={b64_year(year)}"


def norm_href(href):
    """Normalize a PDF/list link href from the redesigned site to an absolute URL.

    Handles backslash path separators ('gazette\\\\2026\\\\x.pdf'), leading-slash
    relative paths, absolute passthrough, and empty/None values.
    """
    if not href:
        return ""
    href = str(href).strip()
    if not href:
        return ""
    if href.startswith(("http://", "https://")):
        return href
    return BASE_URL + href.replace("\\", "/").lstrip("/")


def split_issue_text(text):
    """Split an issue cell like '38 dated:23-09-2026' into (issue_no, date_str).

    Returns (issue_no, '') when the 'dated:' marker is missing or the date
    does not parse as %d-%m-%Y. Returns ('', '') for empty/None input.
    """
    if not text:
        return "", ""
    s = str(text).strip()
    if "dated:" not in s:
        return s, ""
    issue_no, _, date_part = s.partition("dated:")
    issue_no = issue_no.strip().rstrip("-").strip()
    date_str = date_part.strip()
    try:
        datetime.strptime(date_str, "%d-%m-%Y")
    except ValueError:
        return issue_no, ""
    return issue_no, date_str


def parse_table_rows(html, table_index=0):
    """Parse the cells of the Nth top-level <table> in ``html`` with the
    standard library only, so the vantage-side fetcher needs nothing installed
    beyond Python itself (ocitwo lost its pip packages in an OS upgrade once
    and the whole pipeline stalled; see AGENTS.md, 2026-11-23 incident).

    Returns ``[row, ...]``; a row is ``[cell, ...]``; a cell is a dict with
    ``text`` (str), ``href`` (first <a href> inside the cell, "" when absent)
    and ``has_a`` (bool - an anchor without href still counts as an anchor).
    ``text`` reproduces BeautifulSoup's ``get_text(strip=True)`` on this
    site's markup - every text chunk is stripped and the chunks are joined
    with no separator - so the datasets do not churn when switching parsers.
    Header rows (<th>) are returned too; callers skip what they do not need.

    The site omits </td>, </tr> and </li> routinely, so a new <td>/<tr>/<table>
    implicitly closes whatever is open, and a missing </table> is closed at
    the end of input. Tables nested inside a cell contribute their text and
    anchors to that cell (as bs4's recursive find would) but not their rows.
    """
    if isinstance(html, bytes):
        html = html.decode("utf-8", errors="replace")
    parser = _TableParser(table_index)
    parser.feed(html)
    parser.close()
    parser.finish()   # a missing </table> must not drop the last open row
    return parser.rows


class _TableParser(HTMLParser):
    def __init__(self, table_index):
        super().__init__(convert_charrefs=True)
        self.table_index = table_index
        self.rows = []
        self._depth = 0        # <table> nesting depth
        self._top_count = 0    # number of top-level <table> elements seen
        self._target = None    # depth of the chosen table, once entered
        self._done = False
        self._row = None
        self._chunks = None
        self._href = None
        self._has_a = False

    def _close_cell(self):
        if self._chunks is None:
            return
        # Plain dict, no raw markup: the repair paths use the anchors stored
        # below, and ~500 rows each holding their whole table's HTML was
        # hundreds of megabytes of churn on every read.
        self._row.append({"text": "".join(self._chunks), "href": self._href or "",
                          "has_a": self._has_a})
        self._chunks = None
        self._href = None
        self._has_a = False

    def _close_row(self):
        self._close_cell()
        if self._row is not None:
            self.rows.append(self._row)
            self._row = None

    def finish(self):
        self._close_row()

    def _in_cell(self):
        return self._chunks is not None and not self._done

    def handle_starttag(self, tag, attrs):
        if tag == "table":
            if self._depth == 0:
                self._top_count += 1
                if self._target is None and self._top_count - 1 == self.table_index:
                    self._target = self._depth + 1
            self._depth += 1
            return
        if self._done or self._target is None:
            return
        if tag == "tr" and self._depth == self._target:
            self._close_row()
            self._row = []
        elif tag in ("td", "th") and self._depth == self._target:
            self._close_cell()
            if self._row is None:
                self._row = []
            self._chunks = []
            self._href = None
            self._has_a = False
        elif tag == "a" and self._in_cell() and not self._has_a:
            self._has_a = True
            self._href = dict(attrs).get("href") or ""

    def handle_endtag(self, tag):
        if tag == "table":
            if self._target is not None and self._depth == self._target:
                self._close_row()
                self._done = True
            self._depth = max(self._depth - 1, 0)
            return
        if self._done or self._target is None:
            return
        if tag == "tr" and self._depth == self._target:
            self._close_row()
        elif tag in ("td", "th") and self._depth == self._target:
            self._close_cell()

    def handle_data(self, data):
        if not self._in_cell():
            return
        chunk = data.strip()
        if chunk:
            self._chunks.append(chunk)


def parse_issue_listing(html):
    """Ordinary-gazette listing page -> [{Issue No, Issue No and Date, Date, URL}].

    ``Date`` is a datetime. Rows without an issue link (the nested
    particulars rows) and rows whose text does not carry ``dated:DD-MM-YYYY``
    are skipped, as are duplicate detail URLs.
    """
    issues, seen = [], set()
    for row in parse_table_rows(html)[1:]:
        if len(row) < 2 or not row[0]["has_a"]:
            continue
        issue_no, date_str = split_issue_text(row[0]["text"])
        detail_url = norm_href(row[0]["href"])
        if not issue_no or not date_str or not detail_url or detail_url in seen:
            continue
        try:
            issue_date = datetime.strptime(date_str, "%d-%m-%Y")
        except ValueError:
            continue
        seen.add(detail_url)
        issues.append({"Issue No": issue_no, "Issue No and Date": row[0]["text"],
                       "Date": issue_date, "URL": detail_url})
    return issues


def parse_issue_details(html):
    """Issue detail page -> [(Part, Content, PDF URL)], skipping rows without a link."""
    rows = []
    for row in parse_table_rows(html)[1:]:
        if len(row) < 2 or not row[0]["has_a"]:
            continue
        rows.append((row[0]["text"], row[1]["text"], norm_href(row[0]["href"])))
    return rows


def parse_extraordinary(html):
    """Extraordinary listing page -> [dict(EXTRAORDINARY_COLUMNS)] (7+ column rows)."""
    out = []
    for row in parse_table_rows(html)[1:]:
        if len(row) < 7:
            continue
        pdf_link = row[2]["href"] if row[2]["has_a"] else ""
        if pdf_link and not pdf_link.startswith("http"):
            pdf_link = BASE_URL + pdf_link.lstrip("/")
        values = [row[0]["text"], row[1]["text"], row[2]["text"], pdf_link,
                  row[3]["text"], row[4]["text"], row[5]["text"], row[6]["text"]]
        out.append(dict(zip(EXTRAORDINARY_COLUMNS, values)))
    return out


class _CellBlockParser(HTMLParser):
    """Split the HTML inside one table cell into part blocks.

    A detail-table cell can end with an *unclosed* <a> / <td> / <tr>; the
    following row's markup then nests inside it, and the stdlib table parser
    (rightly) reads that as one cell carrying every later part. This parser
    only tracks that one cell and starts a new block whenever a tag is
    implicit-closed: a <td>/<tr> while a cell is open, or a <table> while a
    row is open. Nested <table> contents are skipped like bs4 does.
    """

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.blocks = []
        self._chunks = []
        self._cell = False
        self._row = False
        self._depth = 0
        self._skip = 0

    def _break(self):
        text = "".join(c.strip() for c in self._chunks)
        if text:
            self.blocks.append(text)
        self._chunks = []

    def handle_starttag(self, tag, attrs):
        if tag == "table":
            if self._row:
                self._break()
                self._cell = self._row = False
            elif self._cell:
                self._break()
                self._cell = False
                self._skip += 1
            self._depth += 1
        elif self._skip:
            return
        elif tag == "tr":
            if self._cell:
                self._break()
                self._cell = False
            self._row = True
        elif tag in ("td", "th"):
            if self._cell:
                self._break()
            self._cell = True
            self._row = False

    def handle_endtag(self, tag):
        if tag == "table":
            self._depth = max(self._depth - 1, 0)
            if not self._depth and self._skip:
                self._skip -= 1
        elif self._skip:
            return
        elif tag in ("td", "th"):
            if self._cell:
                self._break()
            self._cell = self._row = False
        elif tag == "tr":
            if self._cell:
                self._break()
            self._cell = self._row = False

    def handle_data(self, data):
        if self._cell and not self._skip:
            chunk = data.strip()
            if chunk:
                self._chunks.append(chunk)

    def finish(self):
        if self._cell:
            self._break()


def split_cell_blocks(html):
    """Text blocks inside one cell's raw HTML, one per implicit-closed part."""
    p = _CellBlockParser()
    p.feed(html if isinstance(html, str) else html.decode("utf-8", errors="replace"))
    p.close()
    p.finish()
    return p.blocks


def repair_row_spill(table_html, n_columns):
    """Re-split rows caused by an unclosed cell in the previous row.

    ``table_html`` is the raw markup of one listing/detail table. Returns
    ``[(raw_row_html, [cell dict, ...]), ...]`` with every row back to
    ``n_columns`` cells. A row that already has ``n_columns`` (or fewer)
    cells is returned untouched. A spilling row is cut at each next part
    label and the tail is appended, in order, to every later row until those
    rows are whole again; whatever remains is its own row, so nothing is lost.
    """
    raw = re.findall(r"<tr\b.*?(?=<tr\b|<table\b|</table\b|\Z)", table_html,
                     re.S | re.I)
    out, pending = [], []
    for row_html in raw:
        cells = _fragment_cells(row_html)
        if pending:
            if not cells:
                continue
            for index in range(min(len(cells), len(pending))):
                pending[index].append(cells[index]["text"])
            cells = cells[len(pending):]
            pending = []
            if not cells:
                continue
        if len(cells) <= n_columns:
            out.append((row_html, cells))
            continue
        victim = cells[n_columns - 1]
        pieces = split_cell_blocks(victim["html"])
        if len(pieces) <= 1:
            out.append((row_html, cells[:n_columns]))
            continue
        rebuilt = cells[:n_columns - 1] + [{"text": pieces[0], "href": victim["href"],
                                            "has_a": victim["has_a"]}]
        out.append((row_html, rebuilt))
        pending = [dict(c, text=p) for c, p in zip(cells[n_columns:], pieces[1:])]
    if pending:
        out.append((raw[-1] if raw else "", pending))
    return out


def _fragment_cells(row_html):
    """[cell dict] inside one <tr>...</tr> fragment (stops at the next <td>)."""
    out = []
    tags = [(m.start(), m.end(), m.group(2).lower(), m.group(1) == "/")
            for m in re.finditer(r"<(/?)t([dh])\b[^>]*>", row_html, re.I)]
    for pos in range(len(tags)):
        end, closing = tags[pos][1], tags[pos][3]
        if closing:
            continue
        stop = len(row_html)
        for _, start, kind, is_closing in tags[pos + 1:]:
            if kind == "d" or (is_closing and kind == "r"):
                stop = start
                break
        inner = row_html[end:stop]
        text = "".join(chunk.strip() for chunk in re.split(r"<[^>]*>", inner))
        href = re.search(r"<a\b[^>]*?\bhref\s*=\s*[\"']?([^\"'\s>]+)", inner, re.I)
        out.append({"text": text, "href": href.group(1) if href else "",
                    "has_a": bool(re.search(r"<a\b", inner, re.I))})
    return out


def table_html(html, table_index=0):
    """Raw markup of the Nth top-level <table> (same selection as parse_table_rows)."""
    html = html.decode("utf-8", errors="replace") if isinstance(html, bytes) else html
    depth, seen, start = 0, 0, None
    for m in re.finditer(r"<(/?)table\b[^>]*>", html, re.I):
        if m.group(1):
            depth -= 1
            if depth == 0 and start is not None:
                return html[start:m.end()]
        else:
            if depth == 0:
                if seen == table_index:
                    start = m.start()
                seen += 1
            depth += 1
    return html[start:] if start is not None else ""


def repairable(html, table_index=0):
    """True when a row's <td> starts before the previous row's cell closed.

    The table parser closes a cell implicitly, so both readings have the same
    row widths; only the markup shows that a link/row was left open and the
    next row was nested instead of starting fresh.
    """
    raw = table_html(html, table_index)
    depth_td = depth_tr = 0
    for m in re.finditer(r"<(/?)t([dr])\b[^>]*>", raw, re.I):
        closing, kind = bool(m.group(1)), m.group(2).lower()
        if kind == "d":
            if not closing and depth_td:
                return True
            depth_td = max(depth_td + (-1 if closing else 1), 0)
        else:
            if not closing and depth_tr:
                return True
            depth_tr = max(depth_tr + (-1 if closing else 1), 0)
    return False


def _repaired_rows(html, table_index=0):
    rows = parse_table_rows(html, table_index)
    if not rows:
        return []
    n = max(len(r) for r in rows)
    return [cells for _, cells in repair_row_spill(table_html(html, table_index), n)]


def canonical_extraordinary(html):
    """Extraordinary listing -> dict(PDF Link -> row), from raw markup.

    Independent of how many rows the accessible parser merged into one: every
    row is cut back to its seven cells first. Columns 0-4 and the PDF link
    are exact under both readings; Subject (4) and Department (5) are whole
    only from the raw markup, so the repair is preferred whenever the table
    shows a cascade.
    """
    if not repairable(html):
        return {r["PDF Link"]: r for r in parse_extraordinary(html)}
    rows = _repaired_rows(html)
    out = {}
    for cells in rows[1:]:
        if len(cells) < 7:
            continue
        pdf = norm_href(cells[2]["href"]) if cells[2]["has_a"] else ""
        out[pdf] = {
            "Issue No": cells[0]["text"], "Issue Date": cells[1]["text"],
            "Extraordinary Part & Section": cells[2]["text"], "PDF Link": pdf,
            "Extraordinary Type": cells[3]["text"], "Subject": cells[4]["text"],
            "Department": cells[5]["text"], "G.O No": cells[6]["text"],
        }
    return out


def canonical_ordinary_parts(html):
    """Issue detail page -> [(Part, Content, PDF URL)] from raw markup."""
    if not repairable(html):
        return parse_issue_details(html)
    out = []
    for cells in _repaired_rows(html)[1:]:
        if len(cells) < 2 or not cells[0]["has_a"]:
            continue
        out.append((cells[0]["text"], cells[1]["text"], norm_href(cells[0]["href"])))
    return out


def visible(html):
    """The text a human sees on a page: tags stripped, chunks joined."""
    if isinstance(html, bytes):
        html = html.decode("utf-8", errors="replace")
    text = re.sub(r"<script\b.*?</script>|<style\b.*?</style>", " ", html,
                  flags=re.S | re.I)
    text = re.sub(r"<[^>]*>", " ", text)
    return " ".join(re.sub(r"\s+", " ", text.replace("&nbsp;", " ")).split())


def visible_rows(html, table_index=0):
    """The table body the final page serves, once the cascade is un-nested.

    On a good page this is the table parser's rows. On a page with an unclosed
    cell, the visible rows are the repaired ones (the parser's own reading
    also *drops* the row that starts the cascade). Used as the reference
    count for the "parsed everything the page shows" check, not as evidence
    of structure: that is what ``repairable`` is for.
    """
    rows = parse_table_rows(html, table_index)
    if not rows or not repairable(html, table_index):
        return rows
    return _repaired_rows(html, table_index)


def parse_ordinary_page(html):
    """Issue detail page -> ([(Part, Content, PDF URL)], distinct parts shown).

    The site can list one PDF under two labels; the dataset holds documents,
    so a page that collapsed rows would show fewer distinct PDFs than rows.
    """
    rows = visible_rows(html)
    shown = len({norm_href(c[0]["href"]) for c in rows[1:] if c and c[0]["has_a"]})
    return canonical_ordinary_parts(html), shown


def parse_extraordinary_page(html):
    """Extraordinary listing -> ({PDF Link: row}, distinct PDFs shown)."""
    rows = visible_rows(html)
    shown = len({norm_href(c[2]["href"]) for c in rows[1:]
                 if len(c) > 2 and c[2]["has_a"]})
    return canonical_extraordinary(html), shown


def read_rows(path, columns):
    """Read a CSV into dicts safely: no field-size cap, no NUL/CR bytes.

    Government gazette rows carry very long Subject cells (some exceed 128 KB,
    which is csv's default per-field limit) and occasional NUL bytes from
    mangled PDF text extraction. Both break naive reads and pandas/parquet
    writes, so normalise here instead of at every call site.

    The cleaning happens *before* parsing: current CPython's csv reader raises
    on a NUL mid-parse, and splitting lines by hand would corrupt any field
    containing a quoted newline. A leading row identical to ``columns`` is
    treated as the header and dropped, so callers get data rows only.
    """
    import csv
    import io

    try:
        csv.field_size_limit(1 << 30)
    except OverflowError:
        csv.field_size_limit(2 ** 31 - 1)

    if not path.exists():
        return []
    text = path.read_text(encoding="utf-8", errors="replace")
    text = text.replace("\x00", "").replace("\r\n", "\n").replace("\r", "\n")
    out = []
    for raw in csv.reader(io.StringIO(text)):
        if not raw or not any(cell.strip() for cell in raw):
            continue
        # Only the header comparison is whitespace-insensitive: a published
        # cell must come back exactly as scraped, or every re-read of a legacy
        # file would rewrite (and re-escape) it - the old writer quoted "
        # entities, and that whitespace difference must not be "fixed" here.
        values = list(raw)
        if not any(cell.strip() for cell in values):
            continue
        if [cell.strip() for cell in values] == list(columns):
            continue  # header row
        out.append(dict(zip(columns, values)))  # extra cells beyond the header are dropped
    return out


def write_rows(path, columns, rows):
    """Write dicts as CSV with the header row, mirroring read_rows hygiene.

    Strips NUL/CR from every cell and quotes properly so very long Subject
    cells survive round-trips. Writes only if content changed, so pipeline
    steps can use mtime-based "anything new?" checks.
    """
    import csv
    import io

    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(list(columns))
    for r in rows:
        w.writerow([
            str(r.get(c) or "").replace("\x00", "").strip() for c in columns])
    data = buf.getvalue()
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists() and path.read_text(encoding="utf-8") == data:
        return False
    path.write_text(data, encoding="utf-8")
    return True


def merge_by_key(existing, fresh, key):
    """Union two row lists on `key`, preferring rows already on disk.

    Scrapers that rewrite a year file must not lose history when the
    source's listing window shrinks (the redesigned TN site only exposes
    recent issues). On-disk rows win so accumulated metadata such as
    Wayback columns survives.
    """
    seen = set()
    merged = []
    for row in existing + fresh:
        k = (row.get(key) or "").strip()
        if not k:
            # Rows without a usable key must never collapse into one another.
            merged.append(row)
            continue
        if k in seen:
            continue
        seen.add(k)
        merged.append(row)
    return merged


def _issue_split(text):
    """("423", "24-12-2024") when ``text`` is a csv Issue No that ran on into
    the next row's issue and date, else None.

    The cut whose date is valid says where that next issue begins. A plain
    issue number has none; dotted reference text ("R.O.C. 215/RG/2024") can
    look like 215-20-24, but never with a month and day that parse.
    """
    text = str(text or "").strip()
    if len(text) < 12:
        return None
    end = len(text)
    while end >= 1:
        if _is_date(text[end:]):
            head = text[:end]
            for cut in range(0, len(head)):
                if _is_date(head[cut:] + text[end:]):
                    return head[:cut], head[cut:] + text[end:]
        end -= 1
    return None


def _strip_cascade(markup: str, nxt: str, own_go: str, allow_markers: bool = True):
    """Split one row out of a grading cell: (this row's value, the rest).

    Returns ``None`` when the cell shows no row boundary. Boundaries, in
    priority order: a later row's own line protocol (``_line_starts``);
    the next row's whole value, when this cell contains it (the last
    occurrence: a cell that repeats itself before it must not stop early);
    and this row's own G.O. text ending where the next row's text begins.
    """
    markers = _line_starts(markup) if allow_markers else []
    if markers:
        # A cell can begin with a sliver left by an earlier cut (a stray
        # digit then a second row protocol); take the first protocol that
        # still leaves a row's worth of text.
        at = next((m for m in markers if len(markup[:m].strip()) >= 10), None)
        if at is not None:
            value = markup[:at]
            if value and value[-1].isdigit():
                # Drop the next row's issue number (may have many digits)
                # that sits directly before its date anchor.
                value = value.rstrip("0123456789")
            return value, nxt_value_past(markup[len(value):], nxt)
    cut = None
    if nxt and nxt in markup:
        at = markup.find(nxt)
        rep = None
        while True:
            later = markup.find(nxt, at + 1)
            if later < 0:
                break
            # The next row's text recurring after some text of this row
            # that does not end a clause ("…fill Vacancies … Biennial
            # Elections to fill Vacancies…") is prose, not the boundary.
            if not markup[at + len(nxt):later].strip() or markup[at:later].rstrip()[-1:] in ".,;:)]":
                at = later
            else:
                rep = later            # prose ends in a word: boundary follows
                break
        cut = at if rep is None else rep
    if allow_markers and own_go and nxt and nxt in markup:
        # The row's own G.O. text is the last thing that distinguishes it:
        # its cell ends where the next row's text begins.
        cut = markup.find(nxt)
    if cut is None and own_go and own_go.startswith("Bill") \
            and markup.endswith(own_go[-40:]):
        cut = len(markup)                     # a Bills row is its own G.O.
    if cut is None or cut <= 0 or cut >= len(markup):
        # A cut at either end leaves this row nothing (a cell that is
        # exactly the next row's text), or cuts nothing.
        return None
    return markup[:cut], nxt_value_past(markup[cut:], nxt)


def nxt_value_past(rest: str, nxt: str) -> str:
    """``rest`` with one leading copy of the next row's value removed."""
    return rest[len(nxt):] if nxt and rest.startswith(nxt) else rest


def _occurrences(text: str, needle: str):
    """Every start index of ``needle`` in ``text``."""
    out, at = [], text.find(needle)
    while at >= 0:
        out.append(at)
        at = text.find(needle, at + 1)
    return out


def _all_starts(text: str, needle: str):
    """Every index where ``needle`` occurs in ``text`` (line-locked, exact)."""
    out, start = [], text.find(needle)
    while start >= 0:
        out.append(start)
        start = text.find(needle, start + 1)
    return out


def _line_starts(markup: str):
    """Positions where a later row's own text may begin inside a cell.

    A later row starts with its issue number and date and goes on with its
    part label: "...2024.42831-12-2024Part VI - Section 1". The date's own
    start is the anchor (it is what a row's own text never contains).
    """
    # The row number before the next date ("Aandu-2054102-01-2024Part")
    # belongs to the next row and starts this boundary; the date itself is
    # passed too, for a row whose number was lost in an earlier cut.
    return sorted({m.start() for m in re.finditer(
        r"[0-9]{2}-[0-9]{2}-20[0-9]{2}(?=Part )", markup)})


def unspill_extraordinary(rows):
    """Undo a top-graded cascade in extraordinary rows; order and keys stay.

    The 2026-11-23 incident graded the table from the top, so in each row
    field *f* held "tail of row i" + "rows i+1..N written out in full".
    Walking the file from its last row (always whole), each earlier row is
    recovered field by field from the row after it: that row has already
    been rebuilt, so its own value marks where this row's text stops. Rows
    that a round cannot split (a field that repeats from row to row, or a
    boundary hidden inside a duplicated value) are tried again next round,
    against their rebuilt successor, so no field needs more than one line
    of trust. A clean file comes back unchanged; whatever remains is
    reported by ``cascade_problems``, never guessed at.
    """
    rows = [dict(r) for r in rows]
    # Pass 1: the cells that carry the row protocols (see _strip_cascade),
    # whose boundary is unambiguous. Pass 2 covers the remaining rows,
    # where a value only repeats (Department), and every cut must fall
    # inside the successor's last key-independent field.
    for allow, fields in ((True, ("G.O No", "Subject")),
                          (False, ("G.O No", "Subject", "Department"))):
        moved = True
        while moved:
            moved = False
            for i in range(len(rows) - 2, -1, -1):
                cur, nxt = rows[i], rows[i + 1]
                own_go = str(cur.get("G.O No") or "")
                for field in fields:
                    value = str(cur.get(field) or "")
                    if not value:
                        continue
                    found = _strip_cascade(value, str(nxt.get(field) or ""),
                                           own_go if field == "G.O No" else "", allow)
                    if found is None and field == "G.O No" and str(nxt.get("G.O No") or ""):
                        # A row's own G.O. can be its last line ("Bill No. 19
                        # of 2024..." for a Bills row), so any tail of the
                        # successor's G.O. also marks where this row stops.
                        after = str(nxt["G.O No"])
                        for size in range(min(len(after), 80), 9, -1):
                            at = value.find(after[:size])
                            if at > 0:
                                # This row's own G.O. ends where the next
                                # row's text begins; take the last place
                                # that (a repeat) fits.
                                end = at
                                while True:
                                    later = value.find(after[:size], end + 1)
                                    if later < 0:
                                        break
                                    end = later
                                found = (value[:end], nxt_value_past(value[end:], after))
                                break
                    if found is None:
                        continue
                    found_value = found[0]
                    if field == "Subject" and not found_value.startswith(value[:len(found_value)]) \
                            and len(found_value) < SUBJECT_LIMIT:
                        continue     # a clean value never starts mid-way in itself
                    if not found_value.startswith(value[:len(found_value)]):
                        continue     # never replace a value with a non-prefix
                    if field in ("Department", "G.O No") and not found_value.strip():
                        continue     # a cell never becomes empty
                    if len(found_value) >= len(value):
                        continue     # a real cut makes the remaining text shorter
                    cur[field] = found_value
                    moved = True
    # A grading carries the same row protocol in every field: where the
    # G.O. cell found the boundary, the Subject must reach the same row
    # start. Where one of the two was left long, the row's text only ends
    # at the date the successor starts with, so take that cut.
    for i in range(len(rows) - 2, -1, -1):
        cur, nxt = rows[i], rows[i + 1]
        subject = str(cur.get("Subject") or "")
        if len(subject) <= SUBJECT_LIMIT or len(str(cur.get("G.O No") or "")) > 300:
            continue
        marked = _strip_cascade(subject, str(nxt.get("Subject") or ""),
                                str(cur.get("G.O No") or ""), False)
        if marked and marked[0].strip():
            cur["Subject"] = marked[0]
    return rows


def _is_go_end(value: str, end: int):
    """True if the next row's line starts at ``end`` in ``value``.

    A row's own G.O. ends its text at a period, and the next row's line
    begins with a number or a capital ("Bill No. 19 of 2024.100-…",
    "…/2024)99-…"); a "Bill No." inside a sentence is followed by a space.
    """
    if end <= 0 or value[end - 1] != ".":
        return False
    follower = value[end:end + 1]
    return bool(follower) and (follower.isdigit() or follower.isupper())


def _own_go(value: str, nxt: str):
    """This row's own G.O. text inside a graded G.O. cell.

    After the next row is rebuilt, its G.O. text is known; if the cell ends
    with it, what precedes that is this row's own G.O. (the row line's
    flags may sit in front of it, which do not matter for "ends where the
    next row begins").
    """
    if nxt and value.endswith(nxt):
        return value[:-len(nxt)]
    return value


def _is_date(text):
    """True for an Issue Date cell the site writes as DD-MM-YYYY."""
    try:
        datetime.strptime(str(text or "").strip(), "%d-%m-%Y")
    except ValueError:
        return False
    return True


def cascade_problems(label, rows):
    """Unrecoverable cascade damage in ``rows`` as human-readable strings.

    Extraordinary rows are checked for every failure the withheld 2024 file
    shows: a Subject longer than a real one, a part label, issue line or
    stray date inside the Subject, or a Department that repeats. Long
    subjects are real in this dataset, so only these structural signs count.
    """
    problems = []
    for row in rows:
        key = row.get("Issue No") or row.get("PDF Link") or "?"
        if label == "extraordinary gazettes":
            subject = str(row.get("Subject") or "")
            department = str(row.get("Department") or "")
            if len(subject) > SUBJECT_LIMIT:
                problems.append(f"{key}: Subject is {len(subject)} characters")
            if PART_LABEL.search(subject):
                problems.append(f"{key}: part label inside Subject")
            if DOUBLE_DATE.search(subject) or PROSE_DATE.search(subject):
                problems.append(f"{key}: issue line inside Subject")
            if PART_LABEL.search(department) or len(department) > 120:
                # Real names reach ~70 chars ("Backward Classes, Most
                # Backward Classes and Minorities Welfare Department").
                problems.append(f"{key}: Department repeats")
        elif label == "ordinary gazettes":
            content = str(row.get("Content") or "")
            m = re.search(r"[^\d]-Part [IVX]+ - Section \d+", content)
            if m:
                problems.append(f"{key}: part label inside Content")
    return problems


def http_get(url, timeout=30, tries=2, delay=2.0, headers=None):
    """GET ``url`` with the standard library only and return the body as bytes.

    Retries on connection errors, timeouts and 5xx/429 responses (``tries``
    attempts, ``delay`` seconds apart); a plain 4xx fails at once. Raises
    ``ValueError`` for an HTTP error status and ``ConnectionError`` when the
    server cannot be reached - the two cases the pipeline reports differently.
    """
    import time
    import urllib.error
    import urllib.request

    hdrs = {"User-Agent": USER_AGENT, "Accept": "*/*"}
    hdrs.update(headers or {})
    last = None
    for attempt in range(max(1, tries)):
        req = urllib.request.Request(url, headers=hdrs)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.read()
        except urllib.error.HTTPError as exc:
            if exc.code < 500 and exc.code != 429:
                raise ValueError("HTTP %d for %s" % (exc.code, url[:90])) from exc
            last = exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            last = exc
        if attempt + 1 < tries:
            time.sleep(delay)
    raise ConnectionError("unreachable: %s (%s)" % (url[:90], last))


def to_parquet(path, rows, columns):
    """Write ``rows`` (list of dicts, every value a string) to ``path`` as Parquet.

    All columns are written as strings, which is the shape the daily pipeline
    already publishes; mixing datetime objects and strings in one column makes
    pyarrow fail with 'Expected bytes, got a Timestamp'.
    """
    import pandas as pd

    frame = pd.DataFrame([[str(r.get(c, "") or "") for c in columns] for r in rows],
                         columns=columns)
    frame.to_parquet(str(path), index=False, engine="pyarrow")


def read_parquet_rows(path):
    """Parquet -> list of dicts with every value a string (the shape to_parquet writes)."""
    import pandas as pd

    frame = pd.read_parquet(str(path), engine="pyarrow")
    return [{c: ("" if v is None else str(v)) for c, v in rec.items()}
            for rec in frame.to_dict("records")]
