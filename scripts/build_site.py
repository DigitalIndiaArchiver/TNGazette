#!/usr/bin/env python3
"""Build the GitHub Pages dashboard for TN Gazette Archiver.

Reads (read-only):
  * data/tngazette.db        -> coverage / availability stats
  * git history              -> activity (commits per month, recent commits)
  * optional Actions runs    -> JSON file from the GitHub API (--runs-json),
                                or live API in the browser via assets/app.js
  * data/* artifacts         -> sizes + SHA-256, copied into _site/artifacts/

Writes a dependency-free static site (site/template.html + assets) to --out.
No network is required except the optional source-site probe (--no-probe
to skip). See .github/workflows/pages.yml for the CI invocation.

Usage:
    python scripts/build_site.py [--out _site] [--repo owner/name]
        [--runs-json runs.json] [--artifacts all|csvs|none] [--no-probe]
"""

import argparse
import hashlib
import html
import json
import os
import shutil
import sqlite3
import subprocess
import sys
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

from gazette_db import DB_PATH, DATA_DIR  # noqa: E402  (stdlib-only module)

ARTIFACT_FILES = [
    "tngazette.db", "ExtraOrdinaryGazattes.csv", "Gazattes.csv", "GazatteIssues.csv",
    "ExtraOrdinaryGazattes_2023.csv", "Gazattes_2023.csv", "GazatteIssues_2023.csv",
    "REPORT.txt",
]
WORKFLOWS = [
    ("Weekly Gazette Refresh", "refresh.yml", "Mondays 06:00 UTC + manual",
     "Scrapes new gazettes, checks URLs, exports CSVs, commits data/."),
    ("Deploy GitHub Pages (this site)", "pages.yml", "On data push / after refresh / Tuesdays 00:00 UTC + manual",
     "Rebuilds this dashboard from the DB, git history and run status."),
    ("Datasette check", "datasette.yml", "Push to main (data/)",
     "Validates the DB loads/serves in Datasette (`datasette serve data/tngazette.db` locally)."),
]


def fmt(n):
    return f"{n:,}"


def sha256_of(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def human_size(n):
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.1f} {unit}" if unit != "B" else f"{n} B"
        n /= 1024


def db_stats(db_path):
    """Richer stats than gazette_db.get_stats(): per-year + wayback splits."""
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row

    def by_year(table, year_expr):
        q = f"""
            SELECT {year_expr} AS year, COUNT(*) AS total,
              COALESCE(SUM(http_status = 200),0) AS live,
              COALESCE(SUM(http_status = 404),0) AS dead404,
              COALESCE(SUM(http_status IS NULL),0) AS unchecked,
              COALESCE(SUM(http_status NOT IN (200, 404) AND http_status IS NOT NULL),0) AS other,
              COALESCE(SUM(wayback_url IS NOT NULL AND wayback_url != ''),0) AS wayback,
              COALESCE(SUM(http_status = 200 OR (wayback_url IS NOT NULL AND wayback_url != '')),0) AS reachable
            FROM {table} GROUP BY year ORDER BY year"""
        return [dict(r) for r in conn.execute(q)]

    extra_y = by_year("extraordinary", "CAST(substr(issue_date,1,4) AS INTEGER)")
    gaz_y = by_year("gazettes", "year")

    def totals(table):
        r = conn.execute(f"""
            SELECT COUNT(*) total,
              COALESCE(SUM(http_status = 200),0) live,
              COALESCE(SUM(http_status = 404),0) dead404,
              COALESCE(SUM(http_status IS NULL),0) unchecked,
              COALESCE(SUM(http_status NOT IN (200,404) AND http_status IS NOT NULL),0) other,
              SUM(wayback_url IS NOT NULL AND wayback_url != '') wayback,
              COALESCE(SUM(http_status = 200 OR (wayback_url IS NOT NULL AND wayback_url != '')),0) reachable,
              COUNT(DISTINCT url) distinct_urls, MAX(last_checked) last_checked
            FROM {table}""").fetchone()
        return dict(r)

    issues = conn.execute("SELECT COUNT(*) FROM gazette_issues").fetchone()[0]
    years = sorted({r["year"] for r in extra_y + gaz_y if r["year"]})
    ex_t, gz_t = totals("extraordinary"), totals("gazettes")
    conn.close()
    return {"extraordinary": ex_t, "gazettes": gz_t,
            "gazette_issues_total": issues, "extraordinary_by_year": extra_y,
            "gazettes_by_year": gaz_y, "years": years}


def landing_data(db_path):
    """End-user landing data: samples, top departments, and a compact
    search index (one record per gazette entry) for client-side search."""
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row

    samples = [dict(r) for r in conn.execute("""
        SELECT issue_no, issue_date, gazette_number, subject, department, url, wayback_url, http_status
        FROM extraordinary
        WHERE subject IS NOT NULL AND subject != ''
        ORDER BY issue_date DESC LIMIT 3""")]

    departments = [dict(r) for r in conn.execute("""
        SELECT department, COUNT(*) AS n FROM extraordinary
        WHERE department IS NOT NULL AND department != ''
        GROUP BY department ORDER BY n DESC LIMIT 6""")]

    search = []
    for r in conn.execute("""
            SELECT issue_no, issue_date, gazette_number, subject, department,
                   url, wayback_url, http_status FROM extraordinary ORDER BY id"""):
        best = r["url"] if r["http_status"] == 200 else (r["wayback_url"] or r["url"] or "")
        kind = "Extraordinary" + (f" · {r['department']}" if r["department"] else "")
        if r["http_status"] != 200 and r["wayback_url"]:
            kind += " · archived copy"
        search.append({"i": r["issue_no"], "d": r["issue_date"],
                       "t": r["subject"] or r["gazette_number"] or "",
                       "u": best, "w": "", "k": kind})
    for r in conn.execute("""
            SELECT gi.issue_no AS issue_no, g.issue_date AS issue_date, g.part AS part,
                   g.content AS content, g.url AS url, g.wayback_url AS wayback_url,
                   g.http_status AS http_status
            FROM gazettes g LEFT JOIN gazette_issues gi ON g.issue_id = gi.id ORDER BY g.id"""):
        best = r["url"] if r["http_status"] == 200 else (r["wayback_url"] or r["url"] or "")
        kind = "Gazette" + (f" · {r['part']}" if r["part"] else "")
        if r["http_status"] != 200 and r["wayback_url"]:
            kind += " · archived copy"
        title = " — ".join(x for x in [r["part"] or "", (r["content"] or "")[:140]] if x)
        search.append({"i": r["issue_no"] or "", "d": r["issue_date"] or "",
                       "t": title, "u": best, "w": "", "k": kind})
    conn.close()
    return {"samples": samples, "departments": departments, "search_index": search}


