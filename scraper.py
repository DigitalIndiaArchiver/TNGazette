"""
TN Gazette Scraper v2

Complete rewrite with:
- SQLite database backend
- Live mode (direct from site) + Wayback mode + Construct mode (URL generation)
- 404 checker with concurrent requests
- Handles URL pattern changes across eras (2008-2026)
- Handles base64-encoded URL parameters
- Handles extraordinary pages without direct PDF links

Usage:
    python scraper.py scrape [--years 2024-2026] [--mode live|wayback|construct]
    python scraper.py check [--table extraordinary|gazettes] [--concurrency 10]
    python scraper.py report [--format text|json|csv]
    python scraper.py construct [--years 2024-2026]
    python scraper.py import-csv
    python scraper.py export-csv
    python scraper.py stats
"""

import argparse
import csv
import io
import json
import os
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

import requests
from bs4 import BeautifulSoup

from gazette_db import (
    get_db,
    init_db,
    import_csvs,
    export_csvs,
    get_stats,
    make_extraordinary_uid,
    DATA_DIR,
)
from url_patterns import (
    parse_gazette_number,
    parse_extraordinary_url,
    parse_gazette_url,
    construct_extraordinary_url,
    construct_gazette_url,
    generate_listing_page_urls,
    try_decode_base64_param,
)

SITE_URL = "https://www.stationeryprinting.tn.gov.in"
SITE_URL_HTTP = "http://www.stationeryprinting.tn.gov.in"
WAYBACK_BASE = "https://web.archive.org/web"


def make_soup(content, parser: str = "lxml") -> BeautifulSoup:
    """Parse HTML, preferring lxml because it repairs the site's malformed tables."""
    try:
        return BeautifulSoup(content, parser)
    except Exception:
        return BeautifulSoup(content, "html.parser")


# Request session with retry
def get_session(timeout: int = 30) -> requests.Session:
    """Create a requests session with retry logic."""
    session = requests.Session()
    adapter = requests.adapters.HTTPAdapter(
        max_retries=3,
        pool_connections=10,
        pool_maxsize=20,
    )
    session.mount("http://", adapter)
    session.mount("https://", adapter)
    session.headers.update({
        "User-Agent": "TN Gazette Archiver/2.0 (DigitalIndiaArchiver)",
    })
    return session


def fetch_url(session: requests.Session, url: str, timeout: int = 30) -> Optional[requests.Response]:
    """Fetch a URL with error handling."""
    try:
        r = session.get(url, timeout=timeout)
        return r
    except requests.RequestException:
        return None


def head_url(session: requests.Session, url: str, timeout: int = 15) -> Optional[int]:
    """Check URL status via HEAD request. Returns status code or None."""
    try:
        r = session.head(url, timeout=timeout, allow_redirects=True)
        return r.status_code
    except requests.RequestException:
        # Fallback to GET
        try:
            r = session.get(url, timeout=timeout, stream=True, allow_redirects=True)
            return r.status_code
        except requests.RequestException:
            return None


def check_wayback_availability(url: str, session: Optional[requests.Session] = None) -> Optional[str]:
    """
    Check if a URL exists in the Wayback Machine.
    Returns the archive URL if found, None otherwise.
    """
    if session is None:
        session = get_session(timeout=15)

    cdx_url = "https://web.archive.org/cdx/search/cdx"
    params = {
        "url": url,
        "output": "json",
        "fl": "timestamp,statuscode",
        "limit": "1",
        "filter": "statuscode:200",
        "collapse": "digest",
    }

    try:
        r = session.get(cdx_url, params=params, timeout=15)
        if r.status_code != 200:
            return None
        data = r.json()
        if len(data) < 2:
            return None
        timestamp = data[1][0]
        return f"https://web.archive.org/web/{timestamp}/{url}"
    except Exception:
        return None


def fetch_wayback_url(url: str, timestamp: Optional[str] = None) -> Optional[requests.Response]:
    """
    Fetch a URL from the Wayback Machine.
    If timestamp is provided, tries to get a specific snapshot.
    Otherwise gets the latest available.
    """
    if timestamp:
        wb_url = f"{WAYBACK_BASE}/{timestamp}/{url}"
    else:
        wb_url = f"{WAYBACK_BASE}/{url}"

    session = get_session()
    resp = fetch_url(session, wb_url, timeout=60)
    if resp and resp.status_code == 200:
        # Check it's not an error page
        if len(resp.content) < 200 or "has not archived" in resp.text:
            return None
    return resp


