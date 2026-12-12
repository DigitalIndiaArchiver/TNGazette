#!/usr/bin/env python3
"""
Efficient Wayback CDX batch checker.
Uses prefix matching to check many URLs with fewer CDX queries.
"""
import subprocess
import json
import time
import re
import sys
import sqlite3
from pathlib import Path
from collections import defaultdict
from datetime import datetime, timezone

DB_PATH = Path(__file__).resolve().parent / "data" / "tngazette.db"
TABLES = ("extraordinary", "gazettes")

def cdx_prefix_query(prefix, limit=10000):
    """
    Query CDX for all snapshots matching a URL prefix.
    Returns dict of filename -> (timestamp, statuscode).
    """
    params = (
        f"url={prefix}*"
        f"&output=json"
        f"&fl=timestamp,original,statuscode"
        f"&limit={limit}"
        f"&collapse=digest"
        f"&filter=statuscode:200"
    )
    
    r = subprocess.run([
        "curl", "-sL", "--max-time", "30",
        "https://web.archive.org/cdx/search/cdx",
        "-d", params
    ], capture_output=True, text=True, timeout=35)
    
    if r.returncode != 0:
        return {}
    
    try:
        data = json.loads(r.stdout)
    except json.JSONDecodeError:
        return {}
    
    if len(data) < 2:
        return {}
    
    results = {}
    for row in data[1:]:
        timestamp, original, status = row[0], row[1], row[2]
        fname = original.split("/")[-1]
        results[fname] = f"https://web.archive.org/web/{timestamp}/{original}"
    
    return results


def check_wayback_for_table(table="extraordinary"):
    """
    Check all URLs in a table against Wayback CDX using efficient prefix queries.
    Groups URLs by their directory prefix to minimize CDX API calls.
    """
    conn = sqlite3.connect(str(DB_PATH))
    conn.row_factory = sqlite3.Row
    cur = conn.cursor()
    now = datetime.now(timezone.utc).isoformat()
    
    # Get all URLs that need Wayback checking
    cur.execute(f"""
        SELECT id, url FROM {table}
        WHERE url IS NOT NULL AND url != ''
          AND (wayback_url IS NULL OR wayback_url = '')
          AND (http_status IS NULL OR http_status = -1 OR http_status >= 400)
        ORDER BY url
    """)
    
    rows = cur.fetchall()
    total = len(rows)
    print(f"Checking {total} URLs against Wayback CDX...")
    
    # Group by directory prefix
    prefix_groups = defaultdict(list)
    for row in rows:
        url = row["url"]
        # Extract prefix like stationeryprinting.tn.gov.in/extraordinary/2023/
        parts = url.split("/")
        if len(parts) >= 5:
            prefix = "/".join(parts[:5]) + "/"
            prefix_groups[prefix].append(row)
        else:
            prefix_groups[url].append(row)
    
    print(f"Grouped into {len(prefix_groups)} prefix queries")
    
    found = 0
    checked = 0
    total_groups = len(prefix_groups)
    
    for i, (prefix, group) in enumerate(prefix_groups.items()):
        if (i + 1) % 10 == 0 or i == 0:
            print(f"  Prefix {i+1}/{total_groups}: {prefix} ({len(group)} URLs)")
        
        # Query CDX for this prefix
        cdx_results = cdx_prefix_query(prefix)
        
        if not cdx_results:
            time.sleep(1)  # Rate limit on empty results
            continue
        
        # Match our URLs against CDX results
        for row in group:
            url = row["url"]
            fname = url.split("/")[-1]
            
            if fname in cdx_results:
                wb_url = cdx_results[fname]
                cur.execute(
                    f"UPDATE {table} SET wayback_url=?, notes='Available on Wayback' WHERE id=?",
                    (wb_url, row["id"])
                )
                found += 1
                checked += 1
            else:
                checked += 1
        
        conn.commit()
        if checked % 500 < len(group):
            print(f"  Progress: {checked}/{total} checked, {found} found on Wayback")
        
        time.sleep(0.5)  # Rate limit
    
    conn.commit()
    conn.close()
    
    print(f"\nDone: {checked} URLs checked against Wayback")
    print(f"Found: {found} URLs available on Wayback")
    print(f"Missing: {checked - found} URLs not on Wayback")
    
    return found, checked - found


