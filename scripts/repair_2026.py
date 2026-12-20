#!/usr/bin/env python3
"""Repair the 2026 datasets after the 2026-11-23 cascade incident.

1. Cascade: the bs4 scrape nested each later row into the previous row's
   Subject / Content cell. The site's year pages are read again from the raw
   markup (tn_lib repair); a row whose link now carries a whole Subject /
   Content replaces the damaged row only when the link matches. Wayback
   columns are carried over; nothing else is edited.
2. Probe rows the site never listed are matched by exact URL, saved to the
   quarantine file, and removed.

Reads the listing pages through this box (reachable from here); PDFs are
distilled afterwards from the local cache. Resumable via a state file.
"""
import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tn_lib import (EXTRAORDINARY_COLUMNS, GAZATTES_COLUMNS, ISSUES_COLUMNS,
                    http_get, merge_by_key, parse_extraordinary_page,
                    parse_issue_listing, parse_ordinary_page, read_rows,
                    write_rows)

YEAR = 2026
STATE = ROOT / "scripts" / ".repair2026-state.json"
PART_LABEL = re.compile(r"\d+-Part [IVX]+ - Section \d+")
SPARSE = {
    "https://www.stationeryprinting.tn.gov.in/gazette/2026/",
    "https://www.stationeryprinting.tn.gov.in/gazette/2026/pwn.php.pdf",
    "https://www.stationeryprinting.tn.gov.in/gazette/2026/pwn.pdf",
    "https://www.stationeryprinting.tn.gov.in/gazette/2026/pentest.pdf",
    "https://www.stationeryprinting.tn.gov.in/gazette/2026/unauth1795635792.pdf",
    "https://www.stationeryprinting.tn.gov.in/gazette/2026/notpdf.pdf",
    "https://www.stationeryprinting.tn.gov.in/gazette/2026/ivprobe21795635731.pdf",
    "https://www.stationeryprinting.tn.gov.in/extraordinary/2026/t.pdf",
}


def page(url):
    return http_get(url, timeout=90).decode("utf-8", errors="replace")


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--work", required=True, help="dir carrying the ocitwo delta")
    ap.add_argument("--write", action="store_true", help="apply to data/ (else dry run)")
    args = ap.parse_args()
    work = Path(args.work)
    # Only a writer's skip list; a dry run must never mark issues as done.
    state = json.loads(STATE.read_text()) if (args.write and STATE.exists()) else {}
    delta = json.loads((work / "delta.json").read_text())

    cache = ROOT / "scripts" / ".pdf_cache"
    cache.mkdir(parents=True, exist_ok=True)
    cached = 0
    for item in delta.get("downloads", []):
        src = work / "pdfs" / item["file"]
        if src.exists():
            (cache / item["file"]).write_bytes(src.read_bytes())
            cached += 1
    print(f"cached {cached} PDFs from the ocitwo run")

    extra_path = ROOT / f"data/ExtraOrdinaryGazattes_{YEAR}.csv"
    extra = read_rows(extra_path, EXTRAORDINARY_COLUMNS)
    by_link = {r["PDF Link"]: r for r in extra}
    fresh, shown = parse_extraordinary_page(
        page("https://www.stationeryprinting.tn.gov.in/extra_ordinary_lists.php?id=MjAyNg=="))
    if len(fresh) < shown:
        sys.exit(f"extraordinary: parsed {len(fresh)} of {shown} PDFs")
    repaired = absent = 0
    for link, row in fresh.items():
        if link not in by_link:
            absent += 1
            continue
        for col in ("Issue No", "Issue Date", "Extraordinary Part & Section",
                    "Extraordinary Type", "Subject", "Department", "G.O No"):
            if by_link[link].get(col) != row[col]:
                by_link[link][col] = row[col]
                if col in ("Subject", "Department"):
                    repaired += 1
    print(f"extraordinary: {len(fresh)} PDFs on page, {absent} not on disk, "
          f"{repaired} Subject/Department cells repaired")

    issues = [i for i in parse_issue_listing(
        page("https://www.stationeryprinting.tn.gov.in/gazette.php?id=MjAyNg=="))
        if i["Date"].year == YEAR]
    gaz_path = ROOT / f"data/Gazattes_{YEAR}.csv"
    issues_path = ROOT / f"data/GazatteIssues_{YEAR}.csv"
    gaz = read_rows(gaz_path, GAZATTES_COLUMNS)
    by_url = {r["URL"]: r for r in gaz}
    done = state.setdefault("ordinary_issues", []) if args.write else []
    new_parts, content_fixed = 0, 0
    for n, issue in enumerate(issues, 1):
        if issue["URL"] in done:
            continue
        details, shown = parse_ordinary_page(page(issue["URL"]))
        if shown and len(details) < shown:
            sys.exit(f"issue {issue['Issue No']}: parsed {len(details)} of {shown} parts")
        added = 0
        for part, content, pdf in details:
            if not pdf:
                continue
            row = by_url.get(pdf)
            if row is None:
                by_url[pdf] = {"Part": part, "Content": content, "URL": pdf,
                               "Date": issue["Date"].strftime("%Y-%m-%d"),
                               "Issue": issue["Issue No"], "Deleted": "False",
                               "Archived URL": "", "Archived Date": ""}
                gaz.append(by_url[pdf])
                added += 1
            elif row.get("Content") != content and PART_LABEL.search(row.get("Content", "")):
                row["Content"] = content
                content_fixed += 1
        new_parts += added
        if args.write:
            done.append(issue["URL"])
            STATE.write_text(json.dumps(state))
        print(f"  [{n}/{len(issues)}] issue {issue['Issue No']}: {len(details)} parts, {added} new")
    print(f"ordinary: {len(issues)} issues, {new_parts} new parts, {content_fixed} contents repaired")

    if not args.write:
        print("dry run: nothing written (pass --write)")
        return
    quarantine = [r for r in gaz if r.get("URL") in SPARSE] + \
                 [r for r in extra if r.get("PDF Link") in SPARSE]
    (work / "quarantine-probe-rows.json").write_text(json.dumps(quarantine, indent=1))
    print(f"quarantined {len(quarantine)} probe rows")
    ext_rows = [r for r in extra if r["PDF Link"] not in SPARSE]
    gaz_rows = [r for r in gaz if r["URL"] not in SPARSE]
    write_rows(extra_path, EXTRAORDINARY_COLUMNS, ext_rows)
    write_rows(gaz_path, GAZATTES_COLUMNS, gaz_rows)
    fresh_issues = [{"Issue No": i["Issue No"], "Issue No and Date": i["Issue No and Date"],
                     "Date": i["Date"].strftime("%Y-%m-%d"), "URL": i["URL"]} for i in issues]
    write_rows(issues_path, ISSUES_COLUMNS,
               merge_by_key(read_rows(issues_path, ISSUES_COLUMNS), fresh_issues, "URL"))
    print(f"written: extraordinary {len(ext_rows)}, ordinary {len(gaz_rows)}")


if __name__ == "__main__":
    main()