def fetch_wayback_listing(
    url: str, year: int, session: Optional[requests.Session] = None
) -> Optional[BeautifulSoup]:
    """
    Fetch a listing page from Wayback Machine using CDX to find latest snapshot.
    """
    if session is None:
        session = get_session()

    # Use CDX to find the latest snapshot
    import time as _time
    cdx_url = "https://web.archive.org/cdx/search/cdx"
    params = {
        "url": url,
        "output": "json",
        "fl": "timestamp,original,statuscode",
        "limit": "1",
        "reverse": "true",
        "filter": "statuscode:200",
    }

    try:
        r = session.get(cdx_url, params=params, timeout=30)
        if r.status_code != 200:
            return None
        data = r.json()
        if len(data) < 2:
            return None

        timestamp = data[1][0]  # Latest timestamp
        original_url = data[1][1]

        # Fetch the snapshot
        wb_url = f"{WAYBACK_BASE}/{timestamp}/{original_url}"
        resp = session.get(wb_url, timeout=60)
        if resp and resp.status_code == 200 and len(resp.content) > 500:
            return make_soup(resp.content)
    except Exception:
        pass

    return None


def fetch_listing_page(
    year: Optional[int] = None,
    page_type: str = "extraordinary",
    mode: str = "live",
    session: Optional[requests.Session] = None,
) -> Optional[tuple[str, BeautifulSoup]]:
    """
    Fetch a listing page and return (url, soup) or None if unavailable.
    Tries live first, then Wayback.
    """
    if session is None:
        session = get_session()

    urls = generate_listing_page_urls(year, page_type)

    for url in urls:
        if mode in ("live", "auto"):
            resp = fetch_url(session, url)
            if resp and resp.status_code == 200 and len(resp.content) > 500:
                return (url, make_soup(resp.content))

        if mode in ("wayback", "auto"):
            soup = fetch_wayback_listing(url, year or 0, session)
            if soup:
                return (url, soup)

    return None


def find_listing_table(soup: BeautifulSoup, required: tuple[str, ...]):
    """Find the table whose header row contains all the required labels."""
    for table in soup.find_all("table"):
        rows = table.find_all("tr")
        if len(rows) < 2:
            continue
        header = rows[0].get_text(" ", strip=True).lower()
        if all(label.lower() in header for label in required):
            # Ignore layout tables where rows have a single cell.
            widths = [len(r.find_all("td")) for r in rows[1:6]]
            if widths and max(widths) >= 2:
                return table
    return None



def _normalize_pdf_url(href: str) -> str:
    """Turn a scraped href (quoted, unquoted, backslash or relative) into a URL."""
    if not href:
        return ""
    href = href.strip().replace("\\", "/")
    if href.startswith("//"):
        return "https:" + href
    if href.startswith("http"):
        if href.startswith(SITE_URL_HTTP):
            href = SITE_URL + href[len(SITE_URL_HTTP):]
        return href
    return f"{SITE_URL}/{href.lstrip('/')}"