def mark_source_unreachable(table="extraordinary"):
    """Mark all unchecked URLs as source unreachable."""
    conn = sqlite3.connect(str(DB_PATH))
    conn.row_factory = sqlite3.Row
    cur = conn.cursor()
    now = datetime.now(timezone.utc).isoformat()
    
    cur.execute(f"""
        UPDATE {table}
        SET http_status = -1, last_checked = ?,
            notes = 'Source site unreachable (checked '
            + ? + ')'
        WHERE http_status IS NULL
          AND url IS NOT NULL AND url != ''
    """, (now, now[:10]))
    
    updated = cur.rowcount
    conn.commit()
    conn.close()
    print(f"Marked {updated} URLs as unreachable")
    return updated


def get_availability_report(table="extraordinary"):
    """Generate availability stats."""
    conn = sqlite3.connect(str(DB_PATH))
    conn.row_factory = sqlite3.Row
    cur = conn.cursor()
    
    cur.execute(f"""
        SELECT
            COUNT(*) as total,
            SUM(CASE WHEN http_status = 200 THEN 1 ELSE 0 END) as live,
            SUM(CASE WHEN http_status = 404 THEN 1 ELSE 0 END) as deleted,
            SUM(CASE WHEN http_status = -1 THEN 1 ELSE 0 END) as unreachable,
            SUM(CASE WHEN http_status IS NULL THEN 1 ELSE 0 END) as unchecked,
            SUM(CASE WHEN wayback_url IS NOT NULL AND wayback_url != '' THEN 1 ELSE 0 END) as has_wayback
        FROM {table}
        WHERE url IS NOT NULL AND url != ''
    """)
    row = cur.fetchone()
    
    cur.execute(f"""
        SELECT substr(issue_date, 1, 4) as year,
            COUNT(*) as total,
            SUM(CASE WHEN http_status = 200 THEN 1 ELSE 0 END) as live,
            SUM(CASE WHEN http_status = 404 THEN 1 ELSE 0 END) as deleted,
            SUM(CASE WHEN http_status = -1 OR http_status IS NULL THEN 1 ELSE 0 END) as unreachable,
            SUM(CASE WHEN wayback_url IS NOT NULL AND wayback_url != '' THEN 1 ELSE 0 END) as wayback
        FROM {table}
        WHERE url IS NOT NULL AND url != ''
        GROUP BY year
        ORDER BY year
    """)
    yearly = [dict(r) for r in cur.fetchall()]
    
    conn.close()
    return dict(row), yearly


if __name__ == "__main__":
    table = sys.argv[1] if len(sys.argv) > 1 else "extraordinary"
    
    if table not in TABLES:
        print(f"Unknown table {table!r}; expected one of {TABLES}")
        sys.exit(2)
    if len(sys.argv) > 2 and sys.argv[2] == "--wayback-only":
        check_wayback_for_table(table)
    elif len(sys.argv) > 2 and sys.argv[2] == "--mark-unreachable":
        mark_source_unreachable(table)
    elif len(sys.argv) > 2 and sys.argv[2] == "--report":
        stats, yearly = get_availability_report(table)
        print(f"\n=== {table.upper()} AVAILABILITY REPORT ===")
        print(f"Total URLs:    {stats['total']}")
        print(f"Live (200):    {stats['live']}")
        print(f"Deleted (404): {stats['deleted']}")
        print(f"Unreachable:   {stats['unreachable']}")
        print(f"Unchecked:     {stats['unchecked']}")
        print(f"On Wayback:    {stats['has_wayback']}")
        print(f"\nBy year:")
        for y in yearly:
            yr = y['year'] or '?'
            wb_pct = f"{int(y['wayback']/y['total']*100)}%" if y['total'] > 0 else "N/A"
            print(f"  {yr}: {y['total']} total, {y['live']} live, {y['deleted']} deleted, {y['wayback']} wayback ({wb_pct})")
    else:
        # Default: check Wayback for dead/unchecked rows only.
        # (Previously this also marked EVERY row http_status=-1,
        # clobbering known 200/404 results; do not reintroduce.)
        check_wayback_for_table(table)
        stats, yearly = get_availability_report(table)
        print(f"\nFinal: {stats['has_wayback']}/{stats['total']} on Wayback")
