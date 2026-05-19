"""
Tamil Nadu Gazette Database

SQLite-based storage for all TN Gazette data (extraordinary, regular, issues).
Replaces the old CSV-based storage with proper relational database.
"""

import sqlite3
import csv
import json
import os
import re
from datetime import datetime, date
from pathlib import Path
from typing import Optional

DATA_DIR = Path(__file__).parent / "data"
DB_PATH = DATA_DIR / "tngazette.db"


def get_db(db_path: Optional[str] = None) -> sqlite3.Connection:
    """Get a connection to the gazette database."""
    path = db_path or str(DB_PATH)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def init_db(db_path: Optional[str] = None):
    """Create the database schema if it doesn't exist."""
    conn = get_db(db_path)
    cur = conn.cursor()

    cur.executescript("""
        CREATE TABLE IF NOT EXISTS extraordinary (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            issue_no INTEGER NOT NULL,
            issue_date TEXT NOT NULL,
            gazette_number TEXT NOT NULL,
            category TEXT NOT NULL,
            department TEXT,
            url TEXT,
            url_source TEXT DEFAULT 'scraped',
            http_status INTEGER,
            last_checked TEXT,
            file_size INTEGER,
            content_type TEXT,
            wayback_url TEXT,
            wayback_date TEXT,
            first_seen TEXT,
            last_seen TEXT,
            notes TEXT,
            UNIQUE(issue_no, issue_date, gazette_number)
        );

        CREATE TABLE IF NOT EXISTS gazette_issues (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            year INTEGER NOT NULL,
            issue_no INTEGER NOT NULL,
            issue_date TEXT NOT NULL,
            particulars TEXT,
            url TEXT,
            UNIQUE(year, issue_no)
        );

        CREATE TABLE IF NOT EXISTS gazettes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            issue_id INTEGER,
            part TEXT NOT NULL,
            content TEXT,
            url TEXT,
            url_source TEXT DEFAULT 'scraped',
            issue_date TEXT,
            year INTEGER,
            http_status INTEGER,
            last_checked TEXT,
            file_size INTEGER,
            content_type TEXT,
            wayback_url TEXT,
            wayback_date TEXT,
            first_seen TEXT,
            last_seen TEXT,
            notes TEXT,
            FOREIGN KEY (issue_id) REFERENCES gazette_issues(id)
        );

        CREATE TABLE IF NOT EXISTS scrape_runs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            started_at TEXT NOT NULL,
            finished_at TEXT,
            mode TEXT NOT NULL,
            years TEXT,
            stats TEXT,
            status TEXT DEFAULT 'running'
        );

        CREATE INDEX IF NOT EXISTS idx_extra_issue_date ON extraordinary(issue_date);
        CREATE INDEX IF NOT EXISTS idx_extra_year ON extraordinary(substr(issue_date, 1, 4));
        CREATE INDEX IF NOT EXISTS idx_extra_http_status ON extraordinary(http_status);
        CREATE INDEX IF NOT EXISTS idx_gaz_issue_date ON gazettes(issue_date);
        CREATE INDEX IF NOT EXISTS idx_gaz_year ON gazettes(year);
        CREATE INDEX IF NOT EXISTS idx_gaz_http_status ON gazettes(http_status);
        CREATE INDEX IF NOT EXISTS idx_gaz_issues_year ON gazette_issues(year);
    """)

    conn.commit()
    conn.close()