def parse_extraordinary_listing(soup: BeautifulSoup, year: int) -> list[dict]:
    """
    Parse the extraordinary gazette listing page HTML table.

    Current layout (2024+):
        Issue No | Issue Date | Part & Section | Type | Subject | Department | G.O No
    Older layout (2008-2023):
        Issue No | Issue Date | Gazette Number | Category | Department

    The old pages have malformed (unclosed) table cells; lxml repairs them.
    Returns a list of dicts with: issue_no, issue_date, gazette_number,
    category, department, subject, notification_no, url.
    """
    entries = []

    table = find_listing_table(soup, ("Issue No", "Issue Date"))
    if not table:
        table = soup.find("table", attrs={"border": "1"}) or soup.find("table")
    if not table:
        return entries

    rows = table.find_all("tr")
    if len(rows) < 2:
        return entries

    header = rows[0].get_text(" ", strip=True).lower()
    modern_layout = "part" in header and "extraordinary" in header

    for row in rows[1:]:
        cells = row.find_all("td")
        if len(cells) < 4:
            continue

        issue_text = cells[0].get_text(" ", strip=True)
        date_str = cells[1].get_text(" ", strip=True)

        issue_date = None
        for fmt in ("%d-%m-%Y", "%d/%m/%Y", "%Y-%m-%d"):
            try:
                issue_date = datetime.strptime(date_str, fmt).strftime("%Y-%m-%d")
                break
            except ValueError:
                continue

        try:
            issue_int = int(issue_text)
        except ValueError:
            continue
        if not issue_date:
            continue

        if modern_layout:
            gazette_number = cells[2].get_text(" ", strip=True)
            category = cells[3].get_text(" ", strip=True) if len(cells) > 3 else ""
            subject = cells[4].get_text(" ", strip=True) if len(cells) > 4 else ""
            department = cells[5].get_text(" ", strip=True) if len(cells) > 5 else ""
            notification_no = cells[6].get_text(" ", strip=True) if len(cells) > 6 else ""
        else:
            gazette_number = cells[2].get_text(" ", strip=True)
            category = cells[3].get_text(" ", strip=True) if len(cells) > 3 else ""
            department = cells[4].get_text(" ", strip=True) if len(cells) > 4 else ""
            subject = ""
            notification_no = ""

        # Prefer a direct PDF link anywhere in the row. Some rows point at a
        # bare directory (e.g. "extraordinary/2023/") or a PDF without the
        # extension; those are repaired below from a sibling row.
        href = ""
        for link in row.find_all("a", href=True):
            candidate = link["href"]
            if candidate.lower().split("?")[0].endswith(".pdf"):
                href = candidate
                break
        url = _normalize_pdf_url(href)

        entry = {
            "issue_no": issue_int,
            "issue_date": issue_date,
            "gazette_number": gazette_number,
            "category": category,
            "department": department,
            "subject": subject,
            "notification_no": notification_no,
            "url": url,
            "url_source": "scraped" if url.lower().endswith(".pdf") else "listing_only",
            "uid": make_extraordinary_uid(
                issue_int, issue_date, gazette_number, subject, notification_no
            ),
            "year": year,
        }
        entries.append(entry)

    # Repair rows whose own link is broken by borrowing the PDF URL from a
    # sibling notification in the same issue/part.
    by_issue_part = {}
    by_issue = {}
    for entry in entries:
        if entry["url"].lower().endswith(".pdf"):
            by_issue_part.setdefault(
                (entry["issue_no"], entry["issue_date"], entry["gazette_number"]),
                entry["url"],
            )
            by_issue.setdefault((entry["issue_no"], entry["issue_date"]), entry["url"])

    for entry in entries:
        if not entry["url"].lower().endswith(".pdf"):
            fallback = by_issue_part.get(
                (entry["issue_no"], entry["issue_date"], entry["gazette_number"])
            ) or by_issue.get((entry["issue_no"], entry["issue_date"]))
            if fallback:
                entry["url"] = fallback
                entry["url_source"] = "scraped"

    return entries



def parse_gazette_listing(soup: BeautifulSoup, year: int) -> list[dict]:
    """
    Parse the regular gazette issue list.
    Current layout: "49<br>dated:09-12-2026" | particulars
    Old layout:     "16 - dt. 19-04-2023"     | particulars
    Returns list of dicts with: issue_no, issue_date, url, particulars
    """
    entries = []

    table = find_listing_table(soup, ("Issue No", "Particulars"))
    if not table:
        table = find_listing_table(soup, ("Issue",))
    if not table:
        table = soup.find("table", attrs={"border": "1"}) or soup.find("table")
    if not table:
        return entries

    rows = table.find_all("tr")
    for row in rows[1:]:
        cells = row.find_all("td")
        if len(cells) < 2:
            continue

        text = cells[0].get_text(" ", strip=True)
        link = cells[0].find("a", href=True)

        m = re.search(
            r"(\d+)\s*dated\s*:?\s*(\d{1,2}[-/]\d{1,2}[-/]\d{2,4})", text, re.IGNORECASE
        )
        if not m:
            m = re.search(
                r"(\d+)\s*-\s*(?:dt\.?)?\s*(\d{1,2}[-/]\d{1,2}[-/]\d{2,4})",
                text, re.IGNORECASE,
            )
        if not m:
            continue

        issue_no = int(m.group(1))
        date_str = m.group(2)

        issue_date = None
        for fmt in ("%d-%m-%Y", "%d/%m/%Y", "%d-%m-%y"):
            try:
                issue_date = datetime.strptime(date_str, fmt).strftime("%Y-%m-%d")
                break
            except ValueError:
                continue
        if not issue_date:
            continue

        url = _normalize_pdf_url(link["href"]) if link else ""
        particulars = cells[1].get_text(" ", strip=True) if len(cells) > 1 else ""

        entries.append({
            "issue_no": issue_no,
            "issue_date": issue_date,
            "url": url,
            "particulars": particulars,
            "year": year,
        })

    return entries


