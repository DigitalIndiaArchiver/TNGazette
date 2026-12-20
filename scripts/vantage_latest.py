#!/usr/bin/env python3
"""Fetch only NEW TN Gazette rows since a known-URL state (runs on Indian vantage).

Standard library ONLY - no requests, no bs4, no pandas. This file is pushed to
ocitwo and run with whatever bare python3 the VM has; on 2026-11-23 an OS
upgrade there moved Python 3.12 -> 3.14 and took every pip package with it,
which stalled the pipeline for a week (see AGENTS.md). Never add a third-party
import here or in tn_lib.py.

Mirrors scrape_ordinary.py / scrape_gazettes.py parsing but emits a delta:
  - ordinary: listing issues whose detail URL is unknown -> fetch their detail
    pages, keep part rows whose PDF URL is unknown. Issues already in the
    state are re-checked on a rotating window, because the site adds parts to
    an issue for a few days after its first appearance.
  - extraordinary: current-year listing rows whose PDF Link is unknown
Downloads only the new PDFs. Writes delta.json + pdfs/<md5>.pdf into --out.

Exit codes: 0 ok (delta may be empty) | 2 site unreachable | 3 nothing parsed
            | 4 self-test failed.

Usage:
  python3 vantage_latest.py --state state.json --out ./out --year 2026 [--delay 0.7]
  python3 vantage_latest.py --selftest          # no network; run before trusting the VM
"""
import argparse
import base64
import hashlib
import json
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from tn_lib import (BASE_URL, http_get, listing_url, parse_extraordinary_page,
                    parse_issue_listing, parse_ordinary_page, split_cell_blocks,
                    USER_AGENT)

RECHECK_PER_RUN = 6   # already-known issues whose detail page is re-read each run
IST = timezone(timedelta(hours=5, minutes=30))


def current_year_and_hour():
    """(year, hour) in IST: the pipeline's schedule and the gazette year are IST,
    and 00:00-05:29 UTC is already a new calendar year in Chennai."""
    now = datetime.now(IST)
    return now.year, now.hour


def fetch(url, timeout=30):
    """GET with the shared stdlib helper.

    A timeout/connection failure means the site is unreachable (exit 2), not
    that the page is empty: a 90 s socket timeout must never look like a
    parse failure or a quiet day. A plain HTTP error returns b"" and the
    caller's parse check reports it.
    """
    try:
        return http_get(url, timeout=timeout, headers={"User-Agent": USER_AGENT})
    except ValueError as exc:
        print("  HTTP_FAIL %s: %s" % (url[:90], exc))
        return b""
    except ConnectionError as exc:
        print("  UNREACHABLE %s: %s" % (url[:90], exc))
        sys.exit(2)


def pdf_name(url):
    return hashlib.md5(url.encode("utf-8")).hexdigest() + ".pdf"


def rotate(items, window, seed):
    """A deterministic slice of ``items`` that moves on every run (seed = hour)."""
    if not items or window <= 0:
        return []
    start = (seed * window) % len(items)
    picked = []
    for k in range(min(window, len(items))):
        picked.append(items[(start + k) % len(items)])
    return picked


def new_part_row(part, content, pdf_url, issue):
    return {"Part": part, "Content": content, "URL": pdf_url,
            "Date": issue["Date"].strftime("%Y-%m-%d"), "Issue": issue["Issue No"],
            "Deleted": "False", "Archived URL": "", "Archived Date": ""}