def import_csvs(db_path: Optional[str] = None):
    """Import existing CSV files into the database."""
    conn = get_db(db_path)
    cur = conn.cursor()
    now = datetime.utcnow().isoformat()

    # Import Extraordinary Gazettes
    csv_path = DATA_DIR / "ExtraOrdinaryGazattes.csv"
    if csv_path.exists():
        with open(csv_path, "r", encoding="utf-8") as f:
            reader = csv.DictReader(f)
            count = 0
            for row in reader:
                try:
                    issue_date = row.get("Issue Date", "").strip()
                    if not issue_date:
                        continue
                    # Normalize date format
                    if "-" in issue_date and len(issue_date.split("-")[0]) == 4:
                        pass  # Already ISO-ish
                    elif "-" in issue_date:
                        parts = issue_date.split("-")
                        if len(parts) == 3:
                            issue_date = f"{parts[2]}-{parts[1]}-{parts[0]}"

                    cur.execute("""
                        INSERT OR IGNORE INTO extraordinary
                        (issue_no, issue_date, gazette_number, category, department,
                         url, wayback_url, wayback_date, first_seen)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """, (
                        int(row.get("Issue No", 0)) or 0,
                        issue_date,
                        row.get("Gazette Number", "").strip(),
                        row.get("Category", "").strip(),
                        row.get("Department", "").strip(),
                        row.get("URL", "").strip(),
                        row.get("Archived URL", "").strip() or None,
                        row.get("Archived Date", "").strip() or None,
                        now
                    ))
                    count += 1
                except Exception as e:
                    pass
            conn.commit()
            print(f"Imported {count} extraordinary gazettes from CSV")

    # Import Gazette Issues
    csv_path = DATA_DIR / "GazatteIssues.csv"
    if csv_path.exists():
        with open(csv_path, "r", encoding="utf-8") as f:
            reader = csv.DictReader(f)
            count = 0
            for row in reader:
                try:
                    issue_info = row.get("Issue No and Date", "").strip()
                    if not issue_info:
                        continue
                    # Parse "16 - dt. 19-04-2023" or "5 - dt. 02-02-2022" format
                    m = re.match(r"(\d+)\s*-\s*dt\.?\s*(\d{1,2}[-/]\d{1,2}[-/]\d{2,4})", issue_info)
                    if not m:
                        continue
                    issue_no = int(m.group(1))
                    date_str = m.group(2)
                    # Normalize 2-digit year to 4-digit
                    for fmt in ["%d-%m-%Y", "%d-%m-%y", "%d/%m/%Y"]:
                        try:
                            dt = datetime.strptime(date_str, fmt)
                            if dt.year < 100:
                                dt = dt.replace(year=dt.year + 2000)
                            issue_date = dt.strftime("%Y-%m-%d")
                            year = dt.year
                            break
                        except ValueError:
                            continue
                    else:
                        continue

                    cur.execute("""
                        INSERT OR IGNORE INTO gazette_issues
                        (year, issue_no, issue_date, particulars, url)
                        VALUES (?, ?, ?, ?, ?)
                    """, (
                        year, issue_no, issue_date,
                        row.get("Particulars", "").strip(),
                        row.get("URL", "").strip()
                    ))
                    count += 1
                except Exception:
                    pass
            conn.commit()
            print(f"Imported {count} gazette issues from CSV")

    # Import Regular Gazettes
    csv_path = DATA_DIR / "Gazattes.csv"
    if csv_path.exists():
        with open(csv_path, "r", encoding="utf-8") as f:
            reader = csv.DictReader(f)
            count = 0
            for row in reader:
                try:
                    issue_date = row.get("Date", "").strip()
                    if not issue_date:
                        continue
                    issue_no = int(row.get("Issue", 0)) or 0
                    year_str = issue_date[:4] if len(issue_date) >= 4 else "2008"
                    year = int(year_str)

                    # Find the issue_id
                    cur.execute(
                        "SELECT id FROM gazette_issues WHERE year = ? AND issue_no = ?",
                        (year, issue_no)
                    )
                    issue_row = cur.fetchone()
                    issue_id = issue_row["id"] if issue_row else None

                    wayback_url = row.get("Archived URL", "").strip() or None
                    wayback_date = row.get("Archived Date", "").strip() or None

                    cur.execute("""
                        INSERT OR IGNORE INTO gazettes
                        (issue_id, part, content, url, issue_date, year,
                         wayback_url, wayback_date, first_seen)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """, (
                        issue_id,
                        row.get("Part", "").strip(),
                        row.get("Content", "").strip(),
                        row.get("URL", "").strip(),
                        issue_date, year,
                        wayback_url, wayback_date, now
                    ))
                    count += 1
                except Exception:
                    pass
            conn.commit()
            print(f"Imported {count} gazettes from CSV")

    conn.close()