def parse_gazette_detail(soup: BeautifulSoup) -> list[dict]:
    """
    Parse a gazette detail page that lists individual parts/sections.
    The new site emits unquoted hrefs with backslashes, e.g.
        href=gazette\\2026\\49_VI_4_2026.pdf
    BeautifulSoup normalises those to 'gazette\\2026\\49_VI_4_2026.pdf'.
    Returns list of dicts with: part, content, url.
    """
    entries = []

    table = find_listing_table(soup, ("Content",))
    if not table:
        table = soup.find("table", attrs={"border": "1"}) or soup.find("table")
    if not table:
        return entries

    rows = table.find_all("tr")
    for row in rows[1:]:
        cells = row.find_all("td")
        if len(cells) < 2:
            continue

        part_text = re.sub(r"^\s*\d+\s*-\s*", "", cells[0].get_text(" ", strip=True))
        content_text = cells[1].get_text(" ", strip=True)

        link = cells[0].find("a", href=True) or cells[1].find("a", href=True)
        url = _normalize_pdf_url(link["href"]) if link else ""
        if url.endswith("/"):
            url = ""  # Directory link, not a document; allow URL construction

        entries.append({
            "part": part_text,
            "content": content_text,
            "url": url,
            "url_source": "scraped" if url.lower().endswith(".pdf") else "listing_only",
        })

    return entries


# ─── Scrape Mode ───

def scrape_extraordinary(
    years: list[int],
    mode: str = "auto",
    session: Optional[requests.Session] = None,
) -> int:
    """Scrape extraordinary gazette listing pages for given years."""
    if session is None:
        session = get_session()

    conn = get_db()
    cur = conn.cursor()
    now = datetime.now(timezone.utc).isoformat()
    total_new = 0

    for year in years:
        print(f"  Fetching extraordinary {year} ({mode})...")
        result = fetch_listing_page(year, "extraordinary", mode, session)

        if not result:
            print(f"    No listing page found for {year}")
            continue

        url, soup = result
        entries = parse_extraordinary_listing(soup, year)

        # Guard against a redirect/fallback page that ignored the year id.
        matching = [e for e in entries if e["issue_date"].startswith(str(year))]
        if entries and not matching:
            print(f"    Listing page did not contain {year} data; skipping")
            continue
        entries = matching
        print(f"    Found {len(entries)} entries")

        for entry in entries:
            # Use scraped URL if available, otherwise use first constructed URL
            pdf_url = entry["url"]
            if not pdf_url and entry.get("constructed_urls"):
                pdf_url = entry["constructed_urls"][0]

            if not pdf_url and entry["issue_date"] and entry["gazette_number"]:
                ps = parse_gazette_number(entry["gazette_number"])
                if ps and entry["issue_no"]:
                    constructed = construct_extraordinary_url(
                        entry["issue_no"], ps.part, ps.section, year
                    )
                    pdf_url = constructed[0] if constructed else ""

            try:
                cur.execute("""
                    INSERT OR IGNORE INTO extraordinary
                    (issue_no, issue_date, gazette_number, category, department,
                     subject, notification_no, uid, url, url_source, first_seen)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """, (
                    entry["issue_no"],
                    entry["issue_date"],
                    entry["gazette_number"],
                    entry["category"],
                    entry["department"],
                    entry.get("subject", ""),
                    entry.get("notification_no", ""),
                    entry.get("uid") or make_extraordinary_uid(
                        entry["issue_no"], entry["issue_date"],
                        entry["gazette_number"], entry.get("subject", ""),
                        entry.get("notification_no", ""),
                    ),
                    pdf_url,
                    entry["url_source"],
                    now,
                ))
                if cur.rowcount > 0:
                    total_new += 1
            except Exception as e:
                print(f"    Error inserting {entry['issue_no']}: {e}")

        conn.commit()
        time.sleep(1)  # Be gentle

    conn.close()
    return total_new


