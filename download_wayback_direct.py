#!/usr/bin/env python3
"""
Download Wayback snapshots using direct known timestamps.
CDX API is rate-limited, so we use known snapshot URLs directly.
"""
import subprocess
import sys
import time
import os
import json
from pathlib import Path

OUT_DIR = Path(__file__).resolve().parent / "data" / "wayback_snapshots"
OUT_DIR.mkdir(parents=True, exist_ok=True)

# Known snapshot timestamps for the extraordinary listing pages.
# The default page (extraord_list.php) shows the CURRENT year at the time of snapshot.
# We need to find snapshots that captured each year's page.
#
# Strategy: The listing page at extraord_list.php always shows the current year's data.
# So a snapshot from 2023 shows 2023 data, from 2024 shows 2024 data, etc.
# Year-specific pages (extraord_list2023.php) may or may not exist in Wayback.

KNOWN_SNAPSHOTS = [
    # (wayback_timestamp, original_url, year_data_expected)
    ("20240226011630", "http://stationeryprinting.tn.gov.in/extraordinary/extraord_list.php", 2024),
    ("20230401004023", "http://www.stationeryprinting.tn.gov.in/extraordinary/extraord_list.php", 2023),
    ("20221107051522", "http://www.stationeryprinting.tn.gov.in/extraordinary/extraord_list.php", 2022),
]

# For years without known snapshots, we'll try common timestamps
# The site typically had the year's page updated around Jan-Feb of the next year
def generate_attempts(year):
    """Generate possible Wayback timestamps for a given year's listing page."""
    timestamps = []
    base = str(year + 1)  # The year page is typically captured the following Jan/Feb
    for month in ["01", "02", "03", "04", "06", "10", "11", "12"]:
        for day in ["01", "15", "28"]:
            timestamps.append(f"{base}{month}{day}011530")
    # Also try the year itself
    for month in ["06", "09", "12"]:
        for day in ["01", "15", "28"]:
            timestamps.append(f"{year}{month}{day}011530")
    return timestamps


def try_download(url, timestamp, output_path, label=""):
    """Try to download a specific Wayback snapshot. Returns (status_code, size)."""
    wb_url = f"https://web.archive.org/web/{timestamp}/{url}"
    r = subprocess.run([
        "curl", "-sL", "--max-time", "20",
        "-o", str(output_path),
        "-w", "%{http_code} %{size_download} %{url_effective}",
        wb_url,
    ], capture_output=True, text=True, timeout=25)

    parts = r.stdout.strip().split()
    try:
        status_code = int(parts[0]) if parts else 0
    except ValueError:
        status_code = 0
    size = int(parts[1]) if len(parts) > 1 else 0
    return status_code, size


def main():
    target_years = []
    
    if len(sys.argv) > 1:
        for arg in sys.argv[1:]:
            try:
                target_years.append(int(arg))
            except ValueError:
                pass

    if not target_years:
        target_years = list(range(2023, 2027))  # Focus on recent years

    print(f"Target years: {target_years}")
    print(f"Output dir: {OUT_DIR}")

    for year in target_years:
        print(f"\n=== Year {year} ===")

        # Try known snapshots first
        found = False
        for ts, url, expected_year in KNOWN_SNAPSHOTS:
            if expected_year == year:
                output_path = OUT_DIR / f"extraordinary_{year}_{ts}.html"
                if output_path.exists() and output_path.stat().st_size > 500:
                    print(f"  CACHED: {output_path.name}")
                    found = True
                    break

                print(f"  Trying known snapshot {ts}...")
                status, size = try_download(url, ts, output_path, f"extra_{year}")

                if status == 200 and size > 1000:
                    # Verify it has the right year's data
                    try:
                        content = output_path.read_text(encoding='latin-1')
                        if f"Extraordinary Gazette Publications {year}" in content or f"{year}" in content[:2000]:
                            print(f"  OK: {size} bytes, verified {year} data")
                            found = True
                            break
                        else:
                            print(f"  Wrong year data, removing")
                            output_path.unlink()
                    except Exception:
                        output_path.unlink()
                else:
                    print(f"  Failed: status={status}, size={size}")
                    if output_path.exists():
                        output_path.unlink()
                time.sleep(1)

        if found:
            continue

        # Try year-specific listing page URL
        url_year = f"http://www.stationeryprinting.tn.gov.in/extraordinary/extraord_list{year}.php"
        url_default = f"http://www.stationeryprinting.tn.gov.in/extraordinary/extraord_list.php"

        for url in [url_year, url_default]:
            print(f"  Trying {url.split('/')[-1]}...")
            attempts = generate_attempts(year)

            for ts in attempts:
                output_path = OUT_DIR / f"extraordinary_{year}_{ts}.html"
                if output_path.exists() and output_path.stat().st_size > 500:
                    print(f"  CACHED: {output_path.name}")
                    found = True
                    break

                status, size = try_download(url, ts, output_path)
                if status == 200 and size > 1000:
                    try:
                        content = output_path.read_text(encoding='latin-1')
                        if f"Extraordinary Gazette Publications {year}" in content or f"Publications {year}" in content:
                            print(f"  OK: {size} bytes, verified {year} data")
                            found = True
                            break
                        else:
                            output_path.unlink()
                    except Exception:
                        output_path.unlink()
                else:
                    if output_path.exists():
                        output_path.unlink()

                time.sleep(0.3)

            if found:
                break

            time.sleep(1)

        if not found:
            print(f"  NO SNAPSHOT FOUND for {year}")

    # List what we got
    print("\n=== Downloaded Files ===")
    for f in sorted(OUT_DIR.glob("extraordinary_*.html")):
        size = f.stat().st_size
        print(f"  {f.name}: {size:,} bytes")


if __name__ == "__main__":
    main()
