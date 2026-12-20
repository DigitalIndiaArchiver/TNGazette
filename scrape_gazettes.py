#!/usr/bin/env python3
"""Scrape TN Gazette extraordinary pages and save CSVs + Parquets."""
import base64, csv, io, datetime, sys, requests
from pathlib import Path

from tn_lib import (EXTRAORDINARY_COLUMNS, merge_by_key,
                    parse_extraordinary_page, read_rows, to_parquet, today_ist,
                    write_rows)
import pandas as pd

years = [
    (base64.b64encode(str(y).encode()).decode(), y)
    for y in range(2024, today_ist().year + 1)
]

HEADERS = EXTRAORDINARY_COLUMNS

failed_years = []
for b64_id, year in years:
    url = f'https://www.stationeryprinting.tn.gov.in/extra_ordinary_lists.php?id={b64_id}'
    print(f'Fetching {year}...')
    try:
        resp = requests.get(url, timeout=15)
        resp.raise_for_status()
    except requests.RequestException as e:
        print(f'  Error fetching {year}: {e}')
        failed_years.append(year)
        continue
    # Parse from the raw markup: an unclosed <td>/<tr> in the table must not
    # cascade later rows into one Subject cell (2026-11-23 incident).
    rows_by_link, shown = parse_extraordinary_page(resp.content)
    if not rows_by_link:
        print(f'  No table found for {year}')
        failed_years.append(year)
        continue
    if shown and len(rows_by_link) < shown:
        print(f'  {year}: parsed {len(rows_by_link)} of {shown} rows the page shows - refusing')
        failed_years.append(year)
        continue
    data = list(rows_by_link.values())
    
    filepath_csv = f'data/ExtraOrdinaryGazattes_{year}.csv'

    # The site only lists a recent window of issues, so a plain overwrite
    # silently drops history when that window shrinks. Merge onto whatever
    # is already on disk, keyed by PDF link; on-disk rows win.
    fresh = data
    existing = [
        r for r in read_rows(Path(filepath_csv), HEADERS)
        if r.get('Issue No') != 'Issue No'          # drop a header row if present
        and not r.get('Issue Date') == 'Issue Date'
    ]
    merged = merge_by_key(existing, fresh, 'PDF Link')
    added = len(merged) - len(existing)
    if not merged:
        print(f'  Refusing to write {filepath_csv}: no rows would remain')
        failed_years.append(year)
        continue
    write_rows(Path(filepath_csv), HEADERS, merged)
    print(f'  Saved {len(merged)} entries to {filepath_csv} (+{added} new)')

    # Also save as Parquet for machine-friendly consumption
    filepath_parquet = f'data/ExtraOrdinaryGazattes_{year}.parquet'
    to_parquet(filepath_parquet, merged, HEADERS)
    print(f'  Saved {len(merged)} entries to {filepath_parquet}')

if len(failed_years) == len(years):
    print(f'All {len(years)} years failed to scrape - failing loudly.')
    sys.exit(1)

if failed_years:
    print(f'Partial: years failed: {failed_years}')

print('Done!')
