# TN Gazette Archiver v2

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](https://opensource.org/licenses/MIT)
[![DOI](https://zenodo.org/badge/DOI/10.5281/zenodo.7855631.svg)](https://doi.org/10.5281/zenodo.7855631)

Archives Tamil Nadu government gazettes from the [Stationery and Printing Department](https://www.stationeryprinting.tn.gov.in/) website.

## 🎬 Launch film

[![TN Gazette Archiver — launch film](docs/launch-video-poster.jpg)](docs/launch-video.mp4)

▶ **[Watch the 49-second launch film](docs/launch-video.mp4)** (MP4, 12 MB) — why the
archive exists, live search in action, and the numbers behind 19 years of gazettes.
தமிழ் பதிப்பு: **[தமிழ் வீடியோவைப் பாருங்கள்](docs/launch-video-ta.mp4)** (Tamil version, 70s, MP4)

## Project dashboard (GitHub Pages)

**https://srikanthlogic.github.io/TNGazette/** — built and published to the `gh-pages`
branch by `.github/workflows/pages.yml` (Pages source: branch `gh-pages`; no Jekyll).
The homepage is the public landing page (why the archive matters, searchable index
loaded from `search-index.json`, browse-by-year links to the source site, downloads).
Repo management lives separately at **`/dashboard.html`**:

- Archive coverage & availability by year (live vs Wayback-only vs dead), source-site status
- Project activity (commits/month, contributors, recent commits)
- Automation run status (build-time snapshot in `data.json`, refreshed live in the browser via the GitHub API)
- Downloadable data artifacts (SQLite DB, CSV exports, report) with sizes and SHA-256 checksums

It redeploys on pushes to `main` touching `site/`, `scripts/build_site.py`, or `data/`,
after each Weekly Gazette Refresh completes, and weekly on Tuesdays. Pages source is the
`gh-pages` branch (Settings → Pages → Deploy from a branch).

**Branch previews:** `.github/workflows/preview.yml` publishes a preview build of every
non-`main` branch (and same-repo PR) to
`https://srikanthlogic.github.io/TNGazette/preview/<branch-slug>/`
(branch slashes become `-`), indexed at `/preview/`, and comments the URL on PRs.
Previews carry a “preview build” banner and never overwrite production. Fork PRs
cannot publish (read-only tokens) and get the build as an Actions artifact instead.

Build it locally:

```bash
python scripts/build_site.py --out _site --no-probe   # --runs-json runs.json to embed run status
python -m http.server -d _site 8000
```

## What Changed in v2

The 2023 effort (v1) used CSV files and a single monolithic scraper. This version is a complete rewrite:

- **SQLite database** replaces CSV files as the source of truth (`data/tngazette.db`)
- **URL pattern engine** handles all format eras (2008–2026): hyphens, underscores, year suffixes
- **Construct-from-metadata**: builds PDF URLs even when listing pages don't include direct links
- **404 checker**: concurrent source + Wayback availability checks
- **Non-archival mode**: works without Wayback Machine for live scraping
- **Incremental**: run any time, only fetches new/unchecked data
- **Automated**: GitHub Actions workflow runs weekly

### 2026 site redesign

The TN Stationery & Printing site was unavailable for a while and returned in 2026 with a
new layout and HTTPS-only pages. The scraper was updated for it:

- Listing pages now use base64-encoded year ids:
  - Extraordinary: `https://www.stationeryprinting.tn.gov.in/extra_ordinary_lists.php?id=MjAyNg==`
  - Regular gazettes: `https://www.stationeryprinting.tn.gov.in/Gazette_Publications_2008.php?id=MjAyNg==`
- The extraordinary table gained `Subject`, `Notification No`, `Part & Section` and
  `Extraordinary Type` columns, and **one PDF can cover many notifications**. Rows are therefore
  keyed by a content hash (`uid`) instead of `(issue_no, issue_date, gazette_number)`.
- Detail pages link to PDFs with unquoted backslash paths
  (`href=gazette\2026\49_VI_4_2026.pdf`); the parser normalises these to HTTPS URLs.
- Pages are parsed with **lxml**, which repairs the site's malformed/nested table markup
  (`html.parser` silently drops rows).

## Current Data

| Type | Total | Live (HTTP 200) | Dead links | Wayback backup |
|------|-------|-----------------|------------|----------------|
| Extraordinary | 12,165 | 11,731 | 434 | 327 of the dead links |
| Regular Gazettes | 8,183 | 8,113 | 66 | 28 of the dead links |
| Gazette Issues | 932 | — | — | — |

Overall 12,058 extraordinary rows (99.1%) and 8,141 gazette rows (99.5%) are reachable from the
live site or the Wayback Machine. Years covered: **2008–2026** (19 years).
Entries ≠ PDFs: 20,348 entries map to 16,449 distinct PDFs, since one extraordinary PDF
often contains many notifications.

## URL Pattern Evolution

| Era | Extraordinary Format | Gazette Format |
|-----|---------------------|---------------|
| 2008 | `358-Ex-VI-1.pdf` | `VI-1-39.pdf` |
| 2009–2016 | `100-Ex-II-2.pdf` | `10-II-2.pdf` |
| 2017–2022 | `100_Ex_II_2.pdf` | `10_II_2.pdf` |
| 2023+ | `116_Ex_IV_2_2023.pdf` | `16_III_1b_2023.pdf` |

## Setup

```bash
pip install -r requirements.txt
python scraper.py init
python scraper.py import-csv  # Optional: import legacy CSVs into the DB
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

### Backfill after a site change

`backfill.py` refreshes the years you name from the live site. It preserves existing Wayback
metadata, replaces the rows for those years, then checks the new PDF URLs.

```bash
# Refresh extraordinary + gazettes for a range
python backfill.py --years 2023-2026

# Refresh only extraordinary, keep existing rows, skip URL checks
python backfill.py --years 2008-2022 --type extraordinary --keep-existing --no-check
```

### Check URL Availability

```bash
# Check extraordinary URLs against source + Wayback
python scraper.py check --table extraordinary --concurrency 20

# Only re-check specific years
python scraper.py check --table extraordinary --years 2023-2026

# Re-check everything, not just unchecked rows
python scraper.py check --table gazettes --all

# Bulk Wayback check (efficient prefix queries)
python check_404_bulk.py extraordinary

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
├── gazette_db.py        # SQLite database layer, schema migration + CSV import/export
├── url_patterns.py      # URL construction/parsing across all format eras
├── backfill.py          # Replace/refresh years from the live site
├── check_404_bulk.py    # Efficient batch 404 + Wayback checker
├── batch_import.py      # Import from pre-downloaded HTML snapshots
├── archive_wayback.py   # Submit missing 2023+ PDFs to Wayback Save Page Now (resumable, rate-limited)
├── tests/               # Regression tests (python -m unittest discover -s tests)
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
├── docs/
│   └── launch-video.mp4   # Launch film (49s, 1080p) + poster image
├── AGENTS.md              # Agent/contributor notes — read before editing
├── scripts/
│   ├── build_site.py      # Builds the GitHub Pages dashboard (_site/)
│   └── publish_pages.sh   # Publishes _site to gh-pages branch (root or preview/<branch>/)
├── site/
│   ├── template.html      # Dashboard template
│   └── assets/            # CSS + JS (live run-status refresh)
└── .github/workflows/
    ├── refresh.yml     # Weekly automated refresh (+ data artifact upload)
    ├── pages.yml       # Publishes the dashboard (production) to gh-pages
    ├── preview.yml     # Publishes per-branch previews under /preview/<branch>/
    └── datasette.yml   # Validates data/ DB in Datasette (inspect + serve smoke test)
```

## Database Schema Notes

- `extraordinary.uid` is a SHA-1 of `(issue_no, issue_date, gazette_number, subject,
  notification_no)` and is unique. Many notifications can share one PDF, so the URL is not unique.
- `gazettes` has a unique index on `(COALESCE(issue_id, -1), part, url)`.
- `gazette_issues` is unique on `(year, issue_no, issue_date)`, because the site occasionally
  reuses an issue number on a different date.
- `init_db()` migrates older databases in place: it rebuilds `extraordinary` with the new columns
  and removes exact duplicate gazette rows before creating the index.

## Automated Maintenance

> **Note:** `refresh.yml` runs from the default branch (`main`) on Mondays 06:00 UTC
> and on manual dispatch. The v1 workflows (`main.yml`, `workflow_updater.yml`) were
> removed: the v1 archiver would overwrite the v2 CSV exports.

The GitHub Actions workflow runs weekly to:

1. Check that the source site is online
2. Scrape new listings for the current years
3. Fall back to Wayback when the site is unavailable
4. Check URL availability (source + Wayback)
5. Generate updated reports
6. Export fresh CSVs

## Notes

- The source site is live again as of December 2026 at
  `https://www.stationeryprinting.tn.gov.in/`.
- All pre-2023 PDFs were successfully archived to the Wayback Machine in the 2023 effort.
- 2023 data was supplemented with 86 additional entries from Wayback snapshots.
- 2024 data (37 extraordinary entries) was originally imported from a February 2024 snapshot.
- 2023–2026 extraordinary + gazette data was backfilled from the redesigned site in December 2026.
