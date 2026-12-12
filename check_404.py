#!/usr/bin/env python3
"""
Batch 404 checker with Wayback fallback.
Uses bulk CDX queries to check Wayback availability efficiently.
"""
import subprocess
import sys
import time
import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path
from collections import defaultdict

DB_PATH = Path(__file__).resolve().parent / "data" / "tngazette.db"

def get_connection():
    conn = sqlite3.connect(str(DB_PATH))
    conn.row_factory = sqlite3.Row
    return conn

def head_url(url, timeout=8):
    """Quick HEAD check. Returns status code or None."""
    r = subprocess.run([
        "curl", "-sI", "-o", "/dev/null", "-w", "%{http_code}",
        "--connect-timeout", "5", "--max-time", str(timeout),
        "-L", url
    ], capture_output=True, text=True, timeout=timeout+2)
    try:
        code = int(r.stdout.strip())
        return code if code > 0 else None
    except ValueError:
        return None

def bulk_cdx_check(urls, batch_size=500):
    """
    Check multiple URLs against Wayback CDX in bulk.
    Uses the CDX API's ability to match prefix patterns.
    Returns dict of url -> wayback_url or None.
    """
    results = {}
    
    # Group URLs by prefix to batch CDX queries
    groups = defaultdict(list)
    for url in urls:
        # Extract prefix: e.g. stationeryprinting.tn.gov.in/extraordinary/2023/
        parts = url.split("/")
        if len(parts) >= 5:
            prefix = "/".join(parts[:5])
            groups[prefix].append(url)
        else:
            groups[url].append(url)
    
    for prefix, group_urls in groups.items():
        # Use CDX matchType=prefix to get all snapshots for this prefix
        cdx_url = "https://web.archive.org/cdx/search/cdx"
        
        # Build the URL list to check
        for i in range(0, len(group_urls), 10):
            batch = group_urls[i:i+10]
            
            for url in batch:
                fname = url.split("/")[-1].replace(".pdf", "")
                if not fname:
                    results[url] = None
                    continue
                
                # Build a specific CDX query for this exact URL
                params = f"url={url}&output=json&fl=timestamp,statuscode&limit=1&filter=statuscode:200"
                
                r = subprocess.run([
                    "curl", "-sL", "--max-time", "10",
                    cdx_url, "-d", params
                ], capture_output=True, text=True, timeout=15)
                
                try:
                    data = json.loads(r.stdout)
                    if len(data) >= 2 and data[1][1] == "200":
                        timestamp = data[1][0]
                        results[url] = f"https://web.archive.org/web/{timestamp}/{url}"
                    else:
                        results[url] = None
                except (json.JSONDecodeError, IndexError):
                    results[url] = None
                
                time.sleep(0.2)  # Rate limit
        
        time.sleep(0.5)
    
    return results

def check_table(table="extraordinary", concurrency=20, limit=None, skip_wayback=False, only_unchecked=True):
    conn = get_connection()
    cur = conn.cursor()
    now = datetime.now(timezone.utc).isoformat()
    
    # Get URLs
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
    print(f"Checking {total} URLs in {table} (concurrency={concurrency})...")
    
    stats = {"200": 0, "404": 0, "unreachable": 0, "other": 0, "wayback_found": 0, "errors": 0}
    unreachable_urls = []
    
    # Phase 1: Quick HEAD check (source site)
    batch_size = 200
    done = 0
    
    def check_one(row):
        url = row["url"]
        status = head_url(url)
        return row["id"], url, status
    
    print("Phase 1: Checking source site...")
    with ThreadPoolExecutor(max_workers=concurrency) as executor:
        futures = {executor.submit(check_one, row): row for row in rows}
        
        for future in as_completed(futures):
            rid, url, status = future.result()
            done += 1
            
            if done % batch_size == 0:
                print(f"  {done}/{total} (live:{stats['200']}, unreachable:{stats['unreachable']})")
            
            try:
                if status == 200:
                    stats["200"] += 1
                    cur.execute(f"UPDATE {table} SET http_status=200, last_checked=? WHERE id=?", (now, rid))
                elif status == 404:
                    stats["404"] += 1
                    cur.execute(f"UPDATE {table} SET http_status=404, last_checked=? WHERE id=?", (now, rid))
                elif status and status >= 500:
                    stats["unreachable"] += 1
                    unreachable_urls.append((rid, url))
                elif status:
                    stats["other"] += 1
                    cur.execute(f"UPDATE {table} SET http_status=?, last_checked=? WHERE id=?", (status, now, rid))
                else:
                    stats["unreachable"] += 1
                    unreachable_urls.append((rid, url))
            except Exception:
                stats["errors"] += 1
            
            if done % batch_size == 0:
                conn.commit()
    
    conn.commit()
    print(f"Phase 1 done: {total} checked")
    print(f"  Live: {stats['200']}, 404: {stats['404']}, Unreachable: {stats['unreachable']}, Other: {stats['other']}")
    
    # Phase 2: Check unreachable URLs against Wayback (in bulk)
    if unreachable_urls and not skip_wayback:
        print(f"\nPhase 2: Checking {len(unreachable_urls)} unreachable URLs against Wayback...")
        url_list = [url for _, url in unreachable_urls]
        wayback_map = bulk_cdx_check(url_list)
        
        wb_found = 0
        wb_batch = 0
        for rid, url in unreachable_urls:
            wb_url = wayback_map.get(url)
            if wb_url:
                wb_found += 1
                cur.execute(
                    f"UPDATE {table} SET wayback_url=?, notes='Source unreachable, available on Wayback', last_checked=? WHERE id=?",
                    (wb_url, now, rid)
                )
            else:
                cur.execute(
                    f"UPDATE {table} SET http_status=-1, notes='Source unreachable, not on Wayback', last_checked=? WHERE id=?",
                    (now, rid)
                )
            wb_batch += 1
            if wb_batch % 200 == 0:
                conn.commit()
                print(f"  {wb_batch}/{len(unreachable_urls)} (wayback: {wb_found})")
        
        conn.commit()
        stats["wayback_found"] = wb_found
        print(f"Phase 2 done: {wb_found}/{len(unreachable_urls)} found on Wayback")
    
    conn.close()
    
    print(f"\n=== Final Stats ===")
    print(f"  Total:      {total}")
    print(f"  Live (200): {stats['200']}")
    print(f"  404:        {stats['404']}")
    print(f"  Unreachable:{stats['unreachable']}")
    print(f"  Wayback:    {stats['wayback_found']}")
    print(f"  Other:      {stats['other']}")
    print(f"  Errors:     {stats['errors']}")
    
    return stats

if __name__ == "__main__":
    table = sys.argv[1] if len(sys.argv) > 1 else "extraordinary"
    limit = int(sys.argv[2]) if len(sys.argv) > 2 else None
    check_table(table, concurrency=25, limit=limit)