def git_activity(root=ROOT, months=12):
    """Commits per month (last `months`) + recent commits + contributors."""
    def run(*args):
        try:
            out = subprocess.run(["git", *args], cwd=root, capture_output=True,
                                 text=True, timeout=30, check=False)
            return out.stdout if out.returncode == 0 else ""
        except Exception:
            return ""

    now = datetime.now(timezone.utc)
    cutoff = (now.replace(day=1) - timedelta(days=32 * (months - 1)))
    buckets = []
    y, m = cutoff.year, cutoff.month
    for _ in range(months):
        buckets.append(f"{y:04d}-{m:02d}")
        m += 1
        if m > 12:
            m, y = 1, y + 1

    counts = Counter()
    recent, authors = [], Counter()
    for line in run("log", "--pretty=format:%aI|%an|%s|%h").splitlines():
        parts = line.split("|", 3)
        if len(parts) < 4:
            continue
        date_s, author, subject, short = parts
        authors[author] += 1
        month = date_s[:7]
        if month in buckets:
            counts[month] += 1
        if len(recent) < 12:
            recent.append({"date": date_s[:10], "author": author,
                           "subject": subject, "sha": short})
    return {"commits_by_month": [{"month": b, "commits": counts.get(b, 0)} for b in buckets],
            "recent_commits": recent, "contributors": dict(authors.most_common())}


def normalise_runs(raw):
    """Accept GitHub API dict ({workflow_runs:[...]}) or a bare list."""
    if isinstance(raw, dict):
        raw = raw.get("workflow_runs", [])
    out = []
    for r in raw or []:
        created, updated = r.get("created_at"), r.get("updated_at")
        minutes = None
        try:
            c = datetime.fromisoformat(created.replace("Z", "+00:00"))
            u = datetime.fromisoformat(updated.replace("Z", "+00:00"))
            minutes = round((u - c).total_seconds() / 60, 1)
        except Exception:
            pass
        out.append({
            "name": r.get("name"), "status": r.get("status"),
            "conclusion": r.get("conclusion"), "event": r.get("event"),
            "branch": r.get("head_branch"), "created_at": created,
            "duration_min": minutes, "html_url": r.get("html_url"),
            "run_number": r.get("run_number"),
        })
    return out


def probe_source():
    """HEAD the source site; returns (ok, detail). Never raises."""
    try:
        import urllib.request
        req = urllib.request.Request(
            "https://www.stationeryprinting.tn.gov.in/",
            headers={"User-Agent": "TN Gazette Archiver Pages/1.0"}, method="HEAD")
        with urllib.request.urlopen(req, timeout=10) as r:
            return True, f"HTTP {r.status} at build time"
    except Exception as e:  # URLError, HTTPError, timeout...
        return False, f"Unreachable at build time ({type(e).__name__})"


def git_last_modified(relpath):
    try:
        out = subprocess.run(["git", "log", "-1", "--format=%cs", "--", relpath],
                             cwd=ROOT, capture_output=True, text=True, timeout=15)
        return out.stdout.strip() or None
    except Exception:
        return None


def artifacts_info(out_dir, mode):
    """Describe data artifacts; copy them per mode (all|csvs|none)."""
    dest = Path(out_dir) / "artifacts"
    rows = []
    total_bytes = 0
    for name in ARTIFACT_FILES:
        src = DATA_DIR / name
        if not src.exists():
            continue
        size = src.stat().st_size
        total_bytes += size
        copy = mode == "all" or (mode == "csvs" and name.endswith(".csv"))
        if copy:
            dest.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dest / name)
        rows.append({
            "file": name, "size_bytes": size, "size": human_size(size),
            "sha256": sha256_of(src), "modified_in_git": git_last_modified(f"data/{name}"),
            "url": f"artifacts/{name}" if copy else
                   (f"https://raw.githubusercontent.com/{REPO_PLACEHOLDER}/main/data/{name}"),
            "kind": "SQLite DB" if name.endswith(".db") else ("Report" if name.endswith(".txt") else "CSV export"),
        })
    return rows, total_bytes


REPO_PLACEHOLDER = "srikanthlogic/TNGazette"


def esc(s):
    return html.escape(str(s if s is not None else ""), quote=True)


def pill(status, conclusion):
    if status != "completed":
        return f'<span class="pill run">{esc(status or "queued")}</span>'
    if conclusion == "success":
        return '<span class="pill ok">success</span>'
    if conclusion in (None, "", "skipped", "neutral"):
        return f'<span class="pill idle">{esc(conclusion or status)}</span>'
    return f'<span class="pill fail">{esc(conclusion)}</span>'