def export_csvs(db_path: Optional[str] = None):
    """Export database contents back to CSV for backward compatibility."""
    conn = get_db(db_path)
    cur = conn.cursor()

    # Export Extraordinary
    cur.execute("""
        SELECT issue_no as "Issue No",
               issue_date as "Issue Date",
               gazette_number as "Gazette Number",
               category as "Category",
               department as "Department",
               url as "URL",
               CASE WHEN http_status = 200 THEN 'False'
                    WHEN http_status IS NOT NULL THEN 'True'
                    ELSE '' END as "Deleted",
               wayback_url as "Archived URL",
               wayback_date as "Archived Date"
        FROM extraordinary
        ORDER BY issue_date DESC
    """)
    rows = cur.fetchall()
    if rows:
        with open(DATA_DIR / "ExtraOrdinaryGazattes.csv", "w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=rows[0].keys())
            writer.writeheader()
            writer.writerows([dict(r) for r in rows])
        print(f"Exported {len(rows)} extraordinary gazettes")

    conn.close()


def get_stats(db_path: Optional[str] = None) -> dict:
    """Get database statistics."""
    conn = get_db(db_path)
    cur = conn.cursor()

    stats = {}

    # Extraordinary gazettes
    cur.execute("SELECT COUNT(*) as c FROM extraordinary")
    stats["extraordinary_total"] = cur.fetchone()["c"]

    cur.execute("""
        SELECT substr(issue_date, 1, 4) as year, COUNT(*) as count
        FROM extraordinary GROUP BY year ORDER BY year
    """)
    stats["extraordinary_by_year"] = dict(cur.fetchall())

    cur.execute("SELECT COUNT(*) as c FROM extraordinary WHERE http_status = 200")
    stats["extraordinary_live"] = cur.fetchone()["c"]
    cur.execute("SELECT COUNT(*) as c FROM extraordinary WHERE http_status = 404")
    stats["extraordinary_404"] = cur.fetchone()["c"]
    cur.execute("SELECT COUNT(*) as c FROM extraordinary WHERE http_status IS NULL")
    stats["extraordinary_unchecked"] = cur.fetchone()["c"]

    # Regular gazettes
    cur.execute("SELECT COUNT(*) as c FROM gazettes")
    stats["gazettes_total"] = cur.fetchone()["c"]

    cur.execute("""
        SELECT year, COUNT(*) as count
        FROM gazettes WHERE year IS NOT NULL
        GROUP BY year ORDER BY year
    """)
    stats["gazettes_by_year"] = dict(cur.fetchall())

    cur.execute("SELECT COUNT(*) as c FROM gazettes WHERE http_status = 200")
    stats["gazettes_live"] = cur.fetchone()["c"]
    cur.execute("SELECT COUNT(*) as c FROM gazettes WHERE http_status = 404")
    stats["gazettes_404"] = cur.fetchone()["c"]
    cur.execute("SELECT COUNT(*) as c FROM gazettes WHERE http_status IS NULL")
    stats["gazettes_unchecked"] = cur.fetchone()["c"]

    # Gazette issues
    cur.execute("SELECT COUNT(*) as c FROM gazette_issues")
    stats["gazette_issues_total"] = cur.fetchone()["c"]

    conn.close()
    return stats


if __name__ == "__main__":
    import sys

    DATA_DIR.mkdir(exist_ok=True)
    init_db()

    if len(sys.argv) > 1 and sys.argv[1] == "import":
        import_csvs()
    elif len(sys.argv) > 1 and sys.argv[1] == "export":
        export_csvs()
    elif len(sys.argv) > 1 and sys.argv[1] == "stats":
        stats = get_stats()
        for k, v in stats.items():
            print(f"  {k}: {v}")
    elif len(sys.argv) > 1 and sys.argv[1] == "init":
        print("Database initialized at", DB_PATH)
    else:
        # Default: init + import + stats
        print("Initializing database...")
        init_db()
        import_csvs()
        stats = get_stats()
        print("\nDatabase statistics:")
        for k, v in stats.items():
            print(f"  {k}: {v}")
