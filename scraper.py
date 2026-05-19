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
import json
import os
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta
from pathlib import Path
from typing import Optional

import requests
from bs4 import BeautifulSoup

from gazette_db import get_db, init_db, import_csvs, export_csvs, get_stats, DATA_DIR
from url_patterns import (
    parse_gazette_number,
    parse_extraordinary_url,
    parse_gazette_url,
    construct_extraordinary_url,
    construct_gazette_url,
    generate_listing_page_urls,
    try_decode_base64_param,
)

SITE_URL = "http://www.stationeryprinting.tn.gov.in"
SITE_URL_HTTPS = "https://www.stationeryprinting.tn.gov.in"
WAYBACK_BASE = "https://web.archive.org/web"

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
            return BeautifulSoup(resp.content, "html.parser")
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

    urls = generate_listing_page_urls(year)

    if page_type == "extraordinary":
        urls = [u for u in urls if "extraordinary" in u]
    else:
        urls = [u for u in urls if "/gazette/" in u and "det" not in u]

    for url in urls:
        if mode in ("live", "auto"):
            resp = fetch_url(session, url)
            if resp and resp.status_code == 200 and len(resp.content) > 500:
                return (url, BeautifulSoup(resp.content, "html.parser"))

        if mode in ("wayback", "auto"):
            # Try CDX-based Wayback fetch for each URL
            for wb_url in urls:
                soup = fetch_wayback_listing(wb_url, year or 0, session)
                if soup:
                    return (wb_url, soup)

    return None


def parse_extraordinary_listing(soup: BeautifulSoup, year: int) -> list[dict]:
    """
    Parse the extraordinary gazette listing page HTML table.
    Returns a list of dicts with: issue_no, issue_date, gazette_number, category, department, url
    """
    entries = []

    # Find the table with border="1"
    table = soup.find("table", attrs={"border": "1"})
    if not table:
        # Try any table
        table = soup.find("table")
    if not table:
        return entries

    rows = table.find_all("tr")
    if len(rows) < 2:
        return entries

    # Skip header row
    for row in rows[1:]:
        cells = row.find_all("td")
        if len(cells) < 5:
            continue

        # Extract issue number and URL
        issue_cell = cells[0]
        issue_link = issue_cell.find("a")
        issue_no = issue_cell.get_text(strip=True)
        url = ""

        if issue_link and issue_link.get("href"):
            href = issue_link["href"]
            if href.startswith("http"):
                url = href
            elif href.endswith(".pdf"):
                url = f"{SITE_URL}/extraordinary/{year}/{href}"
            else:
                url = href

        # Check if the link points to a PDF or another page
        is_pdf_link = url.endswith(".pdf")

        date_str = cells[1].get_text(strip=True)
        gazette_number = cells[2].get_text(strip=True)
        category = cells[3].get_text(strip=True) if len(cells) > 3 else ""
        department = cells[4].get_text(strip=True) if len(cells) > 4 else ""

        # Parse the date
        issue_date = None
        for fmt in ["%d-%m-%Y", "%d/%m/%Y", "%Y-%m-%d"]:
            try:
                issue_date = datetime.strptime(date_str, fmt).strftime("%Y-%m-%d")
                break
            except ValueError:
                continue

        # Try to parse issue_no as integer
        try:
            issue_int = int(issue_no)
        except ValueError:
            issue_int = 0

        entry = {
            "issue_no": issue_int,
            "issue_date": issue_date,
            "gazette_number": gazette_number,
            "category": category,
            "department": department,
            "url": url if is_pdf_link else "",
            "url_source": "scraped" if is_pdf_link else "listing_only",
            "year": year,
        }

        # If no PDF link, try to construct URL from metadata
        if not is_pdf_link and issue_date and gazette_number:
            ps = parse_gazette_number(gazette_number)
            if ps:
                constructed = construct_extraordinary_url(
                    issue_int, ps.part, ps.section, year
                )
                entry["constructed_urls"] = constructed

        entries.append(entry)

    return entries