def render(stats, activity, runs, artifacts, art_bytes, repo, branch, probe, now, issuer_rows=None):
    ex, gz = stats["extraordinary"], stats["gazettes"]
    total_all = ex["total"] + gz["total"] + stats["gazette_issues_total"]
    reachable = ex["reachable"] + gz["reachable"]
    dead_no_wb = (ex["dead404"] - (ex["wayback"] and 0))  # refined below

    # Dead-but-not-backed-up = 404/other with no wayback_url (approximated
    # from the per-year rows in the table; headline uses totals we have).
    def dead_unbacked(t):
        return max(t["total"] - t["reachable"] - t["unchecked"], 0)

    years = stats["years"]
    ymap_e = {r["year"]: r for r in stats["extraordinary_by_year"]}
    ymap_g = {r["year"]: r for r in stats["gazettes_by_year"]}

    ybars, yrows = [], []
    for y in years:
        e = ymap_e.get(y, {}); g = ymap_g.get(y, {})
        tot = (e.get("total") or 0) + (g.get("total") or 0)
        live = (e.get("live") or 0) + (g.get("live") or 0)
        wb_only = max((e.get("reachable") or 0) + (g.get("reachable") or 0) - live, 0)
        dead = max(tot - ((e.get("reachable") or 0) + (g.get("reachable") or 0)) - ((e.get("unchecked") or 0) + (g.get("unchecked") or 0)), 0)
        unc = (e.get("unchecked") or 0) + (g.get("unchecked") or 0)
        if tot:
            pct = lambda v: f"{100.0 * v / tot:.1f}%"
            ybars.append(
                f'<div class="barwrap" title="{y}: {fmt(tot)} records, {fmt(live)} live">'
                f'<div class="bar" style="height:{max(4, 100*tot/max(1,max((ymap_e.get(yy,{}).get("total") or 0)+(ymap_g.get(yy,{}).get("total") or 0) for yy in years))):.0f}%">'
                f'<div class="seg-live" style="height:{pct(live)}"></div>'
                f'<div class="seg-wb" style="height:{pct(wb_only)}"></div>'
                f'<div class="seg-dead" style="height:{pct(dead)}"></div>'
                f'<div class="seg-unchecked" style="height:{pct(unc)}"></div></div>'
                f'<span class="ylab">{y}</span></div>')
        yrows.append(
            f"<tr><td>{y}</td><td>{fmt(e.get('total') or 0)}</td><td>{fmt(g.get('total') or 0)}</td>"
            f"<td>{fmt(live)}</td><td>{fmt(wb_only)}</td><td>{fmt(dead)}</td><td>{fmt(unc)}</td>"
            f"<td>{fmt(e.get('wayback') or 0)}</td></tr>")

    # Availability donut (combined live / wayback-only / dead-unbacked / unchecked)
    tot2 = ex["total"] + gz["total"]
    live_all = ex["live"] + gz["live"]
    reach_all = ex["reachable"] + gz["reachable"]
    unc_all = ex["unchecked"] + gz["unchecked"]
    wb_only_all = max(reach_all - live_all, 0)
    dead_all = max(tot2 - reach_all - unc_all, 0)
    def pct_of(v):
        return 100.0 * v / tot2 if tot2 else 0
    a, b, c = pct_of(live_all), pct_of(live_all) + pct_of(wb_only_all), pct_of(live_all) + pct_of(wb_only_all) + pct_of(dead_all)
    donut = (f'background:conic-gradient(#1c2b3a 0 {a:.1f}%,#c98a1b {a:.1f}% {b:.1f}%,'
             f'#9b2226 {b:.1f}% {c:.1f}%,#b9c2cc {c:.1f}% 100%)')
    availability = (
        f'<div class="donut-wrap"><div class="donut" style="{donut}" '
        f'aria-label="Live {fmt(live_all)}, Wayback-only {fmt(wb_only_all)}, dead {fmt(dead_all)}, unchecked {fmt(unc_all)}"></div>'
        f'<ul><li><strong>{fmt(live_all)}</strong> live on source ({pct_of(live_all):.1f}%)</li>'
        f'<li><strong>{fmt(wb_only_all)}</strong> dead on source, on Wayback ({pct_of(wb_only_all):.1f}%)</li>'
        f'<li><strong>{fmt(dead_all)}</strong> dead, no backup ({pct_of(dead_all):.1f}%)</li>'
        f'<li><strong>{fmt(unc_all)}</strong> unchecked ({pct_of(unc_all):.1f}%)</li></ul></div>')

    source_status = (
        f'<p><span class="pill {"ok" if probe[0] else "fail"}">{"online" if probe[0] else "unreachable"}</span></p>'
        f'<p class="small">stationeryprinting.tn.gov.in — {esc(probe[1])}. '
        'When offline, the weekly workflow falls back to Wayback snapshots.</p>')

    # Activity bars
    months = activity["commits_by_month"]
    mx = max([m["commits"] for m in months] + [1])
    act_bars = "".join(
        f'<div class="barwrap" title="{m["month"]}: {m["commits"]} commits">'
        f'<div class="actbar" style="height:{max(2, 100*m["commits"]/mx):.0f}%"></div>'
        f'<span class="ylab">{m["month"]}</span></div>' for m in months)
    contrib = ", ".join(f"{esc(k)} ({v})" for k, v in list(activity["contributors"].items())[:6]) or "—"
    recent_rows = "".join(
        f'<tr><td><a href="https://github.com/{esc(repo)}/commit/{esc(c["sha"])}"><code>{esc(c["sha"])}</code></a></td>'
        f'<td>{esc(c["date"])}</td><td style="text-align:left">{esc(c["author"])}</td>'
        f'<td style="text-align:left">{esc(c["subject"])}</td></tr>' for c in activity["recent_commits"])
    recent = (f'<table><thead><tr><th>Commit</th><th>Date</th><th>Author</th><th>Message</th></tr></thead>'
              f'<tbody>{recent_rows}</tbody></table>') if recent_rows else "<p>No git history available in this build.</p>"
    activity_html = (f'<div class="bars">{act_bars}</div>'
                     f'<p class="small">Commits per month, last 12 months. Contributors: {contrib}</p>')

    if runs:
        run_rows = "".join(
            f'<tr><td>#{esc(r["run_number"])}</td>'
            f'<td style="text-align:left"><a href="{esc(r["html_url"])}">{esc(r["name"])}</a></td>'
            f'<td>{pill(r["status"], r["conclusion"])}</td><td>{esc(r["branch"])}</td>'
            f'<td>{esc(r["event"])}</td><td>{esc((r["created_at"] or "")[:16].replace("T", " "))} UTC</td>'
            f'<td>{esc(r["duration_min"]) if r["duration_min"] is not None else "—"}</td></tr>'
            for r in runs[:15])
        runs_html = (f'<table id="runs-table"><thead><tr><th>Run</th><th>Workflow</th><th>Result</th>'
                     f'<th>Branch</th><th>Event</th><th>Started</th><th>Mins</th></tr></thead>'
                     f'<tbody>{run_rows}</tbody></table>')
        runs_note = f"Showing {min(len(runs), 15)} of {len(runs)} recent runs from the build-time API snapshot."
    else:
        runs_html = ('<p><span class="pill idle">no runs recorded</span></p>'
                     '<p class="small">No GitHub Actions runs were found when this page was built. '
                     'Scheduled workflows only run from the default branch (<code>main</code>) — '
                     'merge <code>v2-rewrite</code> to enable the weekly refresh and this dashboard’s data pipeline.</p>')
        runs_note = ""

    art_rows = "".join(
        f'<tr><td style="text-align:left"><a href="{esc(a["url"])}">{esc(a["file"])}</a> '
        f'<span class="small">({esc(a["kind"])})</span></td><td>{esc(a["size"])}</td>'
        f'<td>{esc(a["modified_in_git"]) or "—"}</td>'
        f'<td class="mono" title="{esc(a["sha256"])}">{esc(a["sha256"][:12])}…</td></tr>'
        for a in artifacts)
    artifacts_html = (f'<table><thead><tr><th>Artifact</th><th>Size</th><th>Last changed (git)</th>'
                      f'<th>SHA-256</th></tr></thead><tbody>{art_rows}</tbody></table>'
                      f'<p class="small">Total published data: {esc(human_size(art_bytes))}. '
                      'Full SHA-256 values are in <a href="data.json">data.json</a>.</p>')

    wf_rows = "".join(
        f'<tr><td style="text-align:left"><a href="https://github.com/{esc(repo)}/actions/workflows/{esc(f)}">{esc(n)}</a></td>'
        f'<td style="text-align:left">{esc(sched)}</td><td style="text-align:left">{esc(desc)}</td></tr>'
        for n, f, sched, desc in WORKFLOWS)
    workflows_html = (f'<table><thead><tr><th>Workflow</th><th>Schedule</th><th>What it does</th></tr></thead>'
                      f'<tbody>{wf_rows}</tbody></table>')

    kpis = [
        ("Records archived", fmt(total_all), ""),
        ("Extraordinary", fmt(ex["total"]), f'{fmt(ex["live"])} live · {fmt(ex["dead404"])} dead'),
        ("Regular gazettes", fmt(gz["total"]), f'{fmt(gz["live"])} live · {fmt(gz["dead404"])} dead'),
        ("Gazette issues", fmt(stats["gazette_issues_total"]), ""),
        ("Reachable (live/Wayback)", fmt(reachable), f"{100.0*reachable/max(tot2,1):.1f}% of PDFs"),
        ("Dead, no backup", fmt(dead_all), "red"),
        ("Years covered", f"{min(years)}–{max(years)}" if years else "—", f"{len(years)} years"),
        ("Unchecked", fmt(unc_all), ""),
    ]
    _kpi_inner = "".join(
        f'<div class="kpi {"red" if sub == "red" else ""}"><div class="n">{esc(n)}</div>'
        f'<div class="l">{esc(label)}</div>' + (f'<div class="small">{esc(sub)}</div>' if sub and sub != "red" else "") + "</div>"
        for label, n, sub in kpis)
    kpi_cards = f'<div class="kpis">{_kpi_inner}</div>'

    banner = ""
    if branch and branch != "main":
        banner = (f'<p class="banner">Preview build from branch <code>{esc(branch)}</code>. '
                  'Scheduled automation and this site’s production deployment run from <code>main</code>.</p>')

    _checked = [v for v in (ex["last_checked"], gz["last_checked"]) if v]
    data_as_of = max(_checked) if _checked else "—"
    generated = now.strftime("%Y-%m-%d %H:%M UTC")
    issuer_html = "<p class=\"small\">No issuer embeddings yet.</p>"
    if issuer_rows and len(issuer_rows) > 1:
        import itertools as _it
        _pairs = []
        for a, b in _it.combinations(issuer_rows[:60], 2):
            _pairs.append((sum(x * y for x, y in zip(a["vector"], b["vector"])), a, b))
        _pairs.sort(key=lambda t: -t[0])
        _rows = "".join(
            f'<tr><td style="text-align:left">{esc(a["issuer"])}</td><td>{fmt(a["count"])}</td>'
            f'<td style="text-align:left">{esc(b["issuer"])}</td><td>{fmt(b["count"])}</td><td>{sim:.3f}</td></tr>'
            for sim, a, b in _pairs[:8])
        issuer_html = ("<p class=\"small\">Most similar issuing departments by embedding centroid "
                       f"(of {fmt(len(issuer_rows))} issuers; full vectors in <a href=\"issuers.json\">issuers.json</a>). "
                       "Centroids are 256-dim hashed TF-IDF over entry metadata, computed at build time.</p>"
                       '<div class="card"><label for="issuer-q"><strong>Find similar issuers</strong></label> '
                       '<input id="issuer-q" type="search" list="issuer-names" autocomplete="off" '
                       'placeholder="Type a department, e.g. LAW DEPARTMENT" style="width:min(480px,100%);font-size:1rem;padding:.5rem .8rem;border:1.5px solid var(--ink);border-radius:8px;background:#fff"> '
                       '<datalist id="issuer-names"></datalist>'
                       '<div id="issuer-results" class="small" style="margin-top:.6rem">Start typing — nearest issuers by centroid cosine appear here.</div></div>'
                       '<details><summary>Similar departments table</summary>'
                       f'<table><thead><tr><th>Issuer</th><th>Entries</th><th>Issuer</th><th>Entries</th><th>Cosine</th></tr></thead><tbody>{_rows}</tbody></table></details>')
    return {
        "__REPO__": repo, "__REPO_URL__": f"https://github.com/{repo}",
        "__GENERATED_AT__": generated, "__DATA_AS_OF__": esc(data_as_of),
        "__BRANCH__": esc(branch or "—"), "__BRANCH_BANNER__": banner,
        "__KPI_CARDS__": kpi_cards, "__AVAILABILITY__": availability,
        "__SOURCE_STATUS__": source_status, "__YEAR_BARS__": (
            f'<div class="bars">{"".join(ybars)}</div>'
            '<p class="legend"><i style="background:#1c2b3a"></i>Live<i style="background:#c98a1b"></i>Wayback-only'
            '<i style="background:#9b2226"></i>Dead, no backup<i style="background:#b9c2cc"></i>Unchecked</p>'),
        "__YEAR_TABLE__": (f'<table><thead><tr><th>Year</th><th>Extraordinary</th><th>Gazettes</th><th>Live</th>'
                           f'<th>Wayback-only</th><th>Dead</th><th>Unchecked</th><th>On Wayback (rows)</th></tr></thead>'
                           f'<tbody>{"".join(yrows)}</tbody></table>'),
        "__ACTIVITY__": activity_html, "__RECENT_COMMITS__": recent,
        "__RUNS_TABLE__": runs_html, "__RUNS_NOTE__": esc(runs_note),
        "__ARTIFACTS_TABLE__": artifacts_html,
        "__ISSUER_SIMILARITY__": issuer_html, "__WORKFLOWS__": workflows_html,
    }


