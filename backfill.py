#!/usr/bin/env python3
"""
Backfill the database from the live TN Stationery & Printing site.

The site came back online in 2026 with a redesigned set of pages. This script
replaces the rows for the requested years with fresh data, keeping any Wayback
metadata that was already recorded, then optionally checks the new PDF URLs.

Usage:
    python backfill.py --years 2023-2026
    python backfill.py --years 2024-2026 --no-check
    python backfill.py --years 2023-2026 --keep-existing   # additive only
"""

import argparse
from datetime import datetime, timezone

from gazette_db import get_db, init_db, get_stats
from scraper import (
    check_urls,
    get_session,
    parse_year_range,
    scrape_extraordinary,
    scrape_gazettes,
)


def normalize_url(url: str) -> str:
    if not url:
        return ""
    return url.strip().replace("http://", "https://").rstrip("/")


def _year_clause(column: str, years: list[int]) -> tuple[str, list[str]]:
    placeholders = ",".join("?" for _ in years)
    return f"{column} IN ({placeholders})", [str(y) for y in years]


def collect_wayback(conn, years: list[int], page_type: str = "all") -> dict[str, tuple[str, str]]:
    """Remember Wayback URLs before replacing the rows for these years."""
    saved: dict[str, tuple[str, str]] = {}
    if page_type in ("all", "extraordinary"):
        where, params = _year_clause("substr(issue_date, 1, 4)", years)
        for row in conn.execute(
            f"SELECT url, wayback_url, wayback_date FROM extraordinary "
            f"WHERE {where} AND wayback_url IS NOT NULL AND wayback_url != ''",
            params,
        ):
            key = normalize_url(row["url"])
            if key:
                saved[key] = (row["wayback_url"], row["wayback_date"])

    if page_type in ("all", "gazettes"):
        where, params = _year_clause("year", years)
        for row in conn.execute(
            f"SELECT url, wayback_url, wayback_date FROM gazettes "
            f"WHERE {where} AND wayback_url IS NOT NULL AND wayback_url != ''",
            params,
        ):
            key = normalize_url(row["url"])
            if key:
                saved[key] = (row["wayback_url"], row["wayback_date"])
    return saved


def delete_years(conn, years: list[int], page_type: str = "all") -> dict[str, int]:
    """Remove the rows for the target years so the live site is authoritative."""
    deleted = {}
    if page_type in ("all", "extraordinary"):
        where, params = _year_clause("substr(issue_date, 1, 4)", years)
        deleted["extraordinary"] = conn.execute(
            f"DELETE FROM extraordinary WHERE {where}", params
        ).rowcount

    if page_type in ("all", "gazettes"):
        where, params = _year_clause("year", years)
        deleted["gazettes"] = conn.execute(
            f"DELETE FROM gazettes WHERE {where}", params
        ).rowcount
        deleted["gazette_issues"] = conn.execute(
            f"DELETE FROM gazette_issues WHERE {where}", params
        ).rowcount
    conn.commit()
    return deleted


def restore_wayback(conn, saved: dict[str, tuple[str, str]]) -> int:
    updated = 0
    for url, (wayback_url, wayback_date) in saved.items():
        for table in ("extraordinary", "gazettes"):
            cur = conn.execute(
                f"""
                UPDATE {table}
                SET wayback_url = COALESCE(wayback_url, ?),
                    wayback_date = COALESCE(wayback_date, ?)
                WHERE replace(url, 'http://', 'https://') = ?
                """,
                (wayback_url, wayback_date, url),
            )
            updated += cur.rowcount
    conn.commit()
    return updated


def main():
    parser = argparse.ArgumentParser(description="Backfill from the live TN Gazette site")
    parser.add_argument("--years", default="2023-2026", help="Year range (default: 2023-2026)")
    parser.add_argument("--type", choices=["all", "extraordinary", "gazettes"], default="all",
                        help="What to backfill (default: all)")
    parser.add_argument("--mode", choices=["live", "wayback", "auto"], default="live")
    parser.add_argument("--keep-existing", action="store_true",
                        help="Do not delete existing rows for these years first")
    parser.add_argument("--no-check", action="store_true",
                        help="Skip the post-import HTTP status check")
    args = parser.parse_args()

    years = parse_year_range(args.years)
    print(f"Backfilling years: {years} (mode={args.mode}, type={args.type})")
    init_db()

    conn = get_db()
    saved = collect_wayback(conn, years, args.type)
    print(f"Saved Wayback metadata for {len(saved)} URLs")

    if not args.keep_existing:
        deleted = delete_years(conn, years, args.type)
        print("Deleted existing rows:", deleted)

    conn.close()

    session = get_session()
    if args.type in ("all", "extraordinary"):
        new_extra = scrape_extraordinary(years, args.mode, session)
        print(f"\nNew extraordinary rows: {new_extra}")

    if args.type in ("all", "gazettes"):
        new_issues, new_gazettes = scrape_gazettes(years, args.mode, session)
        print(f"New gazette issues: {new_issues}, new gazette parts: {new_gazettes}")

    conn = get_db()
    restored = restore_wayback(conn, saved)
    print(f"Restored Wayback metadata on {restored} rows")
    conn.close()

    if not args.no_check:
        print("\n--- Checking new PDF URLs ---")
        if args.type in ("all", "extraordinary"):
            check_urls("extraordinary", concurrency=20, only_unchecked=True,
                       check_wayback=False, years=years)
        if args.type in ("all", "gazettes"):
            check_urls("gazettes", concurrency=20, only_unchecked=True,
                       check_wayback=False, years=years)

    print(f"\nFinished: {datetime.now(timezone.utc).isoformat()}")
    for key, value in get_stats().items():
        print(f"  {key}: {value}")


if __name__ == "__main__":
    main()