def parse_gazette_listing(soup: BeautifulSoup, year: int) -> list[dict]:
    """
    Parse the regular gazette listing page (issue list).
    Returns list of dicts with: issue_no, issue_date, url
    """
    entries = []

    table = soup.find("table", attrs={"border": "1"})
    if not table:
        table = soup.find("table")
    if not table:
        return entries

    rows = table.find_all("tr")
    for row in rows[1:]:
        cells = row.find_all("td")
        if len(cells) < 2:
            continue

        text = cells[0].get_text(strip=True)
        link = cells[0].find("a")

        # Parse issue number and date from text like "16 - dt. 19-04-2023"
        m = re.match(r"(\d+)\s*-\s*(?:dt\.?)?\s*(\d{1,2}[-/]\d{1,2}[-/]\d{4})", text)
        if not m:
            m = re.match(r"(\d+)\s*-\s*(\d{1,2}[-/]\d{1,2}[-/]\d{2,4})", text)
        if not m:
            continue

        issue_no = int(m.group(1))
        date_str = m.group(2)

        issue_date = None
        for fmt in ["%d-%m-%Y", "%d/%m/%Y", "%d-%m-%y"]:
            try:
                issue_date = datetime.strptime(date_str, fmt).strftime("%Y-%m-%d")
                break
            except ValueError:
                continue

        url = ""
        if link and link.get("href"):
            href = link["href"]
            if href.startswith("http"):
                url = href
            else:
                url = f"{SITE_URL}/gazette/{href}"

        particulars = cells[1].get_text(strip=True) if len(cells) > 1 else ""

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
    Returns list of dicts with: part, content, url
    """
    entries = []

    table = soup.find("table", attrs={"border": "1"})
    if not table:
        table = soup.find("table")
    if not table:
        return entries

    rows = table.find_all("tr")
    for row in rows[1:]:
        cells = row.find_all("td")
        if len(cells) < 2:
            continue

        part_text = cells[0].get_text(strip=True)
        content_text = cells[1].get_text(strip=True) if len(cells) > 1 else ""

        link = cells[0].find("a") or (cells[1].find("a") if len(cells) > 1 else None)
        url = ""
        if link and link.get("href"):
            href = link["href"]
            if href.startswith("http"):
                url = href
            else:
                url = f"{SITE_URL}/gazette/{href}"

        entries.append({
            "part": part_text,
            "content": content_text,
            "url": url,
            "url_source": "scraped" if url.endswith(".pdf") else "listing_only",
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
    now = datetime.utcnow().isoformat()
    total_new = 0

    for year in years:
        print(f"  Fetching extraordinary {year} ({mode})...")
        result = fetch_listing_page(year, "extraordinary", mode, session)

        if not result:
            print(f"    No listing page found for {year}")
            continue

        url, soup = result
        entries = parse_extraordinary_listing(soup, year)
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
                     url, url_source, first_seen)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """, (
                    entry["issue_no"],
                    entry["issue_date"],
                    entry["gazette_number"],
                    entry["category"],
                    entry["department"],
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
    now = datetime.utcnow().isoformat()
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
            except Exception:
                pass

            # Get the issue_id
            cur.execute(
                "SELECT id FROM gazette_issues WHERE year = ? AND issue_no = ?",
                (year, issue["issue_no"])
            )
            row = cur.fetchone()
            issue_id = row["id"] if row else None

            # Fetch detail page
            detail_url = issue["url"]
            if not detail_url:
                # Construct detail URL
                if year >= 2022:
                    detail_url = f"{SITE_URL}/gazette/gazette_det{year}.php?issueno={issue['issue_no']}"
                else:
                    detail_url = f"{SITE_URL}/gazette/gazette_det.php?issueno={issue['issue_no']}"

            if detail_url:
                if mode in ("live", "auto"):
                    resp = fetch_url(session, detail_url)
                else:
                    resp = fetch_wayback_url(detail_url)

                if resp and resp.status_code == 200:
                    detail_soup = BeautifulSoup(resp.content, "html.parser")
                    parts = parse_gazette_detail(detail_soup)

                    for part in parts:
                        pdf_url = part["url"]

                        # Construct URL if not directly available
                        if not pdf_url.endswith(".pdf") and issue["issue_date"]:
                            # Try to parse the part text to construct URL
                            part_text = part["part"]
                            # Patterns like "4. Part III--Section 1b"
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

                    time.sleep(0.5)

        conn.commit()
        time.sleep(1)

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
    now = datetime.utcnow().isoformat()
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
    now = datetime.utcnow().isoformat()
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
) -> dict:
    """
    Check HTTP status of all PDF URLs in a table.
    If the source site is unreachable, marks as "unreachable" (status -1)
    and optionally checks Wayback availability.
    Returns stats dict.
    """
    conn = get_db()
    cur = conn.cursor()
    now = datetime.utcnow().isoformat()
    session = get_session(timeout=10)

    # Get URLs to check
    if only_unchecked:
        cur.execute(f"""
            SELECT id, url FROM {table}
            WHERE url IS NOT NULL AND url != '' AND http_status IS NULL
            ORDER BY id
        """)
    else:
        cur.execute(f"""
            SELECT id, url FROM {table}
            WHERE url IS NOT NULL AND url != ''
            ORDER BY id
        """)

    rows = cur.fetchall()
    if limit:
        rows = rows[:limit]

    total = len(rows)
    checked = {"200": 0, "404": 0, "other": 0, "error": 0, "unreachable": 0, "wayback_found": 0}
    print(f"  Checking {total} URLs (concurrency={concurrency})...")

    def check_one(row):
        rid = row["id"]
        url = row["url"]
        status = head_url(session, url)
        wayback_url = None
        if check_wayback and status != 200:
            wayback_url = check_wayback_availability(url, session)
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
                    conn.execute(f"""
                        UPDATE {table}
                        SET http_status = -1, last_checked = ?,
                            wayback_url = COALESCE(wayback_url, ?),
                            notes = CASE WHEN wayback_url IS NOT NULL
                                         THEN 'Source unreachable, available on Wayback'
                                         ELSE 'Source unreachable, not on Wayback'
                                    END
                        WHERE id = ?
                    """, (now, wayback_url, rid))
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

    lines = []
    lines.append("=" * 60)
    lines.append("TN GAZETTE DATABASE REPORT")
    lines.append(f"Generated: {datetime.utcnow().isoformat()}")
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
        status = "✓" if year >= "2024" else ""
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
        status = "✓" if year >= "2024" else ""
        lines.append(f"    {year}: {count} {status}")

    return "\n".join(lines)


# ─── CLI ───

def parse_year_range(years_str: str) -> list[int]:
    """Parse year range like '2024-2026' or '2024,2025,2026' or '2008-2026'."""
    years = []
    for part in years_str.split(","):
        part = part.strip()
        if "-" in part and not part.startswith("20"):
            # Range
            start, end = part.split("-")
            years.extend(range(int(start), int(end) + 1))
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
        check_urls(args.table, args.concurrency, args.limit, not args.all, not args.no_wayback)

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