def render_landing(stats, landing, artifacts, repo, branch, now, lang="en"):
    """End-user homepage: what this is, why it matters, browse + download."""
    import base64 as _b64
    ex, gz = stats["extraordinary"], stats["gazettes"]
    tot = ex["total"] + gz["total"]
    reachable = ex["reachable"] + gz["reachable"]
    years = stats["years"]
    ymap_e = {r["year"]: r for r in stats["extraordinary_by_year"]}
    ymap_g = {r["year"]: r for r in stats["gazettes_by_year"]}

    L = {
        "en": dict(entries="archive entries", years="years", reachable="reachable",
                   backed="entries backed up on Wayback",
                   distinct="distinct PDFs (many notifications share one)",
                   banner_pre="Preview build from branch", banner_post="of the archive site.",
                   entries_word="entries", extra_link="Extraordinary listings ↗",
                   gaz_link="Weekly gazettes ↗"),
        "ta": dict(entries="காப்பக உள்ளீடுகள்", years="ஆண்டுகள்", reachable="அணுகக்கூடியவை",
                   backed="Wayback-இல் காப்புப்பிரதி உள்ள உள்ளீடுகள்",
                   distinct="வெவ்வேறு PDFகள் (பல அறிவிப்புகள் ஒரே PDF-ஐப் பகிரும்)",
                   banner_pre="முன்னோட்டக் கிளை", banner_post="-இலிருந்து உருவாக்கப்பட்டது.",
                   entries_word="உள்ளீடுகள்", extra_link="அசாதாரண அறிவிப்புகள் ↗",
                   gaz_link="வாராந்திர அரசிதழ்கள் ↗"),
    }[lang]

    hero = (f'<div class="herostats">'
            f'<div><strong>{fmt(tot)}</strong> {L["entries"]}</div>'
            f'<div><strong>{years[0]}–{years[-1]}</strong> · {len(years)} {L["years"]}</div>'
            f'<div><strong>{fmt(reachable)}</strong> {L["reachable"]} ({100.0*reachable/max(tot,1):.1f}%)</div>'
            f'<div><strong>{fmt(ex["wayback"] + gz["wayback"])}</strong> {L["backed"]}</div>'
            f'<div><strong>{fmt(ex["distinct_urls"] + gz["distinct_urls"])}</strong> {L["distinct"]}</div></div>')

    banner = ""
    if branch and branch != "main":
        banner = (f'<p class="banner">{L["banner_pre"]} <code>{esc(branch)}</code> {L["banner_post"]}</p>')

    ycards = []
    for y in years:
        e = ymap_e.get(y, {}); g = ymap_g.get(y, {})
        b64 = _b64.b64encode(str(y).encode()).decode()
        ycards.append(
            f'<div class="yearcard"><div class="y">{y}</div>'
            f'<div class="small">{fmt((e.get("total") or 0) + (g.get("total") or 0))} {L["entries_word"]}</div>'
            f'<a href="https://www.stationeryprinting.tn.gov.in/extra_ordinary_lists.php?id={b64}" '
            f'target="_blank" rel="noopener">{L["extra_link"]}</a>'
            f'<a href="https://www.stationeryprinting.tn.gov.in/Gazette_Publications_2008.php?id={b64}" '
            f'target="_blank" rel="noopener">{L["gaz_link"]}</a></div>')
    year_cards = f'<div class="years">{"".join(ycards)}</div>'

    def best_url(r):
        return r["url"] if r.get("http_status") == 200 else (r.get("wayback_url") or r.get("url") or "")
    sample_items = "".join(
        f'<li><a href="{esc(best_url(r))}" target="_blank" rel="noopener">{esc(r["subject"])}</a> '
        f'<span class="small">· {esc(r["issue_date"])} · {esc(r["department"] or "")}</span></li>'
        for r in landing["samples"]) or "<li>No examples available.</li>"
    samples_html = f'<ul class="search-results">{sample_items}</ul>'

    dept_items = "".join(f'<li>{esc(d["department"])} <span class="small">({fmt(d["n"])} entries)</span></li>'
                         for d in landing["departments"]) or "<li>—</li>"
    _exp_link = ("Explore all departments and similar issuers →" if lang == "en"
                 else "அனைத்துத் துறைகளையும் ஒத்த துறைகளையும் ஆராயுங்கள் →")
    _exp_href = "dashboard.html#issuers" if lang == "en" else "../dashboard.html#issuers"
    categories_html = (f'<ul class="search-results">{dept_items}</ul>'
                       f'<p class="small"><a href="{_exp_href}">{_exp_link}</a></p>')

    if lang == "ta":
        type_cards = (
            f'<div class="grid3">'
            f'<div class="card"><h3>அசாதாரண அரசிதழ்கள்</h3><p>வாராந்திர சுழற்சிக்கு வெளியே வெளியிடப்பட்ட <strong>{fmt(ex["total"])}</strong> அறிவிப்புகளும் உத்தரவுகளும் — நியமனங்கள், விதிகள், நிலம் மற்றும் நிறுவன அறிவிப்புகள். இன்று {fmt(ex["live"])} இணைப்புகள் நேரடியாக உள்ளன.</p></div>'
            f'<div class="card"><h3>வாராந்திர அரசிதழ்கள்</h3><p><strong>{fmt(stats["gazette_issues_total"])}</strong> வாராந்திர இதழ்களில் <strong>{fmt(gz["total"])}</strong> பிரிவு நிலை ஆவணங்கள் — அரசுத் துறைகள், நீதிமன்றங்கள் மற்றும் உள்ளாட்சி அமைப்புகளின் வழக்கமான அதிகாரப்பூர்வ பதிவு.</p></div>'
            f'<div class="card"><h3>ஒவ்வொரு இணைப்பும் சரிபார்க்கப்பட்டது</h3><p>ஒவ்வொரு ஆவண இணைப்பும் மூலத் தளத்திலும் Wayback Machine-இலும் காலமுறையில் சரிபார்க்கப்படுகிறது — ஆவணம் நேரடியாக உள்ளதா, காப்பகத்தில் உள்ளதா, அல்லது தொலைந்ததா என்பதை ஒரே பார்வையில் அறியலாம்.</p></div></div>')
    else:
        type_cards = (
            f'<div class="grid3">'
            f'<div class="card"><h3>Extraordinary gazettes</h3><p><strong>{fmt(ex["total"])}</strong> notifications and orders '
            f'published outside the weekly cycle — appointments, rules, land and company notices. '
            f'{fmt(ex["live"])} links live today, the rest backed up where possible.</p></div>'
            f'<div class="card"><h3>Weekly gazettes</h3><p><strong>{fmt(gz["total"])}</strong> section-level documents '
            f'across <strong>{fmt(stats["gazette_issues_total"])}</strong> weekly issues — the routine official record '
            f'of government departments, courts and local bodies.</p></div>'
            f'<div class="card"><h3>And every link, checked</h3><p>Each document link is periodically verified '
            f'against the source site and the Wayback Machine, so you can tell at a glance '
            f'whether a document is live, archived, or lost.</p></div></div>')

    dl_desc = {
        "tngazette.db": "The complete archive in one file. Open with a free SQLite browser, or query it with Python/SQL.",
        "ExtraOrdinaryGazattes.csv": "Extraordinary gazettes as a spreadsheet. Includes subject, department and live/Wayback links.",
        "Gazattes.csv": "Weekly gazette sections as a spreadsheet, with dates, parts and links.",
        "GazatteIssues.csv": "Index of weekly issues with publication dates.",
        "catalog.jsonl.gz": "Agent-facing catalog: one row per notification with uid, notification number and live/Wayback links (gzip JSONL). See the goal-prompt builder.",
    } if lang == "en" else {
        "tngazette.db": "முழுக் காப்பகமும் ஒரே கோப்பில். இலவச SQLite உலாவியில் திறக்கவும், அல்லது Python/SQL மூலம் வினவவும்.",
        "ExtraOrdinaryGazattes.csv": "அசாதாரண அரசிதழ்கள் விரிதாளாக. தலைப்பு, துறை மற்றும் நேரடி/Wayback இணைப்புகள் உட்பட.",
        "Gazattes.csv": "வாராந்திர அரசிதழ் பிரிவுகள் விரிதாளாக, தேதிகள், பகுதிகள் மற்றும் இணைப்புகளுடன்.",
        "GazatteIssues.csv": "வெளியீட்டுத் தேதிகளுடன் வாராந்திர இதழ்களின் குறியீடு.",
        "catalog.jsonl.gz": "AI பயன்படுத்தும் பட்டியல்: ஒவ்வொரு அறிவிப்புக்கும் uid, அறிவிப்பு எண் மற்றும் இணைப்புகள் (gzip JSONL).",
    }
    dl_cards = []
    for a in artifacts:
        if a["file"] not in dl_desc:
            continue
        dl_cards.append(
            f'<div class="dlcard"><div class="fn"><a href="{esc(a["url"])}">{esc(a["file"])}</a></div>'
            f'<p class="small">{esc(a["size"])} · {esc(dl_desc[a["file"]])}</p></div>')
    downloads_html = f'<div class="dlgrid">{"".join(dl_cards)}</div>'

    data_as_of = max(ex["last_checked"] or "", gz["last_checked"] or "")[:10] or "recently"
    return {
        "__REPO_URL__": f"https://github.com/{repo}",
        "__GENERATED_DATE__": now.strftime("%Y-%m-%d"),
        "__BRANCH_BANNER__": banner,
        "__HERO_STATS__": hero,
        "__YEAR_CARDS__": year_cards,
        "__TYPE_CARDS__": type_cards,
        "__SAMPLES__": samples_html,
        "__CATEGORIES__": categories_html,
        "__DOWNLOADS__": downloads_html,
        "__DATA_AS_OF__": f"last checked {esc(data_as_of)}",
        "__YEAR_OPTIONS__": "".join(f'<option value="{y}">{y}</option>' for y in sorted(years, reverse=True)),
        "__TOTAL_ENTRIES__": fmt(tot),
        "__DISTINCT_PDFS__": fmt(ex["distinct_urls"] + gz["distinct_urls"]),
        "__YEARS_RANGE__": f"{years[0]}–{years[-1]}",
    }


