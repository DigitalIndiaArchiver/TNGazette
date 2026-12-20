#!/usr/bin/env python3
"""Scrape ordinary gazette issues + part listings from the redesigned site.

Writes/merges data/Gazattes_{year}.csv (+ .parquet) and
data/GazatteIssues_{year}.csv (+ .parquet), split by issue-date year.

The listing page exposes only the most recent ~38 weekly issues, so each
run merges freshly fetched rows into the existing year files (URL is the
join key; rows already on disk win, preserving their Wayback status).

The site blocks non-India IPs — run from an Indian vantage point (see
README, 'Where scraping runs'). Exits 1 when zero issues are fetched.
"""
import argparse
import sys
import time
from datetime import datetime
from pathlib import Path

from tn_lib import (BASE_URL, GAZATTES_COLUMNS, ISSUES_COLUMNS, b64_year,
                    listing_url, merge_by_key, norm_href, parse_issue_listing,
                    parse_ordinary_page, read_rows, split_issue_text,
                    to_parquet, today_ist, write_rows)

DATA_DIR = "data"


def fetch(session, url, timeout=30):
    resp = session.get(url, timeout=timeout)
    resp.raise_for_status()
    return resp.content


def read_existing(path):
    cols = GAZATTES_COLUMNS if "Gazattes_" in path.name else ISSUES_COLUMNS
    return read_rows(path, cols)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--year", type=int, default=today_ist().year,
                        help="Year id to request from the listing page")
    parser.add_argument("--delay", type=float, default=0.7,
                        help="Seconds between requests (be polite)")
    parser.add_argument("--proxy", default="",
                        help="Proxy URL for geo-blocked networks, e.g. "
                             "socks5h://127.0.0.1:31080 from an SSH -D tunnel "
                             "to an Indian host (needs pysocks)")
    args = parser.parse_args()

    import requests
    session = requests.Session()
    if args.proxy:
        session.proxies = {"http": args.proxy, "https": args.proxy}
    session.headers["User-Agent"] = (
        "TNGazette Archiver (github.com/DigitalIndiaArchiver/TNGazette)")

    url = listing_url(args.year)
    print(f"Fetching ordinary gazette issue listing for {args.year}...")
    listing_html = fetch(session, url).decode("utf-8", errors="replace")
    issues = parse_issue_listing(listing_html)
    print(f"  {len(issues)} issues listed")
    if not issues:
        print("No issues parsed from listing — site layout changed or blocked.")
        sys.exit(1)

    rows = []
    for i, issue in enumerate(issues, 1):
        page = fetch(session, issue["URL"]).decode("utf-8", errors="replace")
        detail, shown = parse_ordinary_page(page)
        if shown and len(detail) < shown:
            print(f"  [{i}/{len(issues)}] issue {issue['Issue No']}: parsed "
                  f"{len(detail)} of {shown} parts the page shows — refusing to write it")
            sys.exit(3)
        for part, content, pdf_url in detail:
            rows.append([part, content, pdf_url,
                         issue["Date"].strftime("%Y-%m-%d"),
                         issue["Issue No"], False, "", ""])
        print(f"  [{i}/{len(issues)}] issue {issue['Issue No']} "
              f"({issue['Date'].date()}): {len(detail)} parts")
        time.sleep(args.delay)

    gazattes = [dict(zip(GAZATTES_COLUMNS, r)) for r in rows]
    years = sorted({d.year for d in (issue["Date"] for issue in issues)})
    for year in years:
        issues_year = [{"Issue No": i["Issue No"], "Issue No and Date": i["Issue No and Date"],
                        "Date": i["Date"].strftime("%Y-%m-%d"), "URL": i["URL"]}
                       for i in issues if i["Date"].year == year]
        gazattes_year = [g for g in gazattes if g["Date"].startswith(str(year))]

        issues_path = f"{DATA_DIR}/GazatteIssues_{year}.csv"
        gazattes_path = f"{DATA_DIR}/Gazattes_{year}.csv"
        issues_merged = merge_by_key(read_existing(Path(issues_path)), issues_year, "URL")
        gazattes_merged = merge_by_key(read_existing(Path(gazattes_path)), gazattes_year, "URL")

        write_rows(Path(issues_path), ISSUES_COLUMNS, issues_merged)
        write_rows(Path(gazattes_path), GAZATTES_COLUMNS, gazattes_merged)
        to_parquet(issues_path.replace(".csv", ".parquet"), issues_merged, ISSUES_COLUMNS)
        to_parquet(gazattes_path.replace(".csv", ".parquet"), gazattes_merged, GAZATTES_COLUMNS)
        print(f"  {year}: {len(gazattes_merged)} parts, "
              f"{len(issues_merged)} issues -> {gazattes_path}")

    total_fetched = len(gazattes)
    if total_fetched == 0:
        print("Fetched issues but zero part rows parsed — site layout changed.")
        sys.exit(1)
    print(f"Done: {len(issues_df)} issues, {total_fetched} part rows fetched.")


if __name__ == "__main__":
    main()