def scrape_gazettes(
    years: list[int],
    mode: str = "auto",
    session: Optional[requests.Session] = None,
) -> tuple[int, int]:
    """Scrape regular gazette listing pages for given years."""
    if session is None:
        session = get_session()

    conn = get_db()
    cur = conn.cursor()
    now = datetime.now(timezone.utc).isoformat()
    total_issues = 0
    total_gazettes = 0

    for year in years:
        print(f"  Fetching gazette list {year} ({mode})...")
        result = fetch_listing_page(year, "gazette", mode, session)

        if not result:
            print(f"    No listing page found for {year}")
            continue

        url, soup = result
        issues = parse_gazette_listing(soup, year)
        issues = [i for i in issues if i["issue_date"].startswith(str(year))]
        print(f"    Found {len(issues)} issues")

        for issue in issues:
            # Insert issue
            try:
                cur.execute("""
                    INSERT OR IGNORE INTO gazette_issues
                    (year, issue_no, issue_date, particulars, url)
                    VALUES (?, ?, ?, ?, ?)
                """, (
                    year, issue["issue_no"], issue["issue_date"],
                    issue["particulars"], issue["url"],
                ))
                if cur.rowcount > 0:
                    total_issues += 1
                cur.execute("""
                    UPDATE gazette_issues
                    SET url = COALESCE(NULLIF(url, ''), ?),
                        particulars = COALESCE(NULLIF(particulars, ''), ?)
                    WHERE year = ? AND issue_no = ? AND issue_date = ?
                """, (
                    issue["url"], issue["particulars"],
                    year, issue["issue_no"], issue["issue_date"],
                ))
            except Exception:
                pass

            # Get the issue_id
            cur.execute(
                "SELECT id FROM gazette_issues WHERE year = ? AND issue_no = ? AND issue_date = ?",
                (year, issue["issue_no"], issue["issue_date"])
            )
            row = cur.fetchone()
            issue_id = row["id"] if row else None

            # Fetch detail page. The listing links to gazette_list_details.php.
            detail_url = issue["url"]
            if not detail_url:
                detail_url = f"{SITE_URL}/Gazette_Publications_2008.php"

            if detail_url:
                if mode in ("live", "auto"):
                    resp = fetch_url(session, detail_url)
                else:
                    resp = fetch_wayback_url(detail_url)

                if resp and resp.status_code == 200:
                    detail_soup = make_soup(resp.content)
                    parts = parse_gazette_detail(detail_soup)

                    for part in parts:
                        pdf_url = part["url"]

                        # Construct URL if not directly available (old snapshots)
                        if not pdf_url.lower().endswith(".pdf") and issue["issue_date"]:
                            part_text = part["part"]
                            m = re.match(
                                r"[\d.]*\s*Part\s+([IVXL]+)\s*[-–—]+\s*(?:Section\s*)?([\d\w()]+)",
                                part_text, re.IGNORECASE
                            )
                            if m:
                                constructed = construct_gazette_url(
                                    issue["issue_no"], m.group(1), m.group(2), year
                                )
                                pdf_url = constructed[0] if constructed else ""

                        try:
                            cur.execute("""
                                INSERT OR IGNORE INTO gazettes
                                (issue_id, part, content, url, url_source,
                                 issue_date, year, first_seen)
                                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                            """, (
                                issue_id, part["part"], part["content"],
                                pdf_url, part["url_source"],
                                issue["issue_date"], year, now,
                            ))
                            if cur.rowcount > 0:
                                total_gazettes += 1
                        except Exception as e:
                            print(f"      Error: {e}")

                    time.sleep(0.3)

        conn.commit()
        time.sleep(0.5)

    conn.close()
    return total_issues, total_gazettes


# ─── Construct Mode ───

def construct_extraordinary_urls(years: list[int]) -> int:
    """
    For extraordinary entries that have listing data but no PDF URL,
    construct URLs from the metadata and add them.
    """
    conn = get_db()
    cur = conn.cursor()
    now = datetime.now(timezone.utc).isoformat()
    total_updated = 0

    for year in years:
        # Find entries without URLs that have enough metadata to construct
        cur.execute("""
            SELECT id, issue_no, issue_date, gazette_number
            FROM extraordinary
            WHERE (url IS NULL OR url = '')
              AND gazette_number IS NOT NULL
              AND gazette_number != ''
              AND issue_date LIKE ?
        """, (f"{year}%",))

        rows = cur.fetchall()
        if not rows:
            continue

        print(f"  Constructing URLs for {len(rows)} extraordinary entries in {year}...")

        for row in rows:
            ps = parse_gazette_number(row["gazette_number"])
            if ps and row["issue_no"]:
                constructed = construct_extraordinary_url(
                    row["issue_no"], ps.part, ps.section, year
                )
                if constructed:
                    cur.execute("""
                        UPDATE extraordinary
                        SET url = ?, url_source = 'constructed', last_seen = ?
                        WHERE id = ?
                    """, (constructed[0], now, row["id"]))
                    if cur.rowcount > 0:
                        total_updated += 1

        conn.commit()

    conn.close()
    return total_updated


