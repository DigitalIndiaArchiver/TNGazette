#!/usr/bin/env python3
"""Evaluate the goal-prompt builder against ground-truth goals.

Measures, per goal: matched scope (notifications/PDFs), truncation,
recall of known-relevant notifications inside the generated prompt
(agentic cap and chat cap), and prompt size per target shape
(harness/generic/chat). Ground truth for the place-specific goals was
verified by reading the actual gazette PDFs (see
tests/fixtures/expected.json and the Attur entries in the same texts);
category goals are derived from the DB with independent SQL.

Run: python scripts/eval_prompts.py [--db data/tngazette.db]
Requires node (prompt.js is the implementation under test).
"""
import argparse
import json
import sqlite3
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PROMPT_JS = ROOT / "site" / "assets" / "prompt.js"
TEMPLATE = ROOT / "site" / "prompts" / "template.json"

RUNNER = r"""
const P = require(process.argv[2]);
const template = JSON.parse(require('fs').readFileSync(process.argv[3], 'utf8'));
const rows = JSON.parse(require('fs').readFileSync(process.argv[4], 'utf8'));
const goals = JSON.parse(require('fs').readFileSync(process.argv[5], 'utf8'));
function norm(s) { return String(s || '').replace(/\s+/g, ''); }
const out = goals.map(g => {
  const inYears = rows.filter(r => r.issue_date >= g.from && r.issue_date <= g.to + '-12-31');
  const ag = P.matchRows(inYears, g.goal, {mode:'agentic'});
  const ch = P.matchRows(inYears, g.goal, {mode:'chat'});
  const base = {goal: g.goal, yearsLabel: g.from + '-' + g.to,
    snapshot:'2026-12-13 · catalog schema v1 · prompt v' + template.prompt_version,
    catalogUrl:'https://example.invalid/artifacts/catalog.jsonl.gz', slug:P.slugify(g.goal)};
  const mk = (m, target) => P.buildPrompt(template, Object.assign({}, base, {match:m, target:target, language:'en'}));
  const cand = m => m.candidates.map(r => norm(r.notification_no));
  const scopeOf = m => cand(m).concat(m.unreachable.map(r => norm(r.notification_no)));
  const has = (list, n) => list.some(c => c.indexOf(norm(n)) !== -1);
  const rel = g.relevant || [];
  return {
    id: g.id, method: ag.method, classes: ag.classes,
    matched: ag.stats.matched, pdfs: ag.stats.pdfsMatched,
    unreachablePdfs: ag.stats.unreachablePdfs, truncated: ag.stats.truncated,
    recallAgentic: rel.length ? rel.filter(n => has(cand(ag), n)).length / rel.length : null,
    scopeRecallAgentic: rel.length ? rel.filter(n => has(scopeOf(ag), n)).length / rel.length : null,
    recallChat: rel.length ? rel.filter(n => has(cand(ch), n)).length / rel.length : null,
    charsHarness: mk(ag, 'harness').length,
    charsGeneric: mk(ag, 'generic').length,
    charsChat: mk(ch, 'chat').length
  };
});
console.log(JSON.stringify(out));
"""


def load_rows(db):
    conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    rows = []
    for r in conn.execute("""
        SELECT uid, issue_date, issue_no, gazette_number, category, department,
               subject, notification_no, url, wayback_url, http_status
        FROM extraordinary ORDER BY issue_date"""):
        wb = r["wayback_url"] or ""
        reachable = r["http_status"] == 200 or bool(wb)
        rows.append({**dict(r), "type": "extraordinary", "reachable": reachable,
                     "status": "live" if r["http_status"] == 200 else ("archived" if wb else "dead")})
    conn.close()
    return rows


