# TN Gazette Archiver — agent notes

Hard-won facts only. README.md describes the product; this file is about not breaking things.

## Source of truth

- `data/tngazette.db` (SQLite, committed to git, ~21 MB) is the source of truth. The CSVs in `data/` are **exports** — never hand-edit them; regenerate with `python scraper.py export-csv` (all three tables).
- The weekly bot commits DB+CSV changes to `main` ("Auto-refresh: …"). Expect `main` to move without you; rebase before pushing.
- One PDF often contains **many** extraordinary notifications. Identity is `extraordinary.uid` (SHA-1 of issue/date/part/subject/notification), never the URL. "Entries" (DB rows) ≠ "distinct PDFs" (unique URLs) — don't conflate the counts.

## Commands

```bash
.venv/bin/python -m unittest discover -s tests          # all tests (stdlib unittest; CI runs them via pytest)
.venv/bin/python -m unittest tests.test_archive_wayback.TestSelectPending.test_parse_years  # single test
.venv/bin/python -m py_compile *.py scripts/build_site.py
python scraper.py init|stats|report|export-csv|import-csv
python scraper.py scrape  --years 2023-2026 --mode live --type extraordinary
python scraper.py check   --table extraordinary --concurrency 25 --no-wayback
python scripts/build_site.py --out _site --no-probe     # local Pages build; --no-probe skips live-site HEAD
python archive_wayback.py --years 2023-2026 --limit 100 --delay 20
```

- No lint/typecheck/formatter is configured. Don't invent gates; `py_compile` + tests are the verification bar.
- Interpreter: the project `.venv` is Python 3.10.16 (requirements.txt); the Weekly Extract workflow (`main.yml`) also uses 3.10, while the Pages/refresh workflows use 3.12. Timestamps: use `gazette_db.now_iso()` (`datetime.utcnow()` is deprecated).

## Scraper quirks (all previously caused silent data bugs)

- Parse with **lxml** (`scraper.make_soup`): the source site's malformed tables lose rows under `html.parser`.
- Modern pages use base64 year ids (`extra_ordinary_lists.php?id=MjAyNg==`) and unquoted backslash hrefs — `_normalize_pdf_url` handles both; don't add ad-hoc URL string surgery elsewhere.
- `url_patterns.construct_*_url` era-gates by year (2023+ suffix only from 2023). Callers take `[0]` — keep the gating or old-year URLs come out wrong.
- `http_status`: `200` live, `404` dead, `-1` source unreachable at check time, `NULL` unchecked. A row can be dead-but-WAYBACK-backed (`wayback_url` set) — reachable ≠ live.
- `batch_import.py` must delegate to `scraper.parse_extraordinary_listing` (sets `uid`, modern layout). Its old standalone parser inserted NULL-uid rows that defeated dedupe.

## GitHub Actions / Pages (non-obvious, all load-bearing)

- **Scheduled workflows only run from the default branch.** A new/changed cron on a feature branch does nothing until merged to `main`.
- Bot pushes with `GITHUB_TOKEN` don't trigger `push` workflows. Chain via `workflow_run` (refresh → Pages) and weekly schedules instead.
- Pages source is the **`gh-pages` branch** (`legacy` build type), not an Actions artifact. `pages.yml` (main) publishes `_site` to the root via `scripts/publish_pages.sh _site ""`; `preview.yml` publishes non-main branches/PRs to `preview/<branch-slug>/` and preserves production. **Never hand-edit or commit to `gh-pages` directly** — it is generated output. Fork PRs can't publish previews (read-only tokens); they get a build artifact instead.
- Homepage (`index.html`) is the end-user landing page; repo management (activity/runs/checksums) is only in `dashboard.html`. Keep it that way.
- The agent catalog (`catalog/<year>.json`, `artifacts/catalog.jsonl.gz`, from `scripts/build_catalog.py`) is a **separate** index from `search-index.json` — never merge them (search depends on the compact keys/order; catalog rows are per-notification, never deduped by URL, since one PDF carries many notifications). `site/prompts/template.json` is the single prompt contract; `site/assets/prompt.js` must stay in sync with it (tested). `site/about.html` supersedes `docs/about.html` (skipped in `copy_org_docs`).
- The G.O. index (`go/index.json` via `scripts/build_go_index.py`, page `/go.html`) is **parsed at build time** from `notification_no`/`subject` G.O. references in the DB — it covers only G.O.s published in the gazette, not the full tn.gov.in G.O. archive. Parse rate ~98% of G.O.-mentioning rows; verify in the PDF. Builder/agent evals live in `scripts/eval_prompts.py` (run manually, not in CI).
- `refresh.yml` derives the end year from the current date — don't hardcode `2026` in workflows.