def construct_gazette_urls(years: list[int]) -> int:
    """
    For gazette entries without PDF URLs, construct them from metadata.
    """
    conn = get_db()
    cur = conn.cursor()
    now = datetime.now(timezone.utc).isoformat()
    total_updated = 0

    for year in years:
        cur.execute("""
            SELECT g.id, g.issue_id, g.part, gi.issue_no, g.issue_date
            FROM gazettes g
            LEFT JOIN gazette_issues gi ON g.issue_id = gi.id
            WHERE (g.url IS NULL OR g.url = '')
              AND g.part IS NOT NULL
              AND g.part != ''
              AND g.year = ?
        """, (year,))

        rows = cur.fetchall()
        if not rows:
            continue

        print(f"  Constructing URLs for {len(rows)} gazette entries in {year}...")

        for row in rows:
            part_text = row["part"]
            issue_no = row["issue_no"] or 0

            if not issue_no:
                continue

            # Parse part text like "4. Part III--Section 1b"
            m = re.match(
                r"[\d.]*\s*Part\s+([IVXL]+)\s*[-–—]+\s*(?:Section\s*)?([\d\w()]+)",
                part_text, re.IGNORECASE
            )
            if m:
                constructed = construct_gazette_url(issue_no, m.group(1), m.group(2), year)
                if constructed:
                    cur.execute("""
                        UPDATE gazettes
                        SET url = ?, url_source = 'constructed', last_seen = ?
                        WHERE id = ?
                    """, (constructed[0], now, row["id"]))
                    if cur.rowcount > 0:
                        total_updated += 1

        conn.commit()

    conn.close()
    return total_updated


# ─── 404 Check Mode ───

def check_urls(
    table: str = "extraordinary",
    concurrency: int = 10,
    limit: Optional[int] = None,
    only_unchecked: bool = True,
    check_wayback: bool = True,
    years: Optional[list[int]] = None,
) -> dict:
    """
    Check HTTP status of all PDF URLs in a table.
    If the source site is unreachable, marks as "unreachable" (status -1)
    and optionally checks Wayback availability.
    Returns stats dict.
    """
    conn = get_db()
    cur = conn.cursor()
    now = datetime.now(timezone.utc).isoformat()
    session = get_session(timeout=10)

    where = ["url IS NOT NULL", "url != ''"]
    params: list = []
    if only_unchecked:
        where.append("http_status IS NULL")
    if years:
        placeholders = ",".join("?" for _ in years)
        if table == "gazettes":
            where.append(f"year IN ({placeholders})")
        else:
            where.append(f"substr(issue_date, 1, 4) IN ({placeholders})")
        params.extend(str(y) for y in years)

    cur.execute(f"""
        SELECT id, url FROM {table}
        WHERE {' AND '.join(where)}
        ORDER BY id
    """, params)

    rows = cur.fetchall()
    if limit:
        rows = rows[:limit]

    total = len(rows)
    checked = {"200": 0, "404": 0, "other": 0, "error": 0, "unreachable": 0, "wayback_found": 0}
    print(f"  Checking {total} URLs (concurrency={concurrency})...")

    # requests.Session is not fully thread-safe; give each worker its own.
    import threading
    _local = threading.local()

    def thread_session():
        if not hasattr(_local, "session"):
            _local.session = get_session(timeout=10)
        return _local.session

    def check_one(row):
        rid = row["id"]
        url = row["url"]
        sess = thread_session()
        status = head_url(sess, url)
        wayback_url = None
        if check_wayback and status != 200:
            wayback_url = check_wayback_availability(url, sess)
        return rid, url, status, wayback_url

    batch_size = 100
    done = 0

    with ThreadPoolExecutor(max_workers=concurrency) as executor:
        futures = {executor.submit(check_one, row): row for row in rows}

        for future in as_completed(futures):
            rid, url, status, wayback_url = future.result()
            done += 1

            if done % batch_size == 0:
                print(f"    Progress: {done}/{total} (200: {checked['200']}, 404: {checked['404']}, unreachable: {checked['unreachable']})")

            try:
                if status == 200:
                    checked["200"] += 1
                    conn.execute(f"""
                        UPDATE {table}
                        SET http_status = 200, last_checked = ?
                        WHERE id = ?
                    """, (now, rid))
                elif status == 404:
                    checked["404"] += 1
                    conn.execute(f"""
                        UPDATE {table}
                        SET http_status = 404, last_checked = ?,
                            wayback_url = COALESCE(wayback_url, ?)
                        WHERE id = ?
                    """, (now, wayback_url, rid))
                elif status is not None:
                    checked["other"] += 1
                    conn.execute(f"""
                        UPDATE {table}
                        SET http_status = ?, last_checked = ?,
                            wayback_url = COALESCE(wayback_url, ?)
                        WHERE id = ?
                    """, (status, now, wayback_url, rid))
                else:
                    # Unreachable - site is down
                    checked["unreachable"] += 1
                    if wayback_url:
                        checked["wayback_found"] += 1
                    # In SQL, `wayback_url` in CASE refers to the OLD value,
                    # so compute the note from the newly found value.
                    note = ('Source unreachable, available on Wayback' if wayback_url
                            else 'Source unreachable, not on Wayback')
                    conn.execute(f"""
                        UPDATE {table}
                        SET http_status = -1, last_checked = ?,
                            wayback_url = COALESCE(wayback_url, ?),
                            notes = ?
                        WHERE id = ?
                    """, (now, wayback_url, note, rid))
            except Exception:
                checked["error"] += 1

            if done % batch_size == 0:
                conn.commit()

    conn.commit()
    conn.close()

    print(f"  Done: {total} URLs checked")
    print(f"    200 (live):       {checked['200']}")
    print(f"    404 (deleted):    {checked['404']}")
    print(f"    Other status:     {checked['other']}")
    print(f"    Unreachable:      {checked['unreachable']}")
    print(f"    Wayback backup:   {checked['wayback_found']}")
    print(f"    Check errors:     {checked['error']}")

    return checked


