"""
Tamil Nadu Gazette Database

SQLite-based storage for all TN Gazette data (extraordinary, regular, issues).
Replaces the old CSV-based storage with proper relational database.
"""

import sqlite3
import csv
import hashlib
import json
import os
import re
from datetime import datetime, date, timezone
from pathlib import Path
from typing import Optional


def now_iso() -> str:
    """Timezone-aware UTC timestamp (datetime.utcnow() is deprecated)."""
    return datetime.now(timezone.utc).isoformat()

DATA_DIR = Path(__file__).parent / "data"
DB_PATH = DATA_DIR / "tngazette.db"

EXTRAORDINARY_TABLE_SQL = """
        CREATE TABLE IF NOT EXISTS extraordinary (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            issue_no INTEGER NOT NULL,
            issue_date TEXT NOT NULL,
            gazette_number TEXT NOT NULL,
            category TEXT NOT NULL,
            department TEXT,
            subject TEXT,
            notification_no TEXT,
            uid TEXT,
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
            notes TEXT
        );
"""


def make_extraordinary_uid(
    issue_no,
    issue_date,
    gazette_number,
    subject: Optional[str] = "",
    notification_no: Optional[str] = "",
) -> str:
    """Stable identity for a listing row.

    One issue/part can contain several notifications that all share the same
    PDF, so the PDF URL is not unique. The notification metadata is.
    """
    parts = [
        str(issue_no or ""),
        str(issue_date or ""),
        str(gazette_number or ""),
        str(subject or ""),
        str(notification_no or ""),
    ]
    raw = "|".join(re.sub(r"\s+", " ", p).strip().lower() for p in parts)
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()



