# TN Gazette Archiver v2

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](https://opensource.org/licenses/MIT)
[![DOI](https://zenodo.org/badge/DOI/10.5281/zenodo.7855631.svg)](https://doi.org/10.5281/zenodo.7855631)

Archives Tamil Nadu government gazettes from the [Stationery and Printing Department](https://www.stationeryprinting.tn.gov.in/) website.

## What Changed in v2

The 2023 effort (v1) used CSV files and a single monolithic scraper. This version is a complete rewrite:

- **SQLite database** replaces CSV files as the source of truth (`data/tngazette.db`)
- **URL pattern engine** handles all format eras (2008–2026): hyphens, underscores, year suffixes
- **Construct-from-metadata**: builds PDF URLs even when listing pages don't include direct links
- **404 checker**: concurrent source + Wayback availability checks
- **Non-archival mode**: works without Wayback Machine for live scraping
- **Incremental**: run any time, only fetches new/unchecked data
- **Automated**: GitHub Actions workflow runs weekly

## Current Data

| Type | Total | On Wayback | Unreachable |
|------|-------|------------|-------------|
| Extraordinary | 6,160 | 5,978 (97%) | 6,160 (site down) |
| Regular Gazettes | 6,557 | 6,474 (99%) | 6,557 (site down) |
| Gazette Issues | 746 | — | — |

Years covered: **2008–2024** (site down since ~2024, no 2025–2026 data)

## URL Pattern Evolution

| Era | Extraordinary Format | Gazette Format |
|-----|---------------------|---------------|
| 2008 | `358-Ex-VI-1.pdf` | `VI-1-39.pdf` |
| 2009–2016 | `100-Ex-II-2.pdf` | `10-II-2.pdf` |
| 2017–2022 | `100_Ex_II_2.pdf` | `10_II_2.pdf` |
| 2023+ | `116_Ex_IV_2_2023.pdf` | `16_III_1b_2023.pdf` |

## Setup

```bash
pip install requests beautifulsoup4 pandas
python scraper.py init
python scraper.py import-csv  # Import existing CSVs into DB
```

## Usage

### Scrape
```bash
# Scrape all years (live → Wayback fallback)
python scraper.py scrape --years 2008-2026

# Scrape only extraordinary, Wayback only
python scraper.py scrape --years 2024-2026 --mode wayback --type extraordinary

# Scrape from a pre-downloaded HTML file
python batch_import.py path/to/snapshot.html 2024
```

### Check URL Availability
```bash
# Check extraordinary URLs against source + Wayback
python scraper.py check --table extraordinary --concurrency 20

# Bulk Wayback check (efficient prefix queries)
python check_404_bulk.py extraordinary

# Mark all as unreachable (site is down)
python check_404_bulk.py extraordinary --mark-unreachable

# Generate availability report
python check_404_bulk.py extraordinary --report
```

### Construct Missing URLs
```bash
# Build PDF URLs from listing metadata (for pages without direct links)
python scraper.py construct --years 2008-2026
```

### Reports & Stats
```bash
python scraper.py report
python scraper.py report --format json
python scraper.py stats
```

### Export
```bash
python scraper.py export-csv  # Export DB → CSV for backward compatibility
```

## Project Structure

```
├── scraper.py           # Main CLI tool (scrape, check, construct, report)
├── gazette_db.py        # SQLite database layer + CSV import/export
├── url_patterns.py      # URL construction/parsing across all format eras
├── check_404_bulk.py    # Efficient batch 404 + Wayback checker
├── batch_import.py      # Import from pre-downloaded HTML snapshots
├── download_wayback.py  # Download Wayback snapshots via CDX
├── tn_gazette_archiver.py  # Original v1 scraper (kept for reference)
├── data/
│   ├── tngazette.db         # SQLite database (source of truth)
│   ├── wayback_snapshots/   # Downloaded Wayback HTML snapshots
│   ├── ExtraOrdinaryGazattes.csv  # Exported CSV
│   ├── ExtraOrdinaryGazattes_2023.csv
│   ├── Gazattes.csv
│   ├── Gazattes_2023.csv
│   ├── GazatteIssues.csv
│   └── GazatteIssues_2023.csv
└── .github/workflows/
    └── refresh.yml     # Weekly automated refresh
```

## Automated Maintenance

The GitHub Actions workflow runs weekly to:
1. Check if the source site is back online
2. Scrape any new listings
3. Check URL availability (source + Wayback)
4. Generate updated reports
5. Export fresh CSVs

## Notes

- The source site (`stationeryprinting.tn.gov.in`) has been **unreachable since ~2024**
- All pre-2023 PDFs were successfully archived to the Wayback Machine in the 2023 effort
- 2023 data was supplemented with 86 additional entries from Wayback snapshots
- 2024 data (37 extraordinary entries) imported from Wayback snapshot dated Feb 2024
- No 2025 or 2026 data exists yet (site was down before these could be scraped)