# ─── Report Mode ───

def generate_report(fmt: str = "text") -> str:
    """Generate a comprehensive report of the database state."""
    stats = get_stats()

    if fmt == "json":
        return json.dumps(stats, indent=2)

    if fmt == "csv":
        output = io.StringIO()
        writer = csv.writer(output, lineterminator="\n")
        writer.writerow(["table", "total", "live", "deleted_404", "unchecked"])
        for table in ("extraordinary", "gazettes"):
            writer.writerow([table, stats[f"{table}_total"], stats[f"{table}_live"],
                             stats[f"{table}_404"], stats[f"{table}_unchecked"]])
        # Issue records have no HTTP status breakdown. Blank is distinct from zero.
        writer.writerow(["gazette_issues", stats["gazette_issues_total"], "", "", ""])
        return output.getvalue().rstrip("\n")

    lines = []
    lines.append("=" * 60)
    lines.append("TN GAZETTE DATABASE REPORT")
    lines.append(f"Generated: {datetime.now(timezone.utc).isoformat()}")
    lines.append("=" * 60)

    lines.append("")
    lines.append("EXTRAORDINARY GAZETTES")
    lines.append("-" * 40)
    lines.append(f"  Total entries:    {stats['extraordinary_total']}")
    lines.append(f"  Live (200):       {stats['extraordinary_live']}")
    lines.append(f"  Deleted (404):    {stats['extraordinary_404']}")
    lines.append(f"  Unchecked:        {stats['extraordinary_unchecked']}")
    lines.append("  By year:")
    for year, count in sorted(stats['extraordinary_by_year'].items()):
        status = "✓" if int(year) >= 2024 else ""
        lines.append(f"    {year}: {count} {status}")

    lines.append("")
    lines.append("REGULAR GAZETTES")
    lines.append("-" * 40)
    lines.append(f"  Total entries:    {stats['gazettes_total']}")
    lines.append(f"  Live (200):       {stats['gazettes_live']}")
    lines.append(f"  Deleted (404):    {stats['gazettes_404']}")
    lines.append(f"  Unchecked:        {stats['gazettes_unchecked']}")
    lines.append(f"  Gazette issues:   {stats['gazette_issues_total']}")
    lines.append("  By year:")
    for year, count in sorted(stats['gazettes_by_year'].items()):
        status = "✓" if int(year) >= 2024 else ""
        lines.append(f"    {year}: {count} {status}")

    return "\n".join(lines)


# ─── CLI ───

