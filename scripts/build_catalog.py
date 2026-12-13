#!/usr/bin/env python3
"""Build the agent-facing catalog index (links + metadata only).

This is a *separate* index from the homepage ``search-index.json``: that file
keeps its compact keys and order for the existing client-side search, while
the catalog carries full notification-level fields (uid, notification_no,
wayback URL, status) that a research prompt needs to cite evidence.

Outputs (into ``--out``, default ``_site``):
  * ``catalog/manifest.json``        schema, counts, per-year shards, checksums
  * ``catalog/<year>.json``          one shard per year (both tables)
  * ``artifacts/catalog.jsonl.gz``   full corpus, one row per entry (gzip)
  * ``artifacts/catalog-manifest.json``  copy of the manifest (when the
    JSONL is written)

Rows are **per notification, never deduped by URL**: one PDF routinely
carries many extraordinary notifications (``extraordinary.uid`` is the
identity), and deduping by URL silently hides all but one of them.

No PDF text is extracted here. ``reachable`` means the document is live
(HTTP 200) or has a Wayback backup; ``status`` is one of
live|archived|dead|unchecked.
"""

import argparse
import gzip
import hashlib
import io
import json
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

SCHEMA_VERSION = 1
GAZETTE_SUBJECT_CHARS = 500


def sha256_of(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def sha256_bytes(data):
    return hashlib.sha256(data).hexdigest()


def row_status(http_status, wayback_url):
    if http_status == 200:
        return "live"
    if wayback_url:
        return "archived"
    if http_status is not None:
        return "dead"           # 404, or -1 (source unreachable at check time)
    return "unchecked"


def _norm_url(v):
    return v or ""


def iter_extraordinary(conn):
    q = """
        SELECT uid, issue_no, issue_date, gazette_number, category, department,
               subject, notification_no, url, wayback_url, wayback_date,
               http_status FROM extraordinary ORDER BY issue_date, issue_no, id"""
    for r in conn.execute(q):
        wb = _norm_url(r["wayback_url"])
        status = row_status(r["http_status"], wb)
        yield {
            "type": "extraordinary",
            "uid": r["uid"] or "",
            "year": int((r["issue_date"] or "0000")[:4] or 0),
            "issue_no": r["issue_no"],
            "issue_date": r["issue_date"] or "",
            "gazette_number": r["gazette_number"] or "",
            "category": r["category"] or "",
            "department": r["department"] or "",
            "subject": r["subject"] or "",
            "notification_no": r["notification_no"] or "",
            "url": _norm_url(r["url"]),
            "wayback_url": wb,
            "wayback_date": r["wayback_date"] or "",
            "http_status": r["http_status"],
            "status": status,
            "reachable": status in ("live", "archived"),
        }


def iter_gazettes(conn):
    q = """
        SELECT g.id AS gid, gi.issue_no AS issue_no, g.issue_date, g.part,
               g.content, g.url, g.wayback_url, g.wayback_date, g.http_status,
               COALESCE(g.year, CAST(substr(g.issue_date, 1, 4) AS INTEGER)) AS yr
        FROM gazettes g LEFT JOIN gazette_issues gi ON g.issue_id = gi.id
        ORDER BY g.issue_date, gi.issue_no, g.id"""
    for r in conn.execute(q):
        wb = _norm_url(r["wayback_url"])
        status = row_status(r["http_status"], wb)
        yield {
            "type": "gazette",
            "uid": f"gazette-{r['gid']}",
            "year": int(r["yr"] or 0),
            "issue_no": r["issue_no"],
            "issue_date": r["issue_date"] or "",
            "gazette_number": r["part"] or "",
            "category": "",
            "department": r["part"] or "",
            "subject": (r["content"] or "")[:GAZETTE_SUBJECT_CHARS],
            "notification_no": "",
            "url": _norm_url(r["url"]),
            "wayback_url": wb,
            "wayback_date": r["wayback_date"] or "",
            "http_status": r["http_status"],
            "status": status,
            "reachable": status in ("live", "archived"),
        }


def _gzip_deterministic(payload_bytes):
    buf = io.BytesIO()
    with gzip.GzipFile(filename="", mode="wb", compresslevel=6, mtime=0,
                       fileobj=buf) as gz:
        gz.write(payload_bytes)
    return buf.getvalue()


def build_catalog(db_path, out_dir, generated_at=None, write_jsonl=True):
    """Build catalog shards + manifest under ``out_dir``; return manifest."""
    db_path = Path(db_path)
    out_dir = Path(out_dir)
    catalog_dir = out_dir / "catalog"
    catalog_dir.mkdir(parents=True, exist_ok=True)
    if generated_at is None:
        generated_at = datetime.now(timezone.utc).isoformat()

    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    rows = list(iter_extraordinary(conn)) + list(iter_gazettes(conn))
    conn.close()
    rows.sort(key=lambda r: (r["issue_date"], r["type"], r["issue_no"] or 0,
                             r["uid"]))

    years = {}
    for r in rows:
        y = r["year"]
        bucket = years.setdefault(y, {"entries": 0, "extraordinary": 0,
                                      "gazettes": 0, "reachable": 0,
                                      "unreachable": 0, "_urls": set()})
        bucket["entries"] += 1
        bucket["extraordinary" if r["type"] == "extraordinary" else "gazettes"] += 1
        bucket["reachable" if r["reachable"] else "unreachable"] += 1
        if r["url"]:
            bucket["_urls"].add(r["url"])

    year_meta = {}
    for y in sorted(years):
        shard = [r for r in rows if r["year"] == y]
        data = json.dumps(shard, ensure_ascii=False, separators=(",", ":"),
                          sort_keys=True).encode("utf-8")
        name = f"{y}.json" if y else "unknown.json"
        (catalog_dir / name).write_bytes(data)
        b = years[y]
        year_meta[str(y)] = {
            "entries": b["entries"], "extraordinary": b["extraordinary"],
            "gazettes": b["gazettes"], "reachable": b["reachable"],
            "unreachable": b["unreachable"], "distinct_pdfs": len(b["_urls"]),
            "file": f"catalog/{name}", "bytes": len(data),
            "sha256": sha256_bytes(data),
        }

    distinct_pdfs = len({r["url"] for r in rows if r["url"]})
    totals = {
        "entries": len(rows),
        "extraordinary": sum(1 for r in rows if r["type"] == "extraordinary"),
        "gazettes": sum(1 for r in rows if r["type"] == "gazette"),
        "distinct_pdfs": distinct_pdfs,
        "reachable": sum(1 for r in rows if r["reachable"]),
        "unreachable": sum(1 for r in rows if not r["reachable"]),
    }

    jsonl_info = None
    if write_jsonl:
        payload = "".join(
            json.dumps(r, ensure_ascii=False, separators=(",", ":"),
                       sort_keys=True) + "\n" for r in rows).encode("utf-8")
        gz_data = _gzip_deterministic(payload)
        art = out_dir / "artifacts"
        art.mkdir(parents=True, exist_ok=True)
        (art / "catalog.jsonl.gz").write_bytes(gz_data)
        jsonl_info = {"file": "artifacts/catalog.jsonl.gz",
                      "bytes": len(gz_data), "sha256": sha256_bytes(gz_data),
                      "uncompressed_bytes": len(payload)}

    manifest = {
        "schema_version": SCHEMA_VERSION,
        "generated_at": generated_at,
        "db_sha256": sha256_of(db_path),
        "totals": totals,
        "years": year_meta,
        "catalog_jsonl_gz": jsonl_info,
        "notes": (
            "One row per notification/entry; never dedupe by URL. "
            "Gazette subject is a content excerpt. reachable = live (HTTP 200) "
            "or Wayback-backed. No PDF text is included — links + metadata only."
        ),
    }
    text = json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True)
    (catalog_dir / "manifest.json").write_text(text, encoding="utf-8")
    if write_jsonl:
        (out_dir / "artifacts" / "catalog-manifest.json").write_text(
            text, encoding="utf-8")
    return manifest


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--db", default=str(ROOT / "data" / "tngazette.db"))
    ap.add_argument("--out", default=str(ROOT / "_site"))
    ap.add_argument("--no-jsonl", action="store_true",
                    help="skip artifacts/catalog.jsonl.gz")
    args = ap.parse_args(argv)
    if not Path(args.db).exists():
        print(f"ERROR: database not found at {args.db}", file=sys.stderr)
        return 2
    m = build_catalog(args.db, args.out, write_jsonl=not args.no_jsonl)
    t = m["totals"]
    print(f"catalog: {t['entries']} entries "
          f"({t['extraordinary']} extraordinary, {t['gazettes']} gazettes), "
          f"{t['distinct_pdfs']} distinct PDFs, {t['reachable']} reachable; "
          f"shards in {args.out}/catalog/")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