def write_seo_files(out, stats, repo, now):
    """AEO/discovery files: llms.txt, llms-full.txt, robots.txt, sitemap.xml,
    humans.txt and .well-known/security.txt (RFC 9116)."""
    ex, gz = stats["extraordinary"], stats["gazettes"]
    tot = ex["total"] + gz["total"]
    distinct = ex["distinct_urls"] + gz["distinct_urls"]
    reachable = ex["reachable"] + gz["reachable"]
    wb_rows = ex["wayback"] + gz["wayback"]
    owner = repo.split("/")[0] if "/" in repo else "srikanthlogic"
    site = f"https://{owner}.github.io/TNGazette/"
    ymap_e = {r["year"]: r for r in stats["extraordinary_by_year"]}
    ymap_g = {r["year"]: r for r in stats["gazettes_by_year"]}
    year_rows = "\n".join(
        f"| {y} | {(ymap_e.get(y, {}).get('total') or 0) + (ymap_g.get(y, {}).get('total') or 0)} |"
        for y in stats["years"])

    (out / "llms.txt").write_text(f"""# TN Gazette Archiver

> A free, searchable archive of Tamil Nadu government gazettes (2008-2026), published by the Stationery and Printing Department of Tamil Nadu. {fmt(tot)} entries ({fmt(distinct)} distinct PDFs); {fmt(reachable)} reachable ({100.0*reachable/max(tot,1):.1f}%) live or via the Wayback Machine; {fmt(wb_rows)} entries backed up on the Wayback Machine. Bilingual: English and Tamil (தமிழ்).

## Pages

- [Homepage (English)]({site}): what this is, why it matters, search, browse by year, downloads
- [Homepage (Tamil / தமிழ்)]({site}ta/): same content in Tamil
- [Project dashboard]({site}dashboard.html): coverage by year, availability, automation runs, artifact checksums
- [Research prompt builder]({site}goal.html): turn any gazette question into a citable agent prompt with a complete candidate PDF list (static; catalog shards at catalog/<year>.json)
- [About]({site}about.html): what this is, how the pipeline works, and explicit limits
- [G.O. index]({site}go.html): Government Orders published in the gazette, searchable by number/department/year (data at go/index.json)
- [GitHub repository](https://github.com/{repo}): source code, workflows, issues

## Data downloads

- [SQLite database (complete archive)]({site}artifacts/tngazette.db)
- [Extraordinary gazettes CSV]({site}artifacts/ExtraOrdinaryGazattes.csv)
- [Weekly gazettes CSV]({site}artifacts/Gazattes.csv)
- [Gazette issues CSV]({site}artifacts/GazatteIssues.csv)
- [Machine-readable stats (JSON)]({site}data.json)
- [Search index JSON]({site}search-index.json)
- [Per-issuer embedding vectors (JSON)]({site}issuers.json) — one 256-dim centroid per department/part, with entry counts; document embeddings in embeddings.bin (+ embeddings-meta.json)
- [Catalog manifest (JSON)]({site}catalog/manifest.json)
- [Catalog shards (JSON, per year)]({site}catalog/<year>.json)
- [Full catalog (JSONL, gzip)]({site}artifacts/catalog.jsonl.gz)
- [G.O. index (JSON)]({site}go/index.json) and [manifest]({site}go/manifest.json)
- [Prompt template (JSON)]({site}prompts/template.json)

## Search API (client-side)

The homepage search accepts deep links: `{site}?q=land+acquisition` and `{site}?q=name+change&year=2025`. The index at search-index.json contains one record per entry with issue number, date, title/subject, department/part and the live (or Wayback) document URL.

## Goal prompts & catalog (agent-native)

The builder at {site}goal.html accepts a free-text goal (English prompts; answers may be requested in Tamil) and generates a visible research prompt plus a complete candidate list. It uses the separate catalog index — per-year shards catalog/<year>.json with manifest catalog/manifest.json, and the full corpus artifacts/catalog.jsonl.gz (one row per notification: uid, issue_date, subject, notification_no, url, wayback_url, status). Catalog rows are links + metadata only; agents must open the PDFs to read villages, survey numbers and details. search-index.json is unchanged by this feature. Deep links: {site}goal.html?g=land+acquisition+highway&from=2023&to=2023&lang=ta

## Citation

TN Gazette Archiver — https://doi.org/10.5281/zenodo.7855631 — Documents are published by the Government of Tamil Nadu; code is MIT licensed. This is an independent archive, not an official government website.
""", encoding="utf-8")

    (out / "llms-full.txt").write_text(f"""# TN Gazette Archiver — full reference

## What this is
An independent, free archive of Tamil Nadu government gazettes (2008-2026) from the Stationery and Printing Department (https://www.stationeryprinting.tn.gov.in/). It collects extraordinary notifications (12,165 entries) and weekly gazette sections (8,183 entries) — {fmt(tot)} entries in total mapping to {fmt(distinct)} distinct PDFs (many notifications share one PDF). {fmt(reachable)} entries ({100.0*reachable/max(tot,1):.1f}%) are reachable live or via the Wayback Machine; {fmt(wb_rows)} entries have a Wayback backup. Bilingual homepage: English at {site} and Tamil at {site}ta/.

## Coverage by year (total entries per year)
| Year | Entries |
|---|---|
{year_rows}

## Database schema (data/tngazette.db, SQLite)
- extraordinary(id, issue_no, issue_date, gazette_number, category, department, subject, notification_no, uid, url, url_source, http_status, last_checked, wayback_url, wayback_date, first_seen, last_seen, notes) — uid is a content hash; many rows can share one url/PDF.
- gazettes(id, issue_id, part, content, url, url_source, issue_date, year, http_status, last_checked, wayback_url, wayback_date, first_seen, last_seen, notes)
- gazette_issues(id, year, issue_no, issue_date, particulars, url)
http_status: 200 = live on source, 404 = dead at source, -1 = source unreachable at check time, NULL = unchecked. A dead row may still be reachable via wayback_url.

## Frequently asked questions
- What is this? A free independent archive of Tamil Nadu gazettes, 2008-2026.
- How many documents? {fmt(tot)} entries, {fmt(distinct)} distinct PDFs, {len(stats['years'])} years.
- How do I search? Homepage search box (by name, place, department, issue or keyword), year filter, or deep links like {site}?q=land+acquisition
- How do I download? SQLite DB and CSVs under {site}artifacts/ ; see llms.txt.
- How do I get an AI agent to research a question? Use the goal-prompt builder at {site}goal.html (deep link ?g=...&from=YYYY&to=YYYY&lang=ta), or fetch artifacts/catalog.jsonl.gz and filter it yourself. Prompts are in English; the answer language (including Tamil) is a prompt setting.
- What can the prompt builder not do? It ships links + metadata only — no PDF text. Place/survey details require opening PDFs; unreachable rows are gaps, not proof of non-publication; plain chat without browsing/code execution is lossy. See {site}goal.html and {site}about.html.
- Is it official? No — independent preservation project; documents are published by the Government of Tamil Nadu.
- How do I cite? DOI 10.5281/zenodo.7855631 (https://doi.org/10.5281/zenodo.7855631).
""", encoding="utf-8")

    (out / "robots.txt").write_text(f"""# TN Gazette Archiver — AI crawlers welcome.
User-agent: *
Allow: /
User-agent: GPTBot
Allow: /
User-agent: ChatGPT-User
Allow: /
User-agent: ClaudeBot
Allow: /
User-agent: Google-Extended
Allow: /
User-agent: PerplexityBot
Allow: /
User-agent: CCBot
Allow: /
User-agent: Applebot-Extended
Allow: /
Sitemap: {site}sitemap.xml
""", encoding="utf-8")

    lastmod = now.strftime("%Y-%m-%d")
    urls = "".join(
        f"  <url><loc>{site}{loc}</loc><lastmod>{lastmod}</lastmod></url>\n"
        for loc in ("", "ta/", "dashboard.html", "goal.html", "about.html", "go.html"))
    (out / "sitemap.xml").write_text(
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n' + urls + "</urlset>\n",
        encoding="utf-8")

    wk = out / ".well-known"
    wk.mkdir(parents=True, exist_ok=True)
    expires = (now + timedelta(days=365)).strftime("%Y-%m-%d")
    (wk / "security.txt").write_text(
        f"Contact: https://github.com/{repo}/security/advisories/new\n"
        f"Expires: {expires}T00:00:00Z\n"
        f"Canonical: {site}.well-known/security.txt\n"
        "Preferred-Languages: en, ta\n", encoding="utf-8")

    (out / "humans.txt").write_text(f"""TN Gazette Archiver
Independent archive of Tamil Nadu government gazettes (2008-2026).

Project: {site}
Repository: https://github.com/{repo}
Data source: Stationery and Printing Department, Tamil Nadu
             https://www.stationeryprinting.tn.gov.in/
Backups: Wayback Machine (web.archive.org)
License (code): MIT — https://opensource.org/licenses/MIT
Cite: https://doi.org/10.5281/zenodo.7855631
Languages: English, Tamil (தமிழ்)
Built with: Python, SQLite, HyperFrames (launch film)
""", encoding="utf-8")