def get_db(db_path: Optional[str] = None) -> sqlite3.Connection:
    """Get a connection to the gazette database."""
    path = db_path or str(DB_PATH)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def init_db(db_path: Optional[str] = None):
    """Create the database schema if it doesn't exist, migrating old layouts."""
    conn = get_db(db_path)
    cur = conn.cursor()

    cur.executescript(EXTRAORDINARY_TABLE_SQL + """
        CREATE TABLE IF NOT EXISTS gazette_issues (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            year INTEGER NOT NULL,
            issue_no INTEGER NOT NULL,
            issue_date TEXT NOT NULL,
            particulars TEXT,
            url TEXT,
            UNIQUE(year, issue_no, issue_date)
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

    migrate_schema(conn)
    conn.commit()
    conn.close()


def migrate_schema(conn: sqlite3.Connection):
    """Bring an existing database up to the current schema."""
    cols = {row["name"] for row in conn.execute("PRAGMA table_info(extraordinary)")}
    row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'extraordinary'"
    ).fetchone()
    table_sql = row["sql"] if row else ""

    needs_rebuild = bool(cols) and (
        "uid" not in cols
        or "subject" not in cols
        or "notification_no" not in cols
        or re.search(r"UNIQUE\s*\(\s*issue_no", table_sql, re.IGNORECASE)
    )

    if needs_rebuild:
        _rebuild_extraordinary(conn)

    conn.executescript("""
        CREATE INDEX IF NOT EXISTS idx_extra_issue_date ON extraordinary(issue_date);
        CREATE INDEX IF NOT EXISTS idx_extra_year ON extraordinary(substr(issue_date, 1, 4));
        CREATE INDEX IF NOT EXISTS idx_extra_http_status ON extraordinary(http_status);
    """)

    if "uid" in {row["name"] for row in conn.execute("PRAGMA table_info(extraordinary)")}:
        conn.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_extra_uid ON extraordinary(uid)"
        )

    _rebuild_gazette_issues(conn)

    _dedupe_gazettes(conn)
    conn.execute("""
        CREATE UNIQUE INDEX IF NOT EXISTS idx_gaz_unique
        ON gazettes(COALESCE(issue_id, -1), part, url)
        WHERE url IS NOT NULL AND url != ''
    """)
    conn.commit()


def _rebuild_extraordinary(conn: sqlite3.Connection):
    """Rebuild extraordinary without the old (issue, date, part) unique key."""
    legacy_cols = {row["name"] for row in conn.execute("PRAGMA table_info(extraordinary)")}
    if not legacy_cols:
        return

    for index in ("idx_extra_issue_date", "idx_extra_year", "idx_extra_http_status", "idx_extra_uid"):
        conn.execute(f"DROP INDEX IF EXISTS {index}")
    conn.execute("DROP TABLE IF EXISTS extraordinary_legacy")
    conn.execute("ALTER TABLE extraordinary RENAME TO extraordinary_legacy")
    conn.executescript(EXTRAORDINARY_TABLE_SQL)
    # Create the unique index before copying so duplicates are ignored.
    conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_extra_uid ON extraordinary(uid)")

    rows = conn.execute("SELECT * FROM extraordinary_legacy ORDER BY id").fetchall()
    columns = [
        "id", "issue_no", "issue_date", "gazette_number", "category",
        "department", "subject", "notification_no", "uid", "url",
        "url_source", "http_status", "last_checked", "file_size",
        "content_type", "wayback_url", "wayback_date", "first_seen",
        "last_seen", "notes",
    ]
    placeholders = ",".join("?" for _ in columns)
    insert_sql = f"INSERT OR IGNORE INTO extraordinary ({','.join(columns)}) VALUES ({placeholders})"

    copied = 0
    for row in rows:
        data = {key: row[key] for key in row.keys()}
        subject = data.get("subject") or ""
        notification_no = data.get("notification_no") or ""
        uid = data.get("uid") or make_extraordinary_uid(
            data.get("issue_no"),
            data.get("issue_date"),
            data.get("gazette_number"),
            subject,
            notification_no,
        )
        data.update(subject=subject, notification_no=notification_no, uid=uid)
        conn.execute(insert_sql, [data.get(column) for column in columns])
        copied += 1

    conn.execute("DROP TABLE extraordinary_legacy")
    conn.execute(
        "UPDATE sqlite_sequence SET seq = (SELECT COALESCE(MAX(id), 0) FROM extraordinary) "
        "WHERE name = 'extraordinary'"
    )
    conn.execute(
        "INSERT OR IGNORE INTO sqlite_sequence(name, seq) "
        "SELECT 'extraordinary', COALESCE(MAX(id), 0) FROM extraordinary"
    )
    print(f"Migrated extraordinary table: {copied} rows, new schema")


def _rebuild_gazette_issues(conn: sqlite3.Connection):
    """Allow two issues with the same number in a year (the site sometimes
    lists a corrected/duplicate issue number on a different date)."""
    row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'gazette_issues'"
    ).fetchone()
    table_sql = row["sql"] if row else ""
    if not table_sql or "issue_date" in table_sql.split("UNIQUE", 1)[-1].lower():
        return

    conn.commit()
    conn.execute("PRAGMA foreign_keys=OFF")
    conn.execute("DROP TABLE IF EXISTS gazette_issues_new")
    conn.execute("""
        CREATE TABLE gazette_issues_new (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            year INTEGER NOT NULL,
            issue_no INTEGER NOT NULL,
            issue_date TEXT NOT NULL,
            particulars TEXT,
            url TEXT,
            UNIQUE(year, issue_no, issue_date)
        )
    """)
    conn.execute("""
        INSERT INTO gazette_issues_new (id, year, issue_no, issue_date, particulars, url)
        SELECT id, year, issue_no, issue_date, particulars, url
        FROM gazette_issues
    """)
    conn.execute("DROP TABLE gazette_issues")
    conn.execute("ALTER TABLE gazette_issues_new RENAME TO gazette_issues")
    conn.execute(
        "UPDATE sqlite_sequence SET seq = (SELECT COALESCE(MAX(id), 0) FROM gazette_issues) "
        "WHERE name = 'gazette_issues'"
    )
    conn.execute(
        "INSERT OR IGNORE INTO sqlite_sequence(name, seq) "
        "SELECT 'gazette_issues', COALESCE(MAX(id), 0) FROM gazette_issues"
    )
    conn.execute("PRAGMA foreign_keys=ON")
    print("Migrated gazette_issues table: unique key now includes issue_date")


def _dedupe_gazettes(conn: sqlite3.Connection):
    """Remove exact duplicate gazette rows before adding the unique index."""
    dupes = conn.execute("""
        SELECT COALESCE(issue_id, -1) AS iid, part, url, MIN(id) AS keep_id
        FROM gazettes
        WHERE url IS NOT NULL AND url != ''
        GROUP BY iid, part, url
        HAVING COUNT(*) > 1
    """).fetchall()
    removed = 0
    for dupe in dupes:
        cur = conn.execute("""
            DELETE FROM gazettes
            WHERE COALESCE(issue_id, -1) = ?
              AND part = ?
              AND url = ?
              AND id != ?
        """, (dupe["iid"], dupe["part"], dupe["url"], dupe["keep_id"]))
        removed += cur.rowcount
    if removed:
        print(f"Removed {removed} duplicate gazette rows")



def import_csvs(db_path: Optional[str] = None):
    """Import existing CSV files into the database."""
    conn = get_db(db_path)
    cur = conn.cursor()
    now = now_iso()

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
                         subject, notification_no, uid, url, wayback_url, wayback_date,
                         first_seen)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """, (
                        int(row.get("Issue No", 0)) or 0,
                        issue_date,
                        row.get("Gazette Number", "").strip(),
                        row.get("Category", "").strip(),
                        row.get("Department", "").strip(),
                        row.get("Subject", "").strip(),
                        row.get("Notification No", "").strip(),
                        make_extraordinary_uid(
                            int(row.get("Issue No", 0)) or 0,
                            issue_date,
                            row.get("Gazette Number", "").strip(),
                            row.get("Subject", "").strip(),
                            row.get("Notification No", "").strip(),
                        ),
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

                    # The same issue number can appear on multiple dates in a year.
                    cur.execute(
                        "SELECT id FROM gazette_issues WHERE year = ? AND issue_no = ? AND issue_date = ?",
                        (year, issue_no, issue_date)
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
               subject as "Subject",
               notification_no as "Notification No",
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

    # Export regular gazette parts (headers match import_csvs / v1 CSVs)
    cur.execute("""
        SELECT g.issue_date as "Date",
               COALESCE(gi.issue_no, '') as "Issue",
               g.part as "Part",
               g.content as "Content",
               g.url as "URL",
               CASE WHEN g.http_status = 200 THEN 'False'
                    WHEN g.http_status IS NOT NULL THEN 'True'
                    ELSE '' END as "Deleted",
               g.wayback_url as "Archived URL",
               g.wayback_date as "Archived Date"
        FROM gazettes g
        LEFT JOIN gazette_issues gi ON g.issue_id = gi.id
        ORDER BY g.issue_date DESC, g.part
    """)
    rows = cur.fetchall()
    if rows:
        with open(DATA_DIR / "Gazattes.csv", "w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=rows[0].keys())
            writer.writeheader()
            writer.writerows([dict(r) for r in rows])
        print(f"Exported {len(rows)} gazettes")

    # Export gazette issues ("{no} - dt. {dd-mm-yyyy}" matches import_csvs)
    cur.execute("""
        SELECT issue_no || ' - dt. ' ||
               substr(issue_date, 9, 2) || '-' ||
               substr(issue_date, 6, 2) || '-' || substr(issue_date, 1, 4)
               as "Issue No and Date",
               particulars as "Particulars",
               url as "URL"
        FROM gazette_issues
        ORDER BY issue_date DESC, issue_no
    """)
    rows = cur.fetchall()
    if rows:
        with open(DATA_DIR / "GazatteIssues.csv", "w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=rows[0].keys())
            writer.writeheader()
            writer.writerows([dict(r) for r in rows])
        print(f"Exported {len(rows)} gazette issues")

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