def gt_notifications(db, where, *args):
    conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    vals = [r[0] for r in conn.execute(
        f"SELECT notification_no FROM extraordinary WHERE {where}", args)]
    conn.close()
    return vals


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--db", default=str(ROOT / "data" / "tngazette.db"))
    args = ap.parse_args(argv)
    db = Path(args.db)
    if not db.exists():
        print(f"ERROR: database not found at {db}", file=sys.stderr)
        return 2
    rows = load_rows(db)
    dindigul_goal = ("I own land near Dindigul town. Is the government acquiring land "
                    "for the Dindigul bypass road? Which villages and survey numbers "
                    "are affected, and what are the notification numbers?")
    goals = [
        {"id": "dindigul-2023", "goal": dindigul_goal, "from": "2023", "to": "2023",
         "relevant": ["VI(1)/172(a-5)/2023", "VI(1)/172(b-7)/2023", "VI(1)/254(a-6)/2023"]},
        {"id": "attur-2023", "goal": "Is land being acquired for the Attur bypass road in Salem district? Which villages and survey numbers are affected?",
         "from": "2023", "to": "2023",
         "relevant": ["VI(1)/172(a-6)/2023", "VI(1)/172(a-7)/2023", "VI(1)/172(b-3)/2023"]},
        {"id": "dindigul-allyears", "goal": dindigul_goal, "from": "2008", "to": "2026",
         "relevant": ["VI(1)/172(a-5)/2023", "VI(1)/172(b-7)/2023", "VI(1)/254(a-6)/2023"]},
        {"id": "tamil-acq-2023", "goal": "சாலைக்காக நிலம் கையகப்படுத்தல் அறிவிப்புகள்",
         "from": "2023", "to": "2023",
         "relevant": gt_notifications(db, "subject LIKE '%ACQUISITION%' AND subject LIKE '%HIGHWAY%' AND issue_date LIKE '2023%'")},
        {"id": "tender-2024", "goal": "List tender notifications issued in 2024",
         "from": "2024", "to": "2024",
         "relevant": gt_notifications(db, "subject LIKE '%TENDER%' AND issue_date LIKE '2024%'")},
        {"id": "namechange-2023+", "goal": "Find change of name notifications since 2023",
         "from": "2023", "to": "2026",
         "relevant": gt_notifications(db, "lower(subject) LIKE '%change of name%' AND issue_date >= '2023-01-01'")},
        {"id": "dindigul-2019-neg", "goal": dindigul_goal, "from": "2019", "to": "2019",
         "relevant": []},
        {"id": "ratecard-2023", "goal": "Find Tamil Nadu gazette notification 71 Ex II 2 2023 about compensation to victims of custodial death, torture or rape by police. What compensation was payable before and after this order? Is this gazette still available online?",
         "from": "2023", "to": "2023",
         "relevant": ["II(2)/PUB/174(a)/2023"]},
    ]
    with open("/tmp/eval_rows.json", "w") as f:
        json.dump(rows, f)
    with open("/tmp/eval_goals.json", "w") as f:
        json.dump(goals, f)
    with open("/tmp/eval_runner.js", "w") as f:
        f.write(RUNNER)
    proc = subprocess.run(
        ["node", "/tmp/eval_runner.js", str(PROMPT_JS), str(TEMPLATE),
         "/tmp/eval_rows.json", "/tmp/eval_goals.json"],
        capture_output=True, text=True, timeout=120)
    if proc.returncode != 0:
        print(proc.stderr, file=sys.stderr)
        return 1
    results = json.loads(proc.stdout)
    hdr = f"{'goal':18s} {'method':16s} {'matched':>8s} {'pdfs':>5s} {'unreach':>7s} {'recAg':>6s} {'scopeR':>7s} {'recChat':>8s} {'charsH':>8s} {'charsG':>8s} {'charsC':>8s}"
    print(hdr)
    print("-" * len(hdr))
    for r in results:
        def fmt(v):
            return "-" if v is None else f"{v:.2f}"
        print(f"{r['id']:18s} {r['method']:16s} {r['matched']:8d} {r['pdfs']:5d} "
              f"{r['unreachablePdfs']:7d} {fmt(r['recallAgentic']):>6s} {fmt(r['scopeRecallAgentic']):>7s} {fmt(r['recallChat']):>8s} "
              f"{r['charsHarness']:8d} {r['charsGeneric']:8d} {r['charsChat']:8d}  classes={'+'.join(r['classes']) or '-'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
