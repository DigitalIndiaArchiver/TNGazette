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
              SUM(http_status = 200) AS live,
              SUM(http_status = 404) AS dead404,
              SUM(http_status IS NULL) AS unchecked,
              SUM(http_status NOT IN (200, 404) AND http_status IS NOT NULL) AS other,
              SUM(wayback_url IS NOT NULL AND wayback_url != '') AS wayback,
              SUM(http_status = 200 OR (wayback_url IS NOT NULL AND wayback_url != '')) AS reachable
            FROM {table} GROUP BY year ORDER BY year"""
        return [dict(r) for r in conn.execute(q)]

    extra_y = by_year("extraordinary", "CAST(substr(issue_date,1,4) AS INTEGER)")
    gaz_y = by_year("gazettes", "year")

    def totals(table):
        r = conn.execute(f"""
            SELECT COUNT(*) total,
              SUM(http_status = 200) live,
              SUM(http_status = 404) dead404,
              SUM(http_status IS NULL) unchecked,
              SUM(http_status NOT IN (200,404) AND http_status IS NOT NULL) other,
              SUM(wayback_url IS NOT NULL AND wayback_url != '') wayback,
              SUM(http_status = 200 OR (wayback_url IS NOT NULL AND wayback_url != '')) reachable,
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
                   url, wayback_url, http_status FROM extraordinary"""):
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
            FROM gazettes g LEFT JOIN gazette_issues gi ON g.issue_id = gi.id"""):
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


def render(stats, activity, runs, artifacts, art_bytes, repo, branch, probe, now):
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
    kpi_cards = "".join(
        f'<div class="kpi {"red" if sub == "red" else ""}"><div class="n">{esc(n)}</div>'
        f'<div class="l">{esc(label)}</div>' + (f'<div class="small">{esc(sub)}</div>' if sub and sub != "red" else "") + "</div>"
        for label, n, sub in kpis)

    banner = ""
    if branch and branch != "main":
        banner = (f'<p class="banner">Preview build from branch <code>{esc(branch)}</code>. '
                  'Scheduled automation and this site’s production deployment run from <code>main</code>.</p>')

    _checked = [v for v in (ex["last_checked"], gz["last_checked"]) if v]
    data_as_of = max(_checked) if _checked else "—"
    generated = now.strftime("%Y-%m-%d %H:%M UTC")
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
        "__ARTIFACTS_TABLE__": artifacts_html, "__WORKFLOWS__": workflows_html,
    }


def render_landing(stats, landing, artifacts, repo, branch, now):
    """End-user homepage: what this is, why it matters, browse + download."""
    import base64 as _b64
    ex, gz = stats["extraordinary"], stats["gazettes"]
    tot = ex["total"] + gz["total"]
    reachable = ex["reachable"] + gz["reachable"]
    years = stats["years"]
    ymap_e = {r["year"]: r for r in stats["extraordinary_by_year"]}
    ymap_g = {r["year"]: r for r in stats["gazettes_by_year"]}

    hero = (f'<div class="herostats">'
            f'<div><strong>{fmt(tot)}</strong> archive entries</div>'
            f'<div><strong>{years[0]}–{years[-1]}</strong> · {len(years)} years</div>'
            f'<div><strong>{fmt(reachable)}</strong> reachable ({100.0*reachable/max(tot,1):.1f}%)</div>'
            f'<div><strong>{fmt(ex["wayback"] + gz["wayback"])}</strong> entries backed up on Wayback</div>'
            f'<div><strong>{fmt(ex["distinct_urls"] + gz["distinct_urls"])}</strong> distinct PDFs (many notifications share one)</div></div>')

    banner = ""
    if branch and branch != "main":
        banner = (f'<p class="banner">Preview build from branch <code>{esc(branch)}</code> of the archive site.</p>')

    ycards = []
    for y in years:
        e = ymap_e.get(y, {}); g = ymap_g.get(y, {})
        b64 = _b64.b64encode(str(y).encode()).decode()
        ycards.append(
            f'<div class="yearcard"><div class="y">{y}</div>'
            f'<div class="small">{fmt((e.get("total") or 0) + (g.get("total") or 0))} entries</div>'
            f'<a href="https://www.stationeryprinting.tn.gov.in/extra_ordinary_lists.php?id={b64}" '
            f'target="_blank" rel="noopener">Extraordinary listings ↗</a>'
            f'<a href="https://www.stationeryprinting.tn.gov.in/Gazette_Publications_2008.php?id={b64}" '
            f'target="_blank" rel="noopener">Weekly gazettes ↗</a></div>')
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
    categories_html = f'<ul class="search-results">{dept_items}</ul>'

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
    }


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

    now = datetime.now(timezone.utc)
    branch = os.environ.get("GITHUB_REF_NAME") or ""
    if not branch:
        try:
            branch = subprocess.run(["git", "rev-parse", "--abbrev-ref", "HEAD"], cwd=ROOT,
                                    capture_output=True, text=True, timeout=10).stdout.strip()
        except Exception:
            branch = ""

    template = (ROOT / "site" / "template.html").read_text(encoding="utf-8")
    repl = render(stats, activity, runs, artifacts, art_bytes, repo, branch, probe, now)
    payload = {"generated_at": now.isoformat(), "repo": repo, "branch": branch,
               "stats": stats, "activity": activity, "runs": runs,
               "artifacts": artifacts, "source_site": {"online": probe[0], "detail": probe[1]}}
    repl["__CHART_DATA_JSON__"] = json.dumps(payload).replace("</", "<\\/")
    page = template
    for k, v in repl.items():
        page = page.replace(k, v)
    leftovers = [t for t in repl if t in page]
    if leftovers:
        print(f"WARNING: unfilled template tokens: {leftovers}", file=sys.stderr)

    (out / "dashboard.html").write_text(page, encoding="utf-8")

    # End-user landing page at the root; repo dashboard lives at dashboard.html.
    landing = landing_data(DB_PATH)
    payload["landing"] = {"samples": landing["samples"], "departments": landing["departments"]}
    payload["dashboard_url"] = "dashboard.html"
    landing_template = (ROOT / "site" / "landing.html").read_text(encoding="utf-8")
    landing_page = landing_template
    for k, v in render_landing(stats, landing, artifacts, repo, branch, now).items():
        landing_page = landing_page.replace(k, v)
    (out / "index.html").write_text(landing_page, encoding="utf-8")
    (out / "search-index.json").write_text(
        json.dumps(landing["search_index"], separators=(",", ":"), ensure_ascii=False),
        encoding="utf-8")

    (out / ".nojekyll").write_text("", encoding="utf-8")  # serve as-is, no Jekyll processing
    (out / "data.json").write_text(json.dumps(payload, indent=2), encoding="utf-8")
    assets = out / "assets"
    assets.mkdir(exist_ok=True)
    for name in ("style.css", "app.js", "landing.js"):
        shutil.copy2(ROOT / "site" / "assets" / name, assets / name)
    print(f"Built {out}/index.html (landing) + dashboard.html  (repo={repo}, branch={branch or '?'}, "
          f"runs={len(runs)}, artifacts={len(artifacts)} copied={args.artifacts}, "
          f"search={len(landing['search_index'])})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
