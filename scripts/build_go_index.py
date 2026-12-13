#!/usr/bin/env python3
"""Build an index of Tamil Nadu Government Orders found in the archive.

Most Secretariat-department G.O.s are published in the gazette
(Part II–Section 2 extraordinary notifications) with the G.O. number embedded
in ``notification_no``/``subject`` (e.g. ``G.O. Ms. No. 116, Public (Law and
Order-A), 14th February 2023``). This script parses those references out of
the DB — no new scraping — and groups them into one entry per
(type, number, department, year), each citing every gazette notification
that carries it.

Scope limit (stated on the page): this indexes G.O.s *published in the
gazette*. G.O.s that exist only on tn.gov.in are not included yet.

Outputs (into ``--out``, default ``_site``):
  * ``go/manifest.json``  counts, parse rate, checksums
  * ``go/index.json``     grouped entries, newest first
"""

import argparse
import hashlib
import json
import re
import sqlite3
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

SCHEMA_VERSION = 1
GO_TYPES = {"Ms", "MS", "D", "Rt", "P", "Per", "2D", "4D", "Dft", "DP", "ID"}
MONTHS = {m: i + 1 for i, m in enumerate(
    ["January", "February", "March", "April", "May", "June", "July",
     "August", "September", "October", "November", "December"])}

# One permissive pass tolerant of the site's spacing/punctuation variants:
#   G.O. Ms. No. 116 | G.O.Ms.No. 370 | G.O. (Ms.) No. 346 | G.O. (D.) No. 360
#   G.O. Ms .No. 68  | G.O. (4D). No. 29 | G.O.Ms. No.455
GO_RE = re.compile(
    r"G\.O\.?\s*"
    r"(?:\(\s*([A-Za-z0-9]{1,4})\.?\s*\)\.?|(Ms|MS|D|Rt|P|Per|2D|4D|Dft)\b\.?)?"
    r"\s*\.?\s*No\.?\s*(\d{1,4})\b",
    re.I)
DATE_RE = re.compile(
    r"(\d{1,2})(?:st|nd|rd|th)?\s+(" + "|".join(MONTHS) + r")\s+(\d{4})", re.I)
def _norm_type(raw):
    if not raw:
        return "Ms"
    t = raw.strip()
    return {"MS": "Ms", "MS.": "Ms"}.get(t, t if t in GO_TYPES else None)


def parse_go_refs(text):
    """All G.O. references in ``text`` -> [{type, number, department, date}]."""
    out = []
    for m in GO_RE.finditer(text or ""):
        typ = _norm_type(m.group(1) or m.group(2))
        if typ is None:
            continue
        seg = text[m.end():m.end() + 160]
        dm = DATE_RE.search(seg)
        dept = None
        mm = re.match(r",?\s*([^,;]+?)(?=,\s*\d{1,2}(?:st|nd|rd|th)?\s+(?:" +
                      "|".join(MONTHS) + r")\s+\d{4})", seg)
        if not mm:
            mm = re.match(r",?\s*([^,;]{3,80})", seg)
        if mm:
            dept = mm.group(1).strip().strip(",. ")
            dept = re.sub(r"\s+", " ", dept) or None
        out.append({
            "type": typ,
            "number": int(m.group(3)),
            "department": dept,
            "date": (f"{dm.group(3)}-{MONTHS[dm.group(2).capitalize()]:02d}-"
                     f"{int(dm.group(1)):02d}") if dm else None,
        })
    return out


def sha256_bytes(data):
    return hashlib.sha256(data).hexdigest()


def build_go_index(db_path, out_dir, generated_at=None):
    db_path = Path(db_path)
    out_dir = Path(out_dir)
    go_dir = out_dir / "go"
    go_dir.mkdir(parents=True, exist_ok=True)
    if generated_at is None:
        generated_at = datetime.now(timezone.utc).isoformat()

    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    scanned = 0
    parsed_rows = 0
    groups = {}
    for r in conn.execute("""
            SELECT uid, issue_no, issue_date, gazette_number, category,
                   department, subject, notification_no, url, wayback_url,
                   http_status FROM extraordinary
            WHERE notification_no LIKE '%G.O.%' OR subject LIKE '%G.O.%'
            ORDER BY issue_date, issue_no, id"""):
        scanned += 1
        refs = parse_go_refs((r["notification_no"] or "") + " " + (r["subject"] or ""))
        if refs:
            parsed_rows += 1
        wb = r["wayback_url"] or ""
        status = ("live" if r["http_status"] == 200 else
                  "archived" if wb else
                  "dead" if r["http_status"] is not None else "unchecked")
        for ref in refs:
            dept_norm = " ".join((ref["department"] or r["department"] or "").upper().split())
            year = int((ref["date"] or r["issue_date"] or "0000")[:4] or 0)
            key = (dept_norm, ref["type"], ref["number"], year)
            entry = groups.setdefault(key, {
                "type": ref["type"], "number": ref["number"], "year": year,
                "date": ref["date"], "department": ref["department"] or r["department"] or "",
                "subject": (r["subject"] or "")[:160], "refs": [],
            })
            if ref["date"] and not entry["date"]:
                entry["date"] = ref["date"]
            if ref["department"] and len(ref["department"]) > len(entry["department"]):
                entry["department"] = ref["department"]
            entry["refs"].append({
                "uid": r["uid"] or "", "issue_no": r["issue_no"],
                "issue_date": r["issue_date"] or "",
                "gazette_number": r["gazette_number"] or "",
                "notification_no": (r["notification_no"] or "")[:160],
                "url": r["url"] or "", "wayback_url": wb, "status": status,
            })
    conn.close()

    entries = []
    for key in sorted(groups, key=lambda k: (groups[k]["date"] or "", k[0], k[2])):
        e = dict(groups[key])
        e["go"] = f"G.O. ({e['type']}) No. {e['number']}"
        e["ref_count"] = len(e["refs"])
        entries.append(e)
    entries.sort(key=lambda e: (e["date"] or "", e["go"]), reverse=True)

    data = json.dumps(entries, ensure_ascii=False, separators=(",", ":"),
                      sort_keys=True).encode("utf-8")
    (go_dir / "index.json").write_bytes(data)
    years = Counter(e["year"] for e in entries)
    manifest = {
        "schema_version": SCHEMA_VERSION,
        "generated_at": generated_at,
        "db_sha256": sha256_bytes(db_path.read_bytes()),
        "totals": {
            "go_entries": len(entries),
            "references": sum(e["ref_count"] for e in entries),
            "rows_scanned": scanned,
            "rows_parsed": parsed_rows,
            "parse_rate": round(parsed_rows / scanned, 4) if scanned else 0,
        },
        "years": {str(y): n for y, n in sorted(years.items()) if y},
        "file": "go/index.json", "bytes": len(data),
        "sha256": sha256_bytes(data),
        "notes": ("G.O.s published in the gazette, parsed from notification "
                  "references. Not a complete tn.gov.in G.O. archive. "
                  "Always verify in the linked PDF."),
    }
    (go_dir / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True),
        encoding="utf-8")
    return manifest


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--db", default=str(ROOT / "data" / "tngazette.db"))
    ap.add_argument("--out", default=str(ROOT / "_site"))
    args = ap.parse_args(argv)
    if not Path(args.db).exists():
        print(f"ERROR: database not found at {args.db}", file=sys.stderr)
        return 2
    m = build_go_index(args.db, args.out)
    t = m["totals"]
    print(f"go index: {t['go_entries']} G.O.s, {t['references']} references "
          f"({t['rows_parsed']}/{t['rows_scanned']} rows parsed)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