def build_delta(fetcher, state, year, delay=0.7, timeout=30, seed=None):
    """Core logic, separated from I/O so tests can drive it with a fake fetcher.

    ``fetcher(url, timeout) -> bytes``. Returns the delta dict (without
    ``downloads``, which main() fills in). Exits 3 when a page parses to
    nothing, so a layout change never looks like a quiet day.
    """
    known_parts = set(state.get("ordinary_parts", []))
    known_issues = set(state.get("ordinary_issues", []))
    known_extra = set(state.get("extraordinary", []))

    # ordinary ----------------------------------------------------------------
    issues = parse_issue_listing(fetcher(listing_url(year), timeout))
    if not issues:
        print("PARSE_FAIL: ordinary listing empty")
        sys.exit(3)
    # Year files are IST-annual; an issue dated 1 Jan IST is NEXT year's file.
    year_now, hour_now = current_year_and_hour()
    issues = [i for i in issues if i["Date"].year == year_now] or issues
    new_issues = [i for i in issues if i["URL"] not in known_issues]
    recheck = rotate([i for i in issues if i["URL"] in known_issues],
                     RECHECK_PER_RUN, hour_now if seed is None else seed)

    new_parts = []
    for n, issue in enumerate(new_issues + recheck, 1):
        details, shown = parse_ordinary_page(fetcher(issue["URL"], timeout))
        if shown and len(details) < shown:
            print("PARSE_FAIL: issue %s parsed %d of %d parts the page shows"
                  % (issue["Issue No"], len(details), shown))
            sys.exit(3)
        added = 0
        for part, content, pdf_url in details:
            if not pdf_url or pdf_url in known_parts:
                continue
            known_parts.add(pdf_url)
            new_parts.append(new_part_row(part, content, pdf_url, issue))
            added += 1
        print("  [ordinary %d/%d] issue %s (%s): %d parts, %d new"
              % (n, len(new_issues) + len(recheck), issue["Issue No"], issue["Date"].date(),
                 len(details), added))
        time.sleep(delay)

    # extraordinary -----------------------------------------------------------
    extra_url = BASE_URL + "extra_ordinary_lists.php?id=" + base64.b64encode(
        str(year).encode()).decode()
    extra_by_link, shown = parse_extraordinary_page(fetcher(extra_url, timeout))
    if not extra_by_link:
        print("PARSE_FAIL: extraordinary listing empty")
        sys.exit(3)
    if shown and len(extra_by_link) < shown:
        print("PARSE_FAIL: extraordinary listing parsed %d of %d rows the page shows"
              % (len(extra_by_link), shown))
        sys.exit(3)
    new_extra = []
    for row in extra_by_link.values():
        link = (row.get("PDF Link") or "").strip()
        if not link or link in known_extra:
            continue
        known_extra.add(link)
        new_extra.append(row)

    return {
        "fetched_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "year": year,
        "rechecked_issues": [i["Issue No"] for i in recheck],
        "new_issues": [{"Issue No": i["Issue No"], "Issue No and Date": i["Issue No and Date"],
                        "Date": i["Date"].strftime("%Y-%m-%d"), "URL": i["URL"]} for i in new_issues],
        "new_parts": new_parts,
        "new_extraordinary": new_extra,
    }