def copy_org_docs(out):
    """Merge the org's docs/ static site (overview/data/archives/about/daily/
    weekly) into the built site at the same paths, so one Pages deployment
    serves both. docs/index.html becomes overview.html (root index is the
    bilingual landing). Launch-film binaries in docs/ are skipped here
    (they are repo assets linked from README, not site pages)."""
    src = ROOT / "docs"
    if not src.exists():
        return
    # about.html is superseded by the generated site/about.html (this org copy
    # predates the current pipeline); skip it so the fresh page wins.
    skip = {"launch-video.mp4", "launch-video-ta.mp4",
            "launch-video-poster.jpg", "launch-video-ta-poster.jpg", ".nojekyll",
            "about.html"}
    copied = 0
    for f in src.rglob("*"):
        if not f.is_file() or f.name in skip:
            continue
        rel = f.relative_to(src)
        dest = out / ("overview.html" if str(rel) == "index.html" else rel)
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(f, dest)
        copied += 1
    if copied:
        print(f"copied {copied} org docs pages into site (docs/ -> /, index.html -> overview.html)")


def detect_repo(explicit=None):
    if explicit:
        return explicit
    env = os.environ.get("GITHUB_REPOSITORY")
    if env:
        return env
    try:
        out = subprocess.run(["git", "remote", "get-url", "origin"], cwd=ROOT,
                             capture_output=True, text=True, timeout=10).stdout.strip()
        # git@github.com:owner/repo.git or https://github.com/owner/repo(.git)
        path = out.split("github.com")[-1].lstrip(":/").removesuffix(".git")
        if "/" in path:
            return path
    except Exception:
        pass
    return REPO_PLACEHOLDER


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out", default=str(ROOT / "_site"))
    ap.add_argument("--repo", default=None, help="owner/name (default: GITHUB_REPOSITORY or git remote)")
    ap.add_argument("--runs-json", default=None, help="GitHub API workflow-runs JSON snapshot")
    ap.add_argument("--artifacts", choices=["all", "csvs", "none"], default="all")
    ap.add_argument("--no-probe", action="store_true", help="Skip source-site HEAD probe")
    args = ap.parse_args(argv)

    global REPO_PLACEHOLDER
    repo = detect_repo(args.repo)
    REPO_PLACEHOLDER = repo
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)

    if not DB_PATH.exists():
        print(f"ERROR: database not found at {DB_PATH}", file=sys.stderr)
        return 2

    stats = db_stats(DB_PATH)
    activity = git_activity()
    runs = []
    if args.runs_json:
        try:
            runs = normalise_runs(json.loads(Path(args.runs_json).read_text()))
        except Exception as e:
            print(f"WARNING: could not parse runs JSON ({e}); continuing without it", file=sys.stderr)
    probe = (False, "probe skipped") if args.no_probe else probe_source()
    artifacts, art_bytes = artifacts_info(out, args.artifacts)

    # Separate agent catalog index (per-year shards under catalog/). Built
    # from the same DB; search-index.json below is untouched by design. The
    # gzipped full corpus only ships with artifacts (the --artifacts none
    # test build must not create the artifacts/ directory).
    catalog_manifest = None
    try:
        import build_catalog as _catalog
        catalog_manifest = _catalog.build_catalog(
            DB_PATH, out, write_jsonl=(args.artifacts != "none"))
        _gz = catalog_manifest.get("catalog_jsonl_gz")
        if _gz:
            artifacts.append({
                "file": "catalog.jsonl.gz", "size_bytes": _gz["bytes"],
                "size": human_size(_gz["bytes"]), "sha256": _gz["sha256"],
                "modified_in_git": None, "url": "artifacts/catalog.jsonl.gz",
                "kind": "JSONL (gzip) catalog",
            })
            art_bytes += _gz["bytes"]
        print(f"catalog: {catalog_manifest['totals']['entries']} entries "
              f"in {len(catalog_manifest['years'])} year shards")
    except Exception as e:  # catalog is additive; never block the site build
        print(f"WARNING: catalog build failed ({type(e).__name__}: {e})", file=sys.stderr)

    # G.O. index parsed from notification references (additive, like catalog).
    go_manifest = None
    try:
        import build_go_index as _go
        go_manifest = _go.build_go_index(DB_PATH, out)
        artifacts.append({
            "file": "go/index.json", "size_bytes": go_manifest["bytes"],
            "size": human_size(go_manifest["bytes"]),
            "sha256": go_manifest["sha256"], "modified_in_git": None,
            "url": "go/index.json", "kind": "G.O. index (JSON)",
        })
        art_bytes += go_manifest["bytes"]
        print(f"go index: {go_manifest['totals']['go_entries']} G.O.s")
    except Exception as e:
        print(f"WARNING: GO index build failed ({type(e).__name__}: {e})", file=sys.stderr)

    now = datetime.now(timezone.utc)
    branch = os.environ.get("GITHUB_REF_NAME") or ""
    if not branch:
        try:
            branch = subprocess.run(["git", "rev-parse", "--abbrev-ref", "HEAD"], cwd=ROOT,
                                    capture_output=True, text=True, timeout=10).stdout.strip()
        except Exception:
            branch = ""

    template = (ROOT / "site" / "template.html").read_text(encoding="utf-8")
    _emb_info = {}
    try:
        import embeddings as _emb
        _emb_info = _emb.build_from_db(DB_PATH, out)
        print(f"embeddings: {_emb_info.get('documents')} docs, {_emb_info.get('issuers')} issuers")
    except Exception as e:
        print(f"WARNING: embeddings build failed ({e})", file=sys.stderr)
    repl = render(stats, activity, runs, artifacts, art_bytes, repo, branch, probe, now,
                  issuer_rows=_emb_info.get("issuer_rows"))
    payload = {"generated_at": now.isoformat(), "repo": repo, "branch": branch,
               "stats": stats, "activity": activity, "runs": runs,
               "artifacts": artifacts, "source_site": {"online": probe[0], "detail": probe[1]},
               "embeddings": {k: v for k, v in _emb_info.items() if k != "issuer_rows"}}
    repl["__CHART_DATA_JSON__"] = json.dumps(payload).replace("</", "<\\/")
    page = template
    for k, v in repl.items():
        page = page.replace(k, v)
    leftovers = [t for t in repl if t in page]
    if leftovers:
        print(f"WARNING: unfilled template tokens: {leftovers}", file=sys.stderr)

    # Cache-bust CSS/JS per deploy so returning visitors never see a stale mix.
    _v = now.strftime("%Y%m%d%H%M")
    for _old, _new in [('href="assets/style.css"', f'href="assets/style.css?v={_v}"'),
                       ('src="assets/app.js"', f'src="assets/app.js?v={_v}"'),
                       ('href="../assets/style.css"', f'href="../assets/style.css?v={_v}"'),
                       ('src="../assets/landing.js"', f'src="../assets/landing.js?v={_v}"'),
                       ('src="assets/landing.js"', f'src="assets/landing.js?v={_v}"')]:
        page = page.replace(_old, _new)
    (out / "dashboard.html").write_text(page, encoding="utf-8")

    # End-user landing page at the root; repo dashboard lives at dashboard.html.
    landing = landing_data(DB_PATH)
    payload["landing"] = {"samples": landing["samples"], "departments": landing["departments"]}
    payload["dashboard_url"] = "dashboard.html"
    landing_template = (ROOT / "site" / "landing.html").read_text(encoding="utf-8")
    landing_page = landing_template
    landing_repl = render_landing(stats, landing, artifacts, repo, branch, now)
    for k, v in landing_repl.items():
        landing_page = landing_page.replace(k, v)
    landing_page = landing_page.replace('href="assets/style.css"', f'href="assets/style.css?v={_v}"').replace('src="assets/landing.js"', f'src="assets/landing.js?v={_v}"').replace('src="assets/drawer.js"', f'src="assets/drawer.js?v={_v}"')
    (out / "index.html").write_text(landing_page, encoding="utf-8")

    # Tamil landing page at /ta/ (same data, localized generated strings).
    ta_template = (ROOT / "site" / "landing.ta.html").read_text(encoding="utf-8")
    ta_page = ta_template
    for k, v in render_landing(stats, landing, artifacts, repo, branch, now, lang="ta").items():
        ta_page = ta_page.replace(k, v)
    (out / "ta").mkdir(parents=True, exist_ok=True)
    ta_page = ta_page.replace('href="../assets/style.css"', f'href="../assets/style.css?v={_v}"').replace('src="../assets/landing.js"', f'src="../assets/landing.js?v={_v}"').replace('src="../assets/drawer.js"', f'src="../assets/drawer.js?v={_v}"')
    (out / "ta" / "index.html").write_text(ta_page, encoding="utf-8")
    payload["languages"] = ["en", "ta"]
    payload["catalog"] = catalog_manifest
    payload["go_index"] = go_manifest
    (out / "search-index.json").write_text(
        json.dumps(landing["search_index"], separators=(",", ":"), ensure_ascii=False),
        encoding="utf-8")

    (out / ".nojekyll").write_text("", encoding="utf-8")  # serve as-is, no Jekyll processing
    (out / "data.json").write_text(json.dumps(payload, indent=2), encoding="utf-8")
    write_seo_files(out, stats, repo, now)
    copy_org_docs(out)

    # Goal prompt builder (static page; JS fetches catalog shards + template).
    goal_page = (ROOT / "site" / "goal.html").read_text(encoding="utf-8")
    for _old, _new in [('href="assets/style.css"', f'href="assets/style.css?v={_v}"'),
                       ('src="assets/prompt.js"', f'src="assets/prompt.js?v={_v}"'),
                       ('src="assets/goal.js"', f'src="assets/goal.js?v={_v}"'),
                       ('src="assets/drawer.js"', f'src="assets/drawer.js?v={_v}"')]:
        goal_page = goal_page.replace(_old, _new)
    (out / "goal.html").write_text(goal_page, encoding="utf-8")

    # About page (generated; supersedes the stale org copy in docs/).
    about_page = (ROOT / "site" / "about.html").read_text(encoding="utf-8")
    for k, v in landing_repl.items():
        about_page = about_page.replace(k, v)
    about_page = about_page.replace('href="assets/style.css"', f'href="assets/style.css?v={_v}"')
    (out / "about.html").write_text(about_page, encoding="utf-8")

    # G.O. index search page (static; JS fetches go/index.json lazily).
    go_page = (ROOT / "site" / "go.html").read_text(encoding="utf-8")
    go_page = go_page.replace('href="assets/style.css"', f'href="assets/style.css?v={_v}"')
    go_page = go_page.replace('src="assets/go.js"', f'src="assets/go.js?v={_v}"')
    (out / "go.html").write_text(go_page, encoding="utf-8")

    assets = out / "assets"
    assets.mkdir(exist_ok=True)
    for name in ("style.css", "app.js", "landing.js", "prompt.js", "goal.js", "drawer.js", "go.js"):
        shutil.copy2(ROOT / "site" / "assets" / name, assets / name)
    prompts_dir = out / "prompts"
    prompts_dir.mkdir(exist_ok=True)
    shutil.copy2(ROOT / "site" / "prompts" / "template.json",
                 prompts_dir / "template.json")
    print(f"Built {out}/index.html (landing) + dashboard.html  (repo={repo}, branch={branch or '?'}, "
          f"runs={len(runs)}, artifacts={len(artifacts)} copied={args.artifacts}, "
          f"search={len(landing['search_index'])})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