## Wayback archiving

- Save Page Now allows roughly **one save per 40s per IP** sustained (use `--delay 20`); concurrency triggers instant 429s. `archive_wayback.py` is resumable (progress committed into the DB), CDX-verifies after 429s, and stops after 10 consecutive failures. Don't "speed it up" with threads.
- The weekly step is timeboxed + `continue-on-error` deliberately — it must never block the bot's data commit.

## Tests

- `tests/test_build_site.py` builds from the **real** `data/tngazette.db` (read-only) and `git log`. **Never hardcode DB totals** (12,162 etc.) — the weekly bot changes them and the Monday run executes this suite first.
- Tests must stay network-free (the site builder test passes `--no-probe`).
- `test_archive_wayback.py` uses throwaway DBs; keep network calls out of unit tests (mock `save_one` if needed).

## Legacy / traps

- `tn_gazette_archiver.py` is the v1 scraper kept for reference. Running it overwrites the v2 CSV exports — don't run it, don't wire it into CI.
- `check_*.py`, `check_site.py`, `inspect_data.py`, `download_wayback*.py` are one-off diagnostics, not pipeline steps.
- `scrape_from_india.py` / `scrape_via_ocitwo.sh` are untracked local experiments — do not commit them.
- `videos/` is a separate HyperFrames project with its own `AGENTS.md`; follow that inside it and ignore the Python conventions there.
- `v2-rewrite` is a stale, already-merged branch. `gh-pages` is generated (above). Real work targets `main`.

---

## Upstream org systems (from DigitalIndiaArchiver AGENTS.md)

# TNGazette — Agent Knowledge Base

## Project Overview