def parse_year_range(years_str: str) -> list[int]:
    """Parse year range like '2024-2026' or '2024,2025,2026' or '2008-2026'."""
    years = []
    for part in years_str.split(","):
        part = part.strip()
        if not part:
            continue
        m = re.fullmatch(r"(\d{4})\s*-\s*(\d{4})", part)
        if m:
            years.extend(range(int(m.group(1)), int(m.group(2)) + 1))
        else:
            years.append(int(part))
    return sorted(set(years))


def main():
    parser = argparse.ArgumentParser(
        description="TN Gazette Scraper v2",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  # Scrape 2024-2026 from live site (fall back to Wayback)
  python scraper.py scrape --years 2024-2026

  # Check all URLs for 404s
  python scraper.py check --table extraordinary

  # Generate report
  python scraper.py report

  # Construct missing URLs from metadata
  python scraper.py construct --years 2008-2026
        """,
    )
    subparsers = parser.add_subparsers(dest="command")

    # scrape
    scrape_parser = subparsers.add_parser("scrape", help="Scrape gazette listings")
    scrape_parser.add_argument("--years", default="2008-2026", help="Year range (default: 2008-2026)")
    scrape_parser.add_argument("--mode", choices=["live", "wayback", "auto"], default="auto",
                               help="Fetch mode (default: auto)")
    scrape_parser.add_argument("--type", choices=["all", "extraordinary", "gazettes"], default="all",
                               help="What to scrape (default: all)")

    # check
    check_parser = subparsers.add_parser("check", help="Check PDF URLs for 404s")
    check_parser.add_argument("--table", choices=["extraordinary", "gazettes"], default="extraordinary")
    check_parser.add_argument("--concurrency", type=int, default=10)
    check_parser.add_argument("--limit", type=int, default=None)
    check_parser.add_argument("--all", action="store_true", help="Re-check all, not just unchecked")
    check_parser.add_argument("--no-wayback", action="store_true", help="Skip Wayback availability check")
    check_parser.add_argument("--years", default=None, help="Only check rows from these years, e.g. 2023-2026")

    # construct
    construct_parser = subparsers.add_parser("construct", help="Construct missing URLs from metadata")
    construct_parser.add_argument("--years", default="2008-2026")

    # report
    report_parser = subparsers.add_parser("report", help="Generate database report")
    report_parser.add_argument("--format", choices=["text", "json", "csv"], default="text")

    # import/export
    subparsers.add_parser("import-csv", help="Import CSV files into database")
    subparsers.add_parser("export-csv", help="Export database to CSV files")

    # stats
    subparsers.add_parser("stats", help="Show database statistics")

    # init
    subparsers.add_parser("init", help="Initialize database")

    args = parser.parse_args()

    if not args.command:
        parser.print_help()
        return

    if args.command == "init":
        init_db()
        print("Database initialized")

    elif args.command == "import-csv":
        init_db()
        import_csvs()

    elif args.command == "export-csv":
        export_csvs()

    elif args.command == "stats":
        init_db()
        stats = get_stats()
        for k, v in stats.items():
            print(f"  {k}: {v}")

    elif args.command == "scrape":
        init_db()
        years = parse_year_range(args.years)
        print(f"Scraping years: {years}, mode: {args.mode}")
        session = get_session()

        if args.type in ("all", "extraordinary"):
            print("\n--- Extraordinary Gazettes ---")
            new = scrape_extraordinary(years, args.mode, session)
            print(f"New extraordinary entries: {new}")

        if args.type in ("all", "gazettes"):
            print("\n--- Regular Gazettes ---")
            issues, gazettes = scrape_gazettes(years, args.mode, session)
            print(f"New issues: {issues}, new gazettes: {gazettes}")

    elif args.command == "check":
        init_db()
        years = parse_year_range(args.years) if args.years else None
        check_urls(
            args.table, args.concurrency, args.limit,
            not args.all, not args.no_wayback, years,
        )

    elif args.command == "construct":
        init_db()
        years = parse_year_range(args.years)
        print(f"Constructing URLs for years: {years}")
        print("\n--- Extraordinary ---")
        n = construct_extraordinary_urls(years)
        print(f"Updated: {n}")
        print("\n--- Gazettes ---")
        n = construct_gazette_urls(years)
        print(f"Updated: {n}")

    elif args.command == "report":
        init_db()
        print(generate_report(args.format))


if __name__ == "__main__":
    main()
