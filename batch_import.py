"""
Batch import from pre-downloaded HTML files (e.g., Wayback snapshots).

Delegates parsing to scraper.parse_extraordinary_listing so snapshots get
the same treatment as live pages: lxml table repair, the modern
2024+ column layout, sibling-PDF repair, https normalisation and a
stable `uid`. (The previous standalone parser used html.parser, which
silently drops rows from this site's malformed tables, and inserted
rows without a uid, defeating the unique index and allowing duplicates
on re-import.)
"""

import sys
from pathlib import Path

from gazette_db import get_db, init_db, make_extraordinary_uid, now_iso
from scraper import make_soup, parse_extraordinary_listing


def parse_extraordinary_html(html_content: str, year: int, source_url: str = "") -> list[dict]:
    """Parse extraordinary listing HTML into structured records."""
    soup = make_soup(html_content)
    entries = parse_extraordinary_listing(soup, year)
    for e in entries:
        e["source_url"] = source_url
    return entries


def import_extraordinary_from_html(html_path: str, year: int):
    """Import extraordinary entries from a downloaded HTML file."""
    content = Path(html_path).read_text(encoding="utf-8", errors="replace")
    entries = parse_extraordinary_html(content, year, source_url=html_path)

    conn = get_db()
    cur = conn.cursor()
    now = now_iso()

    added = 0
    for e in entries:
        try:
            cur.execute("""
                INSERT OR IGNORE INTO extraordinary
                (issue_no, issue_date, gazette_number, category, department,
                 subject, notification_no, uid, url, url_source, first_seen)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                e["issue_no"], e["issue_date"], e["gazette_number"],
                e["category"], e["department"],
                e.get("subject", ""), e.get("notification_no", ""),
                e.get("uid") or make_extraordinary_uid(
                    e["issue_no"], e["issue_date"], e["gazette_number"],
                    e.get("subject", ""), e.get("notification_no", "")),
                e["url"], e["url_source"], now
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