Archives Tamil Nadu Government Gazettes (both Ordinary and Extraordinary) from the [Stationery and Printing Department website](https://www.stationeryprinting.tn.gov.in/). Produces CSV/Parquet datasets, publishes an explanatory site on GitHub Pages (`docs/`), and
archives every PDF to the Internet Archive via the Wayback Machine.

## Repository Structure

```
TNGazette/
├── scrape_gazettes.py        # Lightweight scraper for Extraordinary Gazettes only
├── tn_gazette_archiver.py    # Full archiver: Ordinary + Extraordinary + Wayback archival
├── data/                     # Output CSVs
│   ├── ExtraOrdinaryGazattes*.csv
│   ├── Gazattes*.csv
│   └── GazatteIssues*.csv
├── requirements.txt
└── AGENTS.md                 # This file
```

## Website Architecture

### 2024 Website Redesign

The TN government redesigned their website around 2024. Key changes:

| Aspect | Old Site | New Site |
|--------|----------|----------|
| Extraordinary listing | `extraordinary/extraord_list{year}.php` | `extra_ordinary_lists.php?id={base64_year}` |
| Year encoding | Plain year in URL path | Base64-encoded year in `id` param |
| PDF link location | Dedicated "PDF Link" column | Link embedded in "Extraordinary Part & Section" column |
| PDF URL format | Unchanged | `extraordinary/{year}/{issue}_Ex_{part}_{section}_{year}.pdf` |

### Extraordinary Gazette Columns (new site table)

| # | Column | Notes |
|---|--------|-------|
| 0 | Issue No | Gazette issue number |
| 1 | Issue Date | DD-MM-YYYY format |
| 2 | Extraordinary Part & Section | `<a>` tag wraps this with PDF href |
| 3 | Extraordinary Type | Category description |
| 4 | Subject | Full subject text |
| 5 | Department | Issuing department |
| 6 | G.O No | Government Order reference number |

### PDF Link Extraction

In `scrape_gazettes.py`, the PDF link is extracted from `cells[2].find('a').get('href')` and normalized:
```python
if pdf_link and not pdf_link.startswith('http'):
    pdf_link = 'https://www.stationeryprinting.tn.gov.in/' + pdf_link.lstrip('/')
```

### Ordinary Gazette Pages (New Site)

| Page | URL Pattern | Columns |
|------|-------------|---------|
| Issue listing | `gazette.php?id={b64_year}` | Issue No + Date (linked to detail), Particulars |
| Issue details | `gazette_list_details.php?id={b64_issue}&date={b64_date}` | PDF link (href), Content |
| PDF URL format | `gazette/{year}/{issue}_{part}_{section}_{year}.pdf` | Backslashes in href are normalized to `/` |

### URL Deletion Check (`is_url_deleted`)

`tn_gazette_archiver.py` checks PDF availability with `is_url_deleted()`, which returns `True` when a URL returns a non-200 status (404/deleted/moved).

### Wayback Archival

`tn_gazette_archiver.py` uses `waybackpy` to:
1. Check if a URL has an existing Wayback snapshot (CDX API)
2. If not, save it (SaveAPI)
3. Append `Archived URL` and `Archived Date` columns to the DataFrame

## Docs site (GitHub Pages)

`docs/` is a dependency-free static site served by GitHub Pages (branch `main`, folder `/docs`).
Numbers come from `docs/stats.json`, regenerated by `scripts/build_site_stats.py` on every weekly
run *before* the commit step, so the published site always matches the committed data.

| Path | Role |
|------|------|
| `docs/index.html` | overview: stat band, cards, latest-weekly-issues table, DuckDB one-liner |
| `docs/data.html` | file inventory, per-column docs, live preview of latest parts, text-layer corpus |
| `docs/archives.html` | official source, the geo-fence, Wayback layer |
| `docs/about.html` | rationale, pipeline stages, known gaps |
| `docs/404.html` | Pages not-found page |
| `docs/site.js` | reads `stats.json` + CSVs from `raw.githubusercontent.com`; renders all tables |
| `docs/style.css` | single stylesheet (CSS variables, no framework) |
| `docs/.nojekyll` | serve the folder verbatim (no Jekyll processing) |

Tables fetch the datasets from `raw.githubusercontent.com/<repo>/main/data/` rather than copying
CSVs into `docs/`, so there is one source of truth. Parquet is gitignored and therefore never
linked as a download.

## Year Coverage

### scrape_gazettes.py
- Year list derives from the current year (2024 → today), so new years need no config
- Uses base64 encoding: `base64.b64encode(b'2026').decode()` → `MjAyNg==`
- Single-pass: no Wayback archival, just CSV + Parquet output
- Exits 1 if *every* year fails, so a geo-block cannot look like a green run

### scrape_ordinary.py
- Weekly ordinary issues + parts, merged into `Gazattes_{year}.csv` / `GazatteIssues_{year}.csv`
- Merge key is the normalized PDF URL; on-disk rows win, preserving Wayback columns
- `--proxy socks5h://127.0.0.1:PORT` routes through an Indian host when the runner is geo-blocked
- Shared helpers live in `tn_lib.py` (URL normalization, date splitting, column contracts)

### Parsing, merging and the data-loss rules

Gazette CSVs are awkward on purpose: `Subject` cells can exceed 128 KB (csv's
per-field default cap is 131072 bytes) and extracted text carries NUL bytes and
CR characters that make pandas/parquet writers throw. **Read every CSV through
`tn_lib.read_rows(path, columns)`** rather than `csv.reader` directly — it lifts
the field cap, strips NUL, normalises CR and drops blank rows.

Both weekly scrapers rewrite a whole year file, and the redesigned TN site only
exposes a *recent window* of issues, so a naive write silently deletes history.
Every write must go through `tn_lib.merge_by_key(existing, fresh, key)`:

- key == normalised PDF URL (ordinary: `URL`; extraordinary: `PDF Link`)
- **on-disk rows win**, so accumulated `Archived URL` / `Archived Date` / `Deleted`
  columns survive a re-scrape
- rows with an empty key are never collapsed into each other
- duplicate keys are collapsed to one row — the source lists a single PDF under
  several rows, and the dataset publishes *documents*, not listing entries

`scripts/assert_datasets.py` enforces this after the scrapes: for each family it
compares the working tree against `HEAD` and fails the build if documents (unique
PDF URLs) or rows would drop, or if the current-year file is missing/empty. It
reports both counts, because a dedupe legitimately lowers rows while documents hold.

### tn_gazette_archiver.py
- CURRENT_YEAR mode: scrapes current year (based on `datetime.today()`) — new URL pattern
- FULL mode: 2008–2026 (extended to include 2026)
- Extraordinary gazettes: migrated to new URL pattern `extra_ordinary_lists.php?id={b64}`
- Ordinary gazettes: **migrated** to new URL pattern `gazette.php?id={b64_year}`
- Wayback archival: wraps ordinary scrape in try/except so extraordinary data is still produced

## Data Output

CSVs stored in `data/` with columns:
- **ExtraOrdinaryGazattes_{year}.csv**: Issue No, Issue Date, Extraordinary Part & Section, PDF Link, Extraordinary Type, Subject, Department, G.O No
- **Gazattes_{year}.csv**: Part, Content, URL, Date, Issue, Archived URL, Archived Date, Deleted
- **GazatteIssues_{year}.csv**: Issue No, Issue No and Date, Date, URL
  (legacy `GazatteIssues.csv` uses the older Issue No and Date, Particulars, URL shape)
- `data/ExtraOrdinaryGazattes_2025.csv` is **gitignored**: at ~186 MB it exceeds
  GitHub's 100 MB per-file cap (its Subject cells run to ~440 KB, which is also why
  every reader must lift csv's field limit). The file is produced locally by the
  vantage runbook but not committed; publishing 2025 needs a size strategy
  (split-by-part files, or drop the Subject column into a separate table).

## Daily delta pipeline (2026-09-27)

Delta-only daily update: check for NEW gazettes since what the CSVs already hold — never a bulk re-scrape.

| Piece | Role |
|-------|------|
| `scripts/vantage_latest.py` | Runs on ocitwo (Indian vantage; runners are geo-blocked). Reads `state/delta-state.json` (known PDF URLs), scrapes the current-year listings (same parsers as `tn_lib.py`), diffs, downloads ONLY new PDFs (md5-named under `~/tn-latest/pdfs/`), rewrites `state/delta-state.json`, prints `SUMMARY: issues=N parts=N extra=N pdfs=N`. |
| `scripts/daily_update.sh` | Driver (run from repo root). Steps: build known-URL state → push fetcher+state to ocitwo → run delta fetch → rsync new PDFs back to `scripts/.pdf_cache/` → merge rows into year CSVs (tn_lib.merge_by_key, on-disk rows win) → distill cached PDFs to markdown (`extract_pdfs.py --only-cache`) → dataset guard + pytest → Wayback-save new links (current-year files only, `timeout 480`, non-fatal) → `build_site_stats.py` → `scripts/build_weekly.py` → commit all + push. Env: `PUSH=1` to push (default dry). `OCITWO` env overrides the ocitwo.sh path. |
| `scripts/build_weekly.py` | Regenerates `docs/weekly/` — one HTML page per ISO week of the current year from the year CSVs (ordinary grouped by Part+Issue, extraordinary with Subject/G.O), plus `weekly/index.html` (latest week + archive of past weeks). Each week page opens with a deterministic TL;DR block: one line per distinct ordinary Content category (with part counts) and one line per extraordinary notification (`Ex. no. N (date) — subject — dept — PDF`); subject text is cut at the glued-in department name the source site appends. Weeks archive naturally as the year fills in; rerun is idempotent. |

- Weekly site: `docs/weekly/index.html` (latest week) and `docs/weekly/<year>-Www.html`; nav link "Weekly" added to all root pages. Live at https://digitalindiaarchiver.github.io/TNGazette/weekly/
- Weekly gist: `scripts/generate_gist.py` asks `/zo/ask` (model `byok:f13b5a3d-aca5-43b5-a88a-31e1058bc075`, structured `lines` output) for a 3-8 line plain-English citizen-impact summary grounded in the week's EXTRACTED PDF TEXT (`data/markdown/**`, ~30k-char budget, listing-subject fallback only when text is missing) and stores it at `data/gists/<year>-Www.json` with a `grounding` stat ("N/M items from extracted PDF text") + model + timestamp. The gist doubles as a data-quality check: it flags extracted texts that don't match their titles (2026-09-28, W39: five issues had identical markdown from repair fills while the PDFs were fine - redistilled). Verify the grounding stat before trusting a gist.
- Automation: Zo daily agent 09:30 IST — runs the driver with `PUSH=1`, posts counts to Discord #ungalsoththu only when delta > 0 or on failure; silent on clean no-change days. **Superseded 2026-09-28** by the cadence scheduler below (agent id 919c5358 deactivated, not deleted).
- Scheduler: Zo user service `tngazette-scheduler` (id `svc_0uF9rAGkY_0`, process mode, `bash scripts/scheduler.sh`) — loop with cadence: hourly on weekdays (Mon–Fri) 09:00–19:59 IST, 4-hourly otherwise (weekends + nights). Each due tick runs `daily_update.sh PUSH=1`; first tick on service start is always due. Watermark `scripts/.last_check` (epoch, gitignored) prevents catch-up bursts after downtime — one run per due tick, never a backlog sweep. TZ is computed explicitly (`TZ=Asia/Calcutta` per date call), so service env doesn't matter. Single-instance guard: each driver run holds `flock` on `scripts/.driver.lock` (gitignored); a restart while a run is in flight skips that tick instead of double-running. Bot tokens (`TELEGRAM_BOT_TOKEN`, `DISCORD_BOT_TOKEN`) are sourced at startup from root-only `/etc/zo/tngazette.env` (0600; service env does not inherit Zo session secrets).
- Alerting (scheduler): on delta > 0 posts one line to Discord #ungalsoththu (`1551896270862417920`) with the run's counts and the weekly page URL; on driver failure posts `[TNGazette] daily update FAILED (rc=N)` with the driver's last lines. Clean no-change runs are silent (one result line in the service log `/dev/shm/tngazette-scheduler.log`; per-run driver output is a transient /tmp file). Telegram channel alerts continue to fire inside the driver (step 10.5).
- Full cadence history: before 2026-09-27 the pipeline was weekly; 2026-09-27 → daily agent 09:30 IST; 2026-09-28 → cadence scheduler (hourly weekday daytime, 4-hourly nights/weekends).
- `extract_utils.fetch_pdf` caches by md5(url) under `scripts/.pdf_cache/` (gitignored), so distill never re-downloads.
- Ordinary distill prefers `Gazattes_{year}.csv` over legacy `Gazattes.csv`; gitignore covers `scripts/.pdf_cache/` and `tngazette/` (unrelated Zo Site scaffold).

## Telegram channel alerts (2026-09-28)

New gazettes are announced on a public Telegram channel via the Bot API.

| Piece | Role |
|-------|------|
| `scripts/telegram_alert.py` | Self-healing alert: posts every row in the canonical CSVs that is not yet in `data/.telegram_sent.json` (NOT the run's delta — a failed/skipped post retries next run automatically). Items older than `--max-age-days` (default 10) are marked sent silently; first run with no state file only initializes (never backfill-spams years of history). One digest message per run (splits at 3800 chars): extraordinary items with issue/dept/G.O + subject line, ordinary parts grouped by issue/date. Links the current weekly page. Exit 0 ok · 3 not configured · 4 Telegram API error (non-fatal to the pipeline). |
| `data/telegram_channel.txt` | Channel handle (`@tngazette_alerts`, https://t.me/tngazette_alerts). Override per-run with `--channel` or `$TG_CHANNEL`. |
| `data/.telegram_sent.json` | Sent-state (URL → date), committed for auditability; URL keys mean deletions/re-adds never double-post. |
| Bot | `@CashlessConsumerClawBot` (`TELEGRAM_BOT_TOKEN` env) — channel admin with post rights (verified 2026-09-28). Tokens reach the scheduler via root-only `/etc/zo/tngazette.env`, sourced at startup. |

Channel photo: `assets/telegram-channel-photo.png` (1024px source) + `-512.jpg` (upload size) — set via Bot API `setChatPhoto` (needs the bot's `can_change_info` admin right); re-upload the 512 jpg to swap.

## Daily TN — underreported document feeds (2026-09-28)

Separate desk inside the same repo/pipeline: documents the TN government publishes OUTSIDE the gazette, that media rarely carry. No press releases (by design — media carry those).

| Source | What | Where |
|--------|------|-------|
| `go` | Dept-wise Government Orders (38 depts; `go.php?dep_id={b64}`) | tn.gov.in (PHP + JS-shell; needs PHPSESSID cookie jar) |
| `whatsnew` | What's New firehose via `test-paginate.php?year={b64}` — LFA audit reports, IAS circulars, policy notes | tn.gov.in |
| `tnpcb_ph` | TNPCB public-hearing notices (EIA + Tamil/English exec summaries) | tnpcb.gov.in/projectstatic/PublicHearing.aspx |
| `seco` | CEO Tamil Nadu notification PDFs | elections.tn.gov.in/Notifications.aspx |
| `circulars` | Secretariat circulars & notifications (sparse archive, ~6 docs; A-Z ajax `alphabet_wise_search.php?page={b64(pageName)}&q={b64(str(code))}` — the JS sends the ASCII *code as a string*, so `q` is b64 of "65".."90", not letters; pageName token read from the seed page) | tn.gov.in |
| `gcc_cr` | Chennai Corporation council resolutions (date-titled PDFs, ~250) | chennaicorporation.gov.in/gcc/council/council-resolution/ |

Pieces:
- `scripts/dailytn_fetch.py` — two stages: `--stage ocitwo` (runs on ocitwo, Indian vantage; prints `SOURCES_JSON_BEGIN/END` JSON) and `--stage merge` (local: dedupes, emits full JSON). Press-release/category rows filtered (tn.gov.in `press_release.php`, `/pressrelease/` paths, GCC-TN). JS-shell pages resolved by probing `.load(` endpoints and `event-container` blocks (the go rows live in `event-table` markup, not tables).
- `scripts/build_daily.py` — merges rows into `data/dailytn/<source>.csv` (URL-keyed, `tn_lib.merge_by_key`), diffs against `state/dailytn-state.json` (URL → first_seen), writes `data/dailytn/digest-latest.json` + `docs/daily/<date>.html` + `docs/daily/index.html`. `--init` seeds state/sent baseline with NO digest (no backfill spam). Sent-marking: `data/dailytn/.sent.json` — items older than 10 days are marked sent silently (aging), matching telegram_alert.py's policy. State advance and digest emit are decoupled from the Telegram send: the alert advances `.digest_sent.json` only after a successful post, so failed sends retry at the next slot with the same items.
- `scripts/dailytn_alert.py` — posts the digest to `@tngazette_alerts` (grouped by source, max 6 lines/source, 3800-char split). Silent when digest is empty or `.digest_sent.json` matches the digest's `generated` stamp.
- `scripts/dailytn_update.sh` — per-tick driver: ocitwo fetch → merge/pages → commit+push when data changed (PUSH=1; digest-latest.json is gitignored — it regenerates hourly and must not cause commit spam) → Telegram send only in digest slots (11:00/17:00 IST; `--digest-now` or `DTN_FORCE_DIGEST=1` to force). Single-instance `flock scripts/.dtn.lock`.
- Scheduler wiring: `scheduler.sh` runs `dailytn_update.sh` after every successful gazette tick (same loop, own lock, non-fatal).
- Adding a new source (2026-09-28 policy): run `python3 scripts/build_daily.py --seed-source <name>` after the first fetch merge so its historical rows enter `.sent.json` WITHOUT a digest/backfill post; only documents that appear after the seed will alert. New-source day pages still list the full inventory.
- Phase 2 self-test (2026-09-28): fake GCC council-resolution row flowed CSV → digest → real Telegram post to @tngazette_alerts, then purged (CSV row + `.sent.json` entry) with a clean tree.

Self-test (2026-09-28): crafted 1-item digest sent end-to-end to the channel via the real alert path ("Daily TN pipeline self-test" line).

Wired into `daily_update.sh` as step 10.5 (before commit, so the sent-state rides the daily commit; posting failure is non-fatal). `--dry-run` / `--sample` preview messages without sending or writing state. 2026-09-28: channel created as `@tngazette_alerts`; one-time catch-up digest (10 recent items) posted through the real alert path to validate it end-to-end; backfill of older history suppressed by design.

## 2026-10-07 incident: 9 silent days (no alerts)

Three stacked failures; all diagnosed and fixed:
1. **Scheduler regression (Sep 28 wiring edit):** the fd-9 redirect AND the
   `/etc/zo/tngazette.env` sourcing were clobbered when the Daily TN block was
   added — every tick failed `flock -n 9` (EBADF → "lock held") and Discord
   notify lost its token, so no scheduler-driven runs Sep 28 → Oct 7. Fixed:
   `) 9>"$LOCK"` restored + `set -a; . /etc/zo/tngazette.env; set +a` (now also
   carries GH_TOKEN for pushes).
2. **Duplicate automation:** the old daily agent `919c5358` (deactivated Sep 28)
   was found ACTIVE again and ran daily_update at 09:31 IST — its commits
   (Oct 4-6) masked the dead scheduler. Deactivated again (2026-10-07).
3. **Telegram bot removed from channel:** `sendMessage` → `chat not found`
   since ~Sep 30 (bot was admin and posting fine Sep 28-29). ALL channel alerts
   (gazette + Daily TN) dead until the bot is re-added as admin. Pending items
   self-heal: gazette unsent items retry on next delta; Daily TN digest retries
   each 11:00/17:00 IST slot.

Side bugs fixed same day: `build_daily.py` seed refactor reset `counts`/
`new_by_source` unconditionally (normal runs printed new=0 and emitted EMPTY
day pages) — zeroing now only inside the seed path; day pages fall back to
pending items. `daily_update.sh` step 10.5 pipe no longer swallows alert
failures (`TG_RC` reported). Lesson: verify automation deactivations and
re-read scripts after sed surgery on wiring blocks.

## 2026-11-30 incident: %PDF in URL column, cascade in the data, dead scheduler

An OS upgrade on this box earlier in the month moved the login-shell `python3`
from 3.12 (which holds the pipeline's apps) to a Linuxbrew 3.14 with none of
them. The scheduler kept ticking, every driver run died at step 1, and the
data froze at 2026-11-20 while the service log showed only pytest failures.

1. **%PDF in the `URL` column.** Twelve hex9path rows got a raw PDF written
   into `URL` (`Part` or `Content` = `%PDF-1.4`). Same cause class as
   2026-11-23: a check that reads the CSV positionally broke, a browser
   dump was saved by swapping into the canonical file instead of refusing.
   Working tree repaired (the 12 rows live at HEAD and were changed only by
   local work, so no provenance is lost); the source stays open in Narasimha
   as a child case of the stationeryprinting authorization review.
2. **bs4 cascade never reached the data.** The 2026-11-23 raw-markup
   parser fixed the *parser*, but the data kept the bs4 reading (2026-11-19,
   commit `088dafeb` exonerated on inspection: its tree was clean for all of
   2026 rows — `git show HEAD:` is the check for provenance, not the local
   file). `Subject` cells were up to 247 KB and swallowed every later row;
   279/393 ordinary `Content` cells carried the next part; 2024/2025
   extraordinary years had the same cascade (362 and 876 rows).
3. **Legacy pandas round-trip corruption.** `ExtraOrdinaryGazattes_2024.csv`
   was, at HEAD, a *single quoted CSV field* (pandas round-trip artefact),
   and `ExtraOrdinaryGazattes_2025.csv` was a BOM-prefixed pandas dump with
   no Wayback columns. Both rebuilt from the live 2024/2025 pages (439/877
   rows) and re-checked.

Fixes (all in this tree):

- `tn_lib.py`: raw-markup repair of unclosed-cell cascades
  (`canonical_extraordinary`, `canonical_ordinary_parts`, `repairable`,
  `repair_row_spill`, `split_cell_blocks`), `parse_*_page` returning what the
  page shows (distinct PDFs) for the completeness check, `today_ist`, and
  `read_rows` now only strips NUL/CR (whitespace-preserving read; header
  comparison is the only stripped compare). `parse_table_rows` cells carry
  `html` for the repair.
- Both scrapers and `scripts/vantage_latest.py` parse via the repaired
  functions and refuse to write a page they cannot fully parse. The vantage
  fetcher got the same treatment: a fetch failure is exit 2, a parse
  shortfall exit 3. `vantage_latest.py --selftest` now also covers the spill
  case.
- `scripts/assert_datasets.py` fails on cascade damage (ordinary: a `Part …`
  label after other text; extraordinary: any label in `Subject`), including
  legacy years. Tests: `test_parsers.py` pins the repair and the no-bleed
  dataset contract, plus a "published documents are real PDFs" guard.
- Interpreter pinning: `daily_update.sh`, `dailytn_update.sh`,
  `scheduler.sh` use `PYTHON` (default `/usr/local/bin/python3.12`), and the
  GH Actions workflow uses `python3`.
- IST everywhere the calendar matters (`today_ist`): year files, listing
  year, weekly page, gist, alerts, stats. The host clock is UTC.
- `archive_new_links.py` reads/writes through `tn_lib` (no pandas dtype
  guessing, no lossy rewrite).

Re-run/repair tooling: `scripts/repair_2026.py --work <delta dir> [--write]`
re-derives 2026 rows from the live pages from raw markup, carries Wayback
columns, and is resumable. Data state after the repair: ordinary 2026 = 386
documents (was 325 — 61 documents the cascade/bs4 reread had lost), 58
issues; extraordinary 2026 = 502 (incl. 7 new since 20 Nov), 2024 = 439,
2025 = 877.

Still open:
- `ExtraOrdinaryGazattes_2025.csv` is ~186 MB locally (max Subject 992
  chars now, so it can be recomputed smaller) but still gitignored by size;
  splitting it is a publishing decision, not a parser one.
- Ordinary 2024/2025 remain unavailable (site window; Wayback archaeology is
  issue #16).

Checked 2026-12-23: the weekly heading change was intentional, not a side
effect. `scripts/build_weekly.py` uses "This week in the Gazette" only for the
current week and "Gazette updates" for every archived week page.

## 2026-11-30 (later): 2024 extraordinary re-graded, interpreter repair

The 2024 extraordinary file committed at HEAD was a top-graded crawl: each
cell held its own text, then every later row in full (Issue No 429 first,
`Subject` cells up to 215 KB). A repair (`tn_lib.unspill_extraordinary`,
plus `cascade_problems` as its guard) walks the file from the last row, so
resolves one row at a time. The live file was rebuilt from the graded text:
439 rows, max Subject 1,945 chars, Department present in every row it had,
every recovered Subject is verbatim inside its graded cell (a partition,
not an invention), parquet regenerated. The graded original is kept at
`/home/.z/workspaces/con_25HJM0L68ARZX2HG/backup/`.

One row (issue 63, 31 KB) stays graded on purpose: its own text carries a
date that looks like a grading prefix ("...dated 22-02-2024."), so no cut
can be proven. `scripts/assert_datasets.py` allows exactly that one row
(`KNOWN_RESIDUE`) and fails on any new residue.

Interpreter: this host's system Pythons can answer module-level
`re.search(r'(20[0-9])', '20x')` with a match (a digit class read as any
string of that length), and `datetime.datetime.strptime` can be missing;
both differ between processes, with stock files (hashes match the
release). `re_guard.py` probes this at import of `tn_lib` and routes
`re.Pattern.search/match/fullmatch` through a start-anchored matcher when
it is wrong; it is a no-op on healthy machines. All scripts now use the
project venv (`.venv`, requirements.txt, Python 3.10.16), pinned in
`daily_update.sh`, `dailytn_update.sh`, `scheduler.sh`,
`weekly_from_vantage.sh`; override with `PYTHON=`.

Known remainder (not blocking): `unspill_extraordinary` still cuts a
handful of clean G.O. cells in 2025/2026 (issue 249/191/115/10 in 2026,
651/645/402/208/116/20 in 2025, 8 in 2024) on a dry re-run; the guard
passes, but treat the full-file re-run as not yet safe before writing.
