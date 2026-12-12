#!/usr/bin/env python3
"""
Archive live 2023+ gazette PDFs into the Wayback Machine (Save Page Now).

3,833 distinct live PDFs from 2023-2026 have no Wayback copy (2023: 16%
covered, 2024-2026: 0% — the source site was down/redesigned when Wayback
last crawled it). This script submits each missing URL to Save Page Now,
records the snapshot URL back into the DB (both tables), and is safe to
re-run: already-backed-up URLs are skipped, progress is committed to the
DB as it goes, and the run stops cleanly when Wayback rate-limits us
(HTTP 429 is common — it allows roughly one save at a time per IP).

Usage:
    python archive_wayback.py --years 2023-2026 --limit 150 --delay 2
    python archive_wayback.py --years 2023-2026 --dry-run

Order: oldest year first (2023 is the most at-risk unbacked year), then URL.
Only URLs currently live (HTTP 200) with no wayback_url are attempted;
dead URLs have nothing new to save.
"""
import argparse
import re
import sys
import time
from datetime import datetime, timezone

import requests

from gazette_db import get_db, init_db

SAVE_BASE = "https://web.archive.org/save/"
CDX_URL = "https://web.archive.org/cdx/search/cdx"
UA = {"User-Agent": "TN-Gazette-Archiver/2.0 (DigitalIndiaArchiver; archiving TN gazettes)"}
SNAP_RE = re.compile(r"/web/(\d{14})/")


def parse_years(spec):
    years = []
    for part in spec.split(","):
        part = part.strip()
        m = re.fullmatch(r"(\d{4})\s*-\s*(\d{4})", part)
        if m:
            years.extend(range(int(m.group(1)), int(m.group(2)) + 1))
        elif part:
            years.append(int(part))
    return sorted(set(years))


def select_pending(conn, years):
    """Distinct live URLs in `years` with no Wayback backup, oldest first."""
    rows = []
    for y in years:
        q = """
            SELECT url FROM extraordinary
            WHERE substr(issue_date,1,4) = ? AND http_status = 200
              AND (wayback_url IS NULL OR wayback_url = '') AND url LIKE '%.pdf'
            UNION
            SELECT url FROM gazettes
            WHERE year = ? AND http_status = 200
              AND (wayback_url IS NULL OR wayback_url = '') AND url LIKE '%.pdf'
            ORDER BY url
        """
        rows.extend((u, y) for (u,) in conn.execute(q, (str(y), y)))
    return rows


def parse_snapshot(final_url):
    """(wayback_url, timestamp) from a Save Page Now final URL, else (None, None)."""
    if not final_url:
        return None, None
    m = SNAP_RE.search(final_url)
    if not m:
        return None, None
    return final_url, m.group(1)


def cdx_lookup(session, url, timeout=30):
    """Return a Wayback URL for `url` if CDX has a 200 snapshot, else None."""
    try:
        r = session.get(CDX_URL, params={
            "url": url, "output": "json", "fl": "timestamp,statuscode",
            "limit": "1", "filter": "statuscode:200"}, timeout=timeout)
        if r.status_code != 200:
            return None
        data = r.json()
        if len(data) < 2:
            return None
        ts = data[1][0]
        return f"https://web.archive.org/web/{ts}/{url}", ts
    except Exception:
        return None


def save_one(session, url, timeout=90):
    """Submit one URL to Save Page Now. Returns (ok, wayback_url, ts, status)."""
    try:
        r = session.get(SAVE_BASE + url, timeout=timeout, stream=True,
                        headers=UA, allow_redirects=True)
        status = r.status_code
        final = r.url
        r.close()
    except Exception:
        return False, None, None, 0
    if status == 200:
        wb, ts = parse_snapshot(final)
        if wb:
            return True, wb, ts, status
    return False, None, None, status


def record_wayback(conn, url, wb_url, ts):
    """Store the snapshot URL on every DB row that uses this PDF URL."""
    for table in ("extraordinary", "gazettes"):
        conn.execute(
            f"UPDATE {table} SET wayback_url = COALESCE(wayback_url, ?), "
            f"wayback_date = COALESCE(wayback_date, ?) WHERE url = ?",
            (wb_url, ts, url))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--years", default="2023-2026")
    ap.add_argument("--limit", type=int, default=150, help="Max URLs to attempt this run")
    ap.add_argument("--delay", type=float, default=2.0, help="Seconds between saves")
    ap.add_argument("--max-consecutive-failures", type=int, default=10,
                    help="Stop the run after this many failures in a row (rate limit)")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args(argv)

    years = parse_years(args.years)
    init_db()
    conn = get_db()
    pending = select_pending(conn, years)
    print(f"Pending Wayback saves for {years}: {len(pending)} distinct live PDFs")
    batch = pending[:args.limit]
    if args.dry_run:
        for url, y in batch[:20]:
            print(f"  [{y}] {url}")
        print(f"(dry run: would attempt {len(batch)} URLs)")
        conn.close()
        return 0

    session = requests.Session()
    saved = verified = failed = 0
    consecutive_failures = 0
    t0 = time.time()
    for idx, (url, year) in enumerate(batch, 1):
        ok, wb, ts, status = save_one(session, url)
        if not ok and status in (429, 403, 500, 502, 503, 523):
            time.sleep(20)  # likely just saved or throttled: check CDX before retrying later
            found = cdx_lookup(session, url)
            if found:
                wb, ts = found
                ok = True
                verified += 1
        if ok:
            record_wayback(conn, url, wb, ts)
            saved += 1
            consecutive_failures = 0
        else:
            failed += 1
            consecutive_failures += 1
        if saved % 10 == 0 and ok:
            conn.commit()
        if idx % 10 == 0 or idx == len(batch):
            rate = idx / max(time.time() - t0, 1)
            print(f"  {idx}/{len(batch)} saved={saved} failed={failed} "
                  f"({rate:.2f}/s, elapsed {time.time()-t0:.0f}s)", flush=True)
        if consecutive_failures >= args.max_consecutive_failures:
            print(f"Stopping: {consecutive_failures} consecutive failures "
                  f"(last status {status}) — Wayback is rate-limiting; re-run later to resume.")
            break
        time.sleep(args.delay)
    conn.commit()
    remaining = len(select_pending(conn, years))
    conn.close()
    print(f"Done: saved={saved} (incl. {verified} CDX-verified after 429), "
          f"failed={failed}, still pending={remaining}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