def download(fetcher, rows, out, delay, timeout):
    """Fetch the PDFs for ``rows`` (dict with URL or PDF Link); returns download list."""
    downloads = []
    for row in rows:
        url = row.get("URL") or row.get("PDF Link")
        dest = out / "pdfs" / pdf_name(url)
        if dest.exists() and dest.stat().st_size > 0:
            downloads.append({"url": url, "file": dest.name, "bytes": dest.stat().st_size})
            continue
        blob = fetcher(url, timeout)
        # HTML is the site's error page; anything else (PDF, or a PDF served
        # as an octet stream, as TN's classifier pages are on some vantages)
        # is a document the distiller can handle or skip on its own.
        if not blob or b"<html" in blob[:500].lower() or blob[:5] == b"<?xml":
            print("  SKIP non-pdf: %s" % url[:80])
            continue
        dest.write_bytes(blob)
        downloads.append({"url": url, "file": dest.name, "bytes": len(blob)})
        print("  downloaded %s (%d KB)" % (dest.name, len(blob) // 1024))
        time.sleep(delay)
    return downloads


LISTING_FIXTURE = """
<table><tr><th>Issue No</th><th>Particulars</th></tr>
<tr><td><a href="gazette_list_details.php?id=NDY=&date=MTgtMTEtMjAyNg==">46<br> dated:18-11-2026</a></td>
<td><ul><li>Part VI - Section 1</li> <li>Part VI - Section 2</li>
<tr><td><a href="gazette_list_details.php?id=NDU=&date=MTAtMTEtMjAyNg==">45<br> dated:11-11-2026</a></td>
<td><ul><li>Part VI - Section 1</li> <li>Part VI - Section 4</li> </ul></td></tr></table>
"""
DETAIL_FIXTURE = """
<table><tr><th>Part & Section</th><th>Content</th></tr>
<tr><td><a href="gazette\\2026\\46_VI_1_2026.pdf" target="_blank">6-Part VI - Section 1</a></td>
<td>Change of name, etc.</td></tr>
<tr><td><a href="gazette\\2026\\46_VI_4_2026.pdf" target="_blank">13-Part VI - Section 4</a></td>
<td>Public notices, etc.</td></tr></table>
"""
EXTRA_FIXTURE = """
<table><tr><th>Issue No</th><th>Issue Date</th><th>Part</th><th>Type</th><th>Subject</th><th>Dept</th><th>G.O</th></tr>
<tr><td>445</td><td>17-11-2026</td><td><a href="extraordinary/2026/445_Ex_II_2_2026.pdf">II-2</a></td>
<td>Part II</td><td>Some subject</td><td>Municipal Administration</td><td>123</td></tr></table>
"""
# A part row that left its link and first <td> open: the next part's row
# nests inside that cell and lands after this part's Content.
SPILL_FIXTURE_CELL = """<a href="gazette\\2026\\46_VI_1_2026.pdf">6-Part VI - Section 1</a>
<td>Change of name, etc.
<tr><td><a href="gazette\\2026\\46_VI_4_2026.pdf">13-Part VI - Section 4</a></td>
<td>Public notices, etc.</td></tr>"""


def selftest():
    """Parse embedded copies of the site's markup quirks with this interpreter."""
    issues = parse_issue_listing(LISTING_FIXTURE)
    details, shown = parse_ordinary_page(DETAIL_FIXTURE)
    extra, _ = parse_extraordinary_page(EXTRA_FIXTURE)
    checks = [
        (len(issues) == 2 and issues[0]["Issue No"] == "46"
         and issues[0]["Date"].strftime("%Y-%m-%d") == "2026-11-18"
         and issues[0]["URL"].endswith("date=MTgtMTEtMjAyNg=="), "listing"),
        (len(details) == shown == 2 and details[0][0] == "6-Part VI - Section 1"
         and details[0][1] == "Change of name, etc."
         and details[0][2] == BASE_URL + "gazette/2026/46_VI_1_2026.pdf", "detail"),
        (len(extra) == 1 and any(r["PDF Link"].endswith("/extraordinary/2026/445_Ex_II_2_2026.pdf")
                                 and r["Department"] == "Municipal Administration"
                                 for r in extra.values()), "extraordinary"),
        (split_cell_blocks(SPILL_FIXTURE_CELL)[:2] == ["Change of name, etc.",
                                                       "13-Part VI - Section 4"], "spill-repair"),
        (sys.version_info >= (3, 8), "python>=3.8"),
    ]
    failed = [name for ok, name in checks if not ok]
    if failed:
        print("SELFTEST_FAIL %s on python %s" % (", ".join(failed), sys.version.split()[0]))
        sys.exit(4)
    print("SELFTEST_OK python=%s" % sys.version.split()[0])


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--state", help="state.json with known URLs")
    ap.add_argument("--out", help="output dir for delta.json + pdfs/")
    ap.add_argument("--year", type=int, default=current_year_and_hour()[0])
    ap.add_argument("--delay", type=float, default=0.7)
    ap.add_argument("--timeout", type=int, default=30)
    ap.add_argument("--selftest", action="store_true", help="parse built-in fixtures and exit")
    args = ap.parse_args()
    if args.selftest:
        selftest()
        return
    if not args.state or not args.out:
        ap.error("--state and --out are required (or use --selftest)")

    out = Path(args.out)
    (out / "pdfs").mkdir(parents=True, exist_ok=True)
    state = json.loads(Path(args.state).read_text())

    delta = build_delta(fetch, state, args.year, delay=args.delay, timeout=args.timeout)
    delta["downloads"] = download(fetch, delta["new_parts"] + delta["new_extraordinary"],
                                  out, args.delay, timeout=45)
    (out / "delta.json").write_text(json.dumps(delta, ensure_ascii=False, indent=1))
    print("SUMMARY: issues=%d parts=%d extra=%d pdfs=%d rechecked=%d"
          % (len(delta["new_issues"]), len(delta["new_parts"]),
             len(delta["new_extraordinary"]), len(delta["downloads"]),
             len(delta["rechecked_issues"])))


if __name__ == "__main__":
    main()
