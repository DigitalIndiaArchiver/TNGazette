#!/usr/bin/env python3
"""Backfill ``wayback_url`` from Wayback CDX for rows missing one.

The weekly checker only records snapshots for dead/unchecked rows, so live
PDFs with existing snapshots stay unrecorded (verified 2026-12: 211 G.O.
PDFs snapshotted but not in the DB). This one-off pass queries each
``extraordinary/<year>/`` and ``gazette/<year>/`` CDX prefix (cached under
``$CDX_CACHE`` or ``/tmp/opencode/cdx`` when present) and fills
``wayback_url``/``wayback_date`` where a 200 capture exists. It never touches
``http_status`` or ``notes``. Dry-run by default counts only; ``--apply``
writes. Regenerate CSVs afterwards with ``scraper.py export-csv``.
"""

import argparse
import json
import re
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DB_PATH = ROOT / "data" / "tngazette.db"
CACHE = Path("/tmp/opencode/cdx")


def norm(u):
    if not u:
        return ""
    from urllib.parse import unquote
    u = re.sub(r"^https?://", "", u.strip())
    u = re.sub(r"^www\.", "", u)
    # CDX canonicalizes %28/%29/%20 in urlkeys; decode both sides so older
    # encoded-paren URLs (e.g. 139-Ex-III%201%28b%29.pdf) still match.
    return unquote(u.split("?", 1)[0]).lower()


def fetch_prefix(prefix, cache_name):
    """prefix like stationeryprinting.tn.gov.in/extraordinary/2023/ -> {norm: (ts, original)}"""
    cache = CACHE / cache_name
    if cache.exists():
        try:
            data = json.loads(cache.read_text(encoding="utf-8"))
            return {norm(r[0]): (r[1], r[0]) for r in data[1:]}
        except Exception:
            pass
    params = (f"url={prefix}&matchType=prefix&output=json"
              f"&fl=original,timestamp&filter=statuscode:200"
              f"&collapse=urlkey&limit=100000")
    for attempt in range(4):
        r = subprocess.run(
            ["curl", "-sL", "--max-time", "120",
             "https://web.archive.org/cdx/search/cdx", "-d", params],
            capture_output=True, text=True, timeout=150)
        try:
            data = json.loads(r.stdout)
            out = {norm(row[0]): (row[1], row[0]) for row in data[1:]}
            cache.write_text(json.dumps(data), encoding="utf-8")
            return out
        except Exception:
            wait = 15 * (attempt + 1)
            print(f"  retry {attempt + 1} for {prefix} after {wait}s "
                  f"(got {len(r.stdout)} bytes)", flush=True)
            time.sleep(wait)
    return {}


def fmt_date(table, ts):
    if table == "gazettes" and len(ts) == 14:
        return f"{ts[:4]}-{ts[4:6]}-{ts[6:8]} {ts[8:10]}:{ts[10:12]}:{ts[12:14]}"
    return ts


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--apply", action="store_true", help="write updates (default: dry run)")
    ap.add_argument("--years", default="2008-2026")
    args = ap.parse_args(argv)
    lo, hi = (int(x) for x in args.years.split("-"))
    CACHE.mkdir(parents=True, exist_ok=True)

    cdx = {}
    for table, dirname in (("extraordinary", "extraordinary"), ("gazettes", "gazette")):
        for y in range(lo, hi + 1):
            prefix = f"stationeryprinting.tn.gov.in/{dirname}/{y}/"
            got = fetch_prefix(prefix, f"{dirname}_{y}.json")
            cdx.update(got)
            print(f"{prefix}: {len(got)} captures", flush=True)
            time.sleep(3)
    print(f"total distinct snapshotted URLs: {len(cdx)}")

    conn = sqlite3.connect(str(DB_PATH))
    conn.row_factory = sqlite3.Row
    cur = conn.cursor()
    total_updates = 0
    for table in ("extraordinary", "gazettes"):
        rows = cur.execute(
            f"SELECT id, url FROM {table} WHERE url IS NOT NULL AND url != '' "
            f"AND (wayback_url IS NULL OR wayback_url = '')").fetchall()
        updates = []
        for r in rows:
            hit = cdx.get(norm(r["url"]))
            if hit:
                ts, original = hit
                updates.append((f"https://web.archive.org/web/{ts}/{original}",
                                fmt_date(table, ts), r["id"]))
        print(f"{table}: {len(updates)} rows to backfill (of {len(rows)} missing)")
        total_updates += len(updates)
        if args.apply and updates:
            cur.executemany(
                f"UPDATE {table} SET wayback_url=?, wayback_date=? WHERE id=?", updates)
            conn.commit()
            print(f"{table}: applied {len(updates)} updates")
    conn.close()
    print("APPLIED" if args.apply else "DRY RUN", total_updates, "updates")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
