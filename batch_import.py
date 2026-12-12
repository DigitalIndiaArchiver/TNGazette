"""
Batch import from pre-downloaded HTML files (e.g., Wayback snapshots).
"""

import re
import sys
from datetime import datetime
from pathlib import Path
from bs4 import BeautifulSoup

from gazette_db import get_db, init_db


def parse_extraordinary_html(html_content: str, year: int, source_url: str = "") -> list[dict]:
    """
    Parse extraordinary listing HTML into structured records.
    Works with both live pages and Wayback snapshots.
    """
    soup = BeautifulSoup(html_content, "html.parser")
    entries = []

    table = soup.find("table", attrs={"border": "1"})
    if not table:
        table = soup.find("table")
    if not table:
        return entries

    rows = table.find_all("tr")
    if len(rows) < 2:
        return entries

    base_url = "http://www.stationeryprinting.tn.gov.in/extraordinary"

    for row in rows[1:]:
        cells = row.find_all("td")
        if len(cells) < 5:
            continue

        # Issue number cell with link
        issue_cell = cells[0]
        issue_link = issue_cell.find("a")
        issue_text = issue_cell.get_text(strip=True)

        url = ""
        if issue_link and issue_link.get("href"):
            href = issue_link["href"]
            if href.startswith("http"):
                url = href
            else:
                url = f"{base_url}/{href}"

        is_pdf = url.endswith(".pdf")

        date_str = cells[1].get_text(strip=True)
        gazette_number = cells[2].get_text(strip=True)
        category = cells[3].get_text(strip=True) if len(cells) > 3 else ""
        department = cells[4].get_text(strip=True) if len(cells) > 4 else ""

        # Parse date
        issue_date = None
        for fmt in ["%d-%m-%Y", "%d/%m/%Y"]:
            try:
                issue_date = datetime.strptime(date_str, fmt).strftime("%Y-%m-%d")
                break
            except ValueError:
                continue

        try:
            issue_no = int(issue_text)
        except ValueError:
            issue_no = 0

        entry = {
            "issue_no": issue_no,
            "issue_date": issue_date,
            "gazette_number": gazette_number,
            "category": category,
            "department": department,
            "url": url if is_pdf else "",
            "url_source": "scraped" if is_pdf else "listing_only",
            "source_url": source_url,
            "year": year,
        }

        # If no PDF link, construct from metadata
        if not is_pdf and issue_date and gazette_number and issue_no:
            from url_patterns import parse_gazette_number, construct_extraordinary_url
            ps = parse_gazette_number(gazette_number)
            if ps:
                constructed = construct_extraordinary_url(issue_no, ps.part, ps.section, year)
                if constructed:
                    entry["url"] = constructed[0]
                    entry["url_source"] = "constructed"

        if entry.get("issue_no") and entry.get("issue_date"):
            entries.append(entry)

    return entries


def import_extraordinary_from_html(html_path: str, year: int):
    """Import extraordinary entries from a downloaded HTML file."""
    content = Path(html_path).read_text(encoding="utf-8")
    entries = parse_extraordinary_html(content, year, source_url=html_path)

    conn = get_db()
    cur = conn.cursor()
    now = datetime.utcnow().isoformat()

    added = 0
    for e in entries:
        try:
            cur.execute("""
                INSERT OR IGNORE INTO extraordinary
                (issue_no, issue_date, gazette_number, category, department,
                 url, url_source, first_seen)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                e["issue_no"], e["issue_date"], e["gazette_number"],
                e["category"], e["department"], e["url"],
                e["url_source"], now
            ))
            if cur.rowcount > 0:
                added += 1
        except Exception as ex:
            print(f"  Error inserting {e['issue_no']}: {ex}")

    conn.commit()
    conn.close()
    print(f"Imported {added} new entries from {html_path}")
    return added


if __name__ == "__main__":
    if len(sys.argv) < 3:
        print("Usage: python batch_import.py <html_file> <year>")
        print("       python batch_import.py <dir> <year>  (imports all .html files in dir)")
        sys.exit(1)

    init_db()
    html_path = sys.argv[1]
    year = int(sys.argv[2])

    p = Path(html_path)
    if p.is_dir():
        total = 0
        for f in sorted(p.glob("*.html")):
            total += import_extraordinary_from_html(str(f), year)
        print(f"\nTotal: {total} new entries")
    elif p.exists():
        import_extraordinary_from_html(html_path, year)
    else:
        print(f"File not found: {html_path}")
