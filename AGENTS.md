# TN Gazette Archiver — agent notes

Hard-won facts only. README.md describes the product; this file is about not breaking things.

## Source of truth

- `data/tngazette.db` (SQLite, committed to git, ~21 MB) is the source of truth. The CSVs in `data/` are **exports** — never hand-edit them; regenerate with `python scraper.py export-csv` (all three tables).
- The weekly bot commits DB+CSV changes to `main` ("Auto-refresh: …"). Expect `main` to move without you; rebase before pushing.
- One PDF often contains **many** extraordinary notifications. Identity is `extraordinary.uid` (SHA-1 of issue/date/part/subject/notification), never the URL. "Entries" (DB rows) ≠ "distinct PDFs" (unique URLs) — don't conflate the counts.

## Commands

```bash
venv/bin/python -m unittest discover -s tests          # all tests (stdlib unittest, no pytest)
venv/bin/python -m unittest tests.test_archive_wayback.TestSelectPending.test_parse_years  # single test
venv/bin/python -m py_compile *.py scripts/build_site.py
python scraper.py init|stats|report|export-csv|import-csv
python scraper.py scrape  --years 2023-2026 --mode live --type extraordinary
python scraper.py check   --table extraordinary --concurrency 25 --no-wayback
python scripts/build_site.py --out _site --no-probe     # local Pages build; --no-probe skips live-site HEAD
python archive_wayback.py --years 2023-2026 --limit 100 --delay 20
```

- No lint/typecheck/formatter is configured. Don't invent gates; `py_compile` + unittests are the verification bar.
- CI is Python 3.12; local `venv/` is 3.14 and works. Timestamps: use `gazette_db.now_iso()` (`datetime.utcnow()` is deprecated).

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
