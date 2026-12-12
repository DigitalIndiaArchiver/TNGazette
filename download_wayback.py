#!/usr/bin/env python3
"""
Download Wayback Machine snapshots of TN Gazette listing pages.
Fast: uses CDX to find exact snapshot URLs, then downloads with curl.
"""
import subprocess
import sys
import time
import os
import json
from pathlib import Path

OUT_DIR = Path(__file__).resolve().parent / "data" / "wayback_snapshots"
OUT_DIR.mkdir(parents=True, exist_ok=True)

LISTING_URLS = {
    "extraordinary": [
        "http://stationeryprinting.tn.gov.in/extraordinary/extraord_list.php",
    ],
    "gazette": [
        "http://stationeryprinting.tn.gov.in/gazette/gazette_list.php",
    ],
}

# Also year-specific listing pages
for year in range(2008, 2027):
    LISTING_URLS.setdefault("extraordinary", []).append(
        f"http://stationeryprinting.tn.gov.in/extraordinary/extraord_list{year}.php"
    )
    LISTING_URLS.setdefault("gazette", []).append(
        f"http://stationeryprinting.tn.gov.in/gazette/gazette_list{year}.php"
    )


def cdx_lookup(url):
    """Use CDX API to find the latest snapshot of a URL."""
    r = subprocess.run([
        "curl", "-sL", "--max-time", "15",
        "http://web.archive.org/cdx/search/cdx",
        "-d", f"url={url}",
        "-d", "output=json",
        "-d", "fl=timestamp,original,statuscode",
        "-d", "limit=1",
        "-d", "reverse=true",
        "-d", "filter=statuscode:200",
    ], capture_output=True, text=True, timeout=20)

    if r.returncode != 0:
        return None

    try:
        data = json.loads(r.stdout)
        if len(data) < 2:
            return None
        return {
            "timestamp": data[1][0],
            "url": data[1][1],
            "status": data[1][2],
        }
    except (json.JSONDecodeError, IndexError):
        return None


def download_snapshot(snapshot_url, output_path):
    """Download a Wayback snapshot."""
    r = subprocess.run([
        "curl", "-sL", "--max-time", "30",
        "-o", str(output_path),
        "-w", "%{http_code} %{size_download}",
        f"https://web.archive.org/web/{snapshot_url}",
    ], capture_output=True, text=True, timeout=40)

    parts = r.stdout.strip().split()
    status_code = int(parts[0]) if parts else 0
    size = int(parts[1]) if len(parts) > 1 else 0
    return status_code, size


def main():
    pages_to_check = []
    
    if len(sys.argv) > 1 and sys.argv[1] == "--extraordinary":
        pages_to_check = list(set(LISTING_URLS["extraordinary"]))
    elif len(sys.argv) > 1 and sys.argv[1] == "--gazette":
        pages_to_check = list(set(LISTING_URLS["gazette"]))
    elif len(sys.argv) > 1 and sys.argv[1] == "--year":
        year = sys.argv[2]
        pages_to_check = [
            f"http://stationeryprinting.tn.gov.in/extraordinary/extraord_list{year}.php",
            f"http://stationeryprinting.tn.gov.in/extraordinary/extraord_list.php",
            f"http://stationeryprinting.tn.gov.in/gazette/gazette_list{year}.php",
            f"http://stationeryprinting.tn.gov.in/gazette/gazette_list.php",
        ]
    else:
        # Default: check all year-specific extraordinary listing pages
        for year in range(2008, 2027):
            pages_to_check.append(
                f"http://stationeryprinting.tn.gov.in/extraordinary/extraord_list{year}.php"
            )
            pages_to_check.append(
                f"http://stationeryprinting.tn.gov.in/gazette/gazette_list{year}.php"
            )

    print(f"Checking {len(pages_to_check)} listing pages via CDX...")

    results = []
    for url in pages_to_check:
        fname = url.split("/")[-1].replace(".php", "").replace("/", "_")
        if not fname:
            fname = "index"

        # Extract year from URL
        year = None
        for y in range(2008, 2027):
            if str(y) in url:
                year = y
                break

        snapshot = cdx_lookup(url)
        if not snapshot:
            print(f"  NO SNAPSHOT: {url}")
            continue

        output_path = OUT_DIR / f"{fname}_{snapshot['timestamp']}.html"

        if output_path.exists() and output_path.stat().st_size > 500:
            print(f"  CACHED: {url} ({output_path.name})")
            results.append({
                "url": url, "year": year,
                "snapshot": snapshot, "path": str(output_path)
            })
            continue

        print(f"  DOWNLOADING: {url} (snapshot: {snapshot['timestamp']})")
        status, size = download_snapshot(snapshot["url"], str(output_path))

        if status == 200 and size > 500:
            print(f"    OK: {size} bytes")
            results.append({
                "url": url, "year": year,
                "snapshot": snapshot, "path": str(output_path)
            })
        else:
            print(f"    FAILED: status={status}, size={size}")
            if output_path.exists():
                output_path.unlink()

        time.sleep(0.5)  # Rate limit

    print(f"\n=== Results ===")
    print(f"Downloaded/available: {len(results)} pages")

    # Save results as JSON for the import step
    with open(OUT_DIR / "download_manifest.json", "w") as f:
        json.dump(results, f, indent=2)

    print(f"Manifest saved to {OUT_DIR / 'download_manifest.json'}")


if __name__ == "__main__":
    main()
