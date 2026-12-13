/* Goal-prompt builder for the TN Gazette archive (pure functions, no DOM).
 *
 * The research prompt is assembled in the browser from site/prompts/template.json
 * plus a candidate shortlist taken from the separate catalog index
 * (catalog/<year>.json). search-index.json is never touched here.
 *
 * Retrieval model (validated experimentally): metadata subjects are generic
 * ("Acquisition of Lands"), so keyword-ranking the whole archive misses the
 * right PDFs. Instead, when the goal names a recognisable class (acquisition,
 * tender, appointment, ...) we take the COMPLETE class scope for the chosen
 * years and let the agent read the PDFs. Keyword matching is only a fallback
 * for goals that name no known class.
 *
 * Usable in the browser (window.GazettePrompt) and in Node (module.exports)
 * so the same code is exercised by tests/test_prompt.py.
 */
(function (global) {
  'use strict';

  var STOPWORDS = new Set(('i me my we our you your he she it its they them their ' +
    'is are was were be been being am do does did have has had will would can could should may might and or which what when where who whom whose why how ' +
    'a an the of for to in on at by with from as into about near related regarding concerning ' +
    'find get tell show list give please want need looking look search check if any all around ' +
    'own owns nearby').split(/\s+/));

  /* Tamil stems -> English equivalents (metadata is in English). Substring
     matching, as in landing.js, so suffixed forms still match. */
  var TA_EXPANSIONS = {
    'நிலம்': ['land'], 'கையகப்படுத்தல்': ['acquisition'],
    'பெயர்': ['name'], 'மாற்றம்': ['change'],
    'அறிவிப்பு': ['notification'], 'அரசாணை': ['government', 'order'],
    'நீதிமன்ற': ['court'], 'சாலை': ['road'], 'பாலம்': ['bridge'],
    'நியமனம்': ['appointment'], 'தேர்தல்': ['election'],
    'சட்டம்': ['act', 'law'], 'விதி': ['rule'],
    'nilam': ['land'], 'peyar': ['name'], 'kayagapaduthal': ['acquisition']
  };

  /* Recognisable goal classes. Eval (scripts/eval_prompts.py) showed AND-ing
     classes loses recall: subjects are generic/inconsistent (Attur bypass
     rows say only "Acquisition of Lands"), so scope is the UNION of matched
     classes and ranking (for truncation) rewards rows matching more classes. */
  var CLASSES = [
    { id: 'name-change', label: 'name-change',
      goal: function (g) { return /\bname\b/i.test(g) && /\bchang/i.test(g) || /பெயர்/.test(g); },
      row: function (h) { return /\bname\b/.test(h) && /\bchang/.test(h); } },
    { id: 'acquisition', label: 'land acquisition',
      goal: function (g) { return /\bacqui/i.test(g) || /கையகப்படுத்த/.test(g); },
      row: function (h) { return /\bacqui/.test(h); } },
    { id: 'highway', label: 'highway / bypass',
      goal: function (g) { return /\bhighway|expressway|byepass|bye-pass|\bbypass\b/i.test(g) || /சாலை/.test(g); },
      row: function (h) { return /highway|expressway|bypass|bye-pass/.test(h); } },
    { id: 'tender', label: 'tenders',
      goal: function (g) { return /\btender/.test(g.toLowerCase()); },
      row: function (h) { return /\btender/.test(h); } },
    { id: 'appointment', label: 'appointments & transfers',
      goal: function (g) { return /appoint|transfer|posting|promotion/i.test(g); },
      row: function (h) { return /appoint|transfer|posting|promotion/.test(h); } },
    { id: 'court', label: 'court notifications',
      goal: function (g) { return /\bcourt|tribunal/i.test(g) || /நீதிமன்ற/.test(g); },
      row: function (h) { return /court|tribunal/.test(h); } },
    { id: 'election', label: 'election notifications',
      goal: function (g) { return /election|electoral/i.test(g) || /தேர்தல்/.test(g); },
      row: function (h) { return /election/.test(h); } },
    { id: 'bills', label: 'Tamil Nadu Bills',
      goal: function (g) { return /\bbills?\b/i.test(g); },
      row: function (h) { return /\bbills?\b/.test(h); } },
    { id: 'acts', label: 'Acts & Ordinances',
      goal: function (g) { return /\bacts?\b|\border?dinance/i.test(g) || /சட்டம்/.test(g); },
      row: function (h) { return /\bacts?\b|ordinance/.test(h); } },
    { id: 'government-order', label: 'government orders',
      goal: function (g) { return /\bG\.?O\.?\b/i.test(g) || /government order/i.test(g); },
      row: function (h) { return /g\.o\./.test(h); } },
    { id: 'rules', label: 'statutory rules & regulations',
      goal: function (g) { return /\brules?\b|regulation/i.test(g); },
      row: function (h) { return /rule|regulation/.test(h); } }
  ];

  function rowHaystack(r) {
    return [r.subject, r.department, r.category, r.notification_no,
            r.gazette_number].join(' ').toLowerCase();
  }

  function detectClasses(goal) {
    return CLASSES.filter(function (c) { return c.goal(goal || ''); })
      .map(function (c) { return c.id; });
  }

  function expansionsFor(token) {
    var out = [];
    var low = (token || '').toLowerCase();
    Object.keys(TA_EXPANSIONS).forEach(function (stem) {
      if (low.indexOf(stem.toLowerCase()) !== -1) out = out.concat(TA_EXPANSIONS[stem]);
    });
    return out;
  }

  function extractTerms(goal) {
    var seen = {}, terms = [];
    (String(goal || '').toLowerCase().match(/[a-z0-9]+/g) || []).forEach(function (t) {
      if (t.length < 3 || STOPWORDS.has(t) || seen[t]) return;
      seen[t] = 1; terms.push(t);
    });
    String(goal || '').split(/\s+/).forEach(function (tok) {
      expansionsFor(tok).forEach(function (t) {
        if (!seen[t]) { seen[t] = 1; terms.push(t); }
      });
    });
    return terms;
  }

  function queryGroups(goal) {
    return String(goal || '').split(/\s+/).filter(Boolean).map(function (tok) {
      var alts = [tok.toLowerCase().replace(/^[^\w]+|[^\w]+$/g, '')]
        .concat(expansionsFor(tok));
      return Array.from(new Set(alts.filter(Boolean)));
    }).filter(function (g) { return g.length; });
  }

  function cmpRows(a, b) {
    var d = String(a.issue_date || '').localeCompare(String(b.issue_date || ''));
    if (d) return d;
    d = String(a.url || a.wayback_url || '').localeCompare(String(b.url || b.wayback_url || ''));
    if (d) return d;
    return String(a.notification_no || '').localeCompare(String(b.notification_no || ''));
  }

  function pdfKey(r) { return r.url || r.wayback_url || ''; }

  /* opts: {mode:'agentic'|'chat', maxPdfs} */
  function matchRows(rows, goal, opts) {
    opts = opts || {};
    var mode = opts.mode === 'chat' ? 'chat' : 'agentic';
    var maxPdfs = opts.maxPdfs || (mode === 'chat' ? 10 : 200);
    var classes = detectClasses(goal);
    var terms = extractTerms(goal);
    var matched, method;
    if (classes.length) {
      var preds = CLASSES.filter(function (c) { return classes.indexOf(c.id) !== -1; });
      matched = (rows || []).filter(function (r) {
        var h = rowHaystack(r);
        return preds.some(function (c) { return c.row(h); });
      });
      method = 'class-scope';
    } else {
      /* Keyword fallback, df-filtered: tokens present in >25% of rows
         (tamil/nadu/gazette/2023/...) carry no signal and explode the scope
         (eval: 869 PDFs for the custodial-compensation goal). Drop them,
         keeping at least the rarest group. */
      var allGroups = queryGroups(goal);
      var rowsArr = rows || [];
      var dfOf = function (g) {
        return rowsArr.filter(function (r) {
          var h = rowHaystack(r);
          return g.some(function (w) { return h.indexOf(w) !== -1; });
        }).length;
      };
      var groups = allGroups.filter(function (g) { return dfOf(g) <= Math.max(1, rowsArr.length * 0.25); });
      if (!groups.length && allGroups.length) {
        var best = allGroups[0], bestDf = Infinity;
        allGroups.forEach(function (g) { var d = dfOf(g); if (d < bestDf) { bestDf = d; best = g; } });
        groups = [best];
      }
      var scored = rowsArr.map(function (r) {
        var h = rowHaystack(r);
        var hits = groups.filter(function (g) {
          return g.some(function (w) { return h.indexOf(w) !== -1; });
        }).length;
        return { r: r, hits: hits };
      }).filter(function (s) { return s.hits > 0; });
      var allGroups = groups.length > 0;
      var strict = scored.filter(function (s) { return s.hits === groups.length; });
      if (allGroups && strict.length) { matched = strict.map(function (s) { return s.r; }); method = 'keyword'; }
      else { scored.sort(function (a, b) { return b.hits - a.hits || cmpRows(a.r, b.r); }); matched = scored.map(function (s) { return s.r; }); method = 'keyword-relaxed'; }
    }
    matched = matched.slice().sort(cmpRows);
    var reachable = matched.filter(function (r) { return r.reachable; });
    var unreachable = matched.filter(function (r) { return !r.reachable; });
    var pdfs = [], seenPdf = {};
    reachable.forEach(function (r) {
      var k = pdfKey(r);
      if (k && !seenPdf[k]) { seenPdf[k] = 1; pdfs.push(k); }
    });
    var truncated = pdfs.length > maxPdfs;
    var allowed = null;
    if (truncated) {
      /* Keep the most promising PDFs, not the earliest: score each PDF by
         matched-class count (x5) + goal-term hits across its rows, density
         (notifications per PDF) breaks ties, then URL. Eval showed dense
         PDFs (many notifications) are far likelier to contain the target. */
      var scoreByPdf = {}, countByPdf = {};
      var classPreds = CLASSES.filter(function (c) { return classes.indexOf(c.id) !== -1; });
      reachable.forEach(function (r) {
        var h = rowHaystack(r), hits = 0;
        terms.forEach(function (t) { if (h.indexOf(t) !== -1) hits++; });
        var cm = classPreds.filter(function (c) { return c.row(h); }).length;
        var k = pdfKey(r);
        scoreByPdf[k] = (scoreByPdf[k] || 0) + hits + cm * 5;
        countByPdf[k] = (countByPdf[k] || 0) + 1;
      });
      var ranked = pdfs.slice().sort(function (a, b) {
        return (scoreByPdf[b] - scoreByPdf[a]) ||
               (countByPdf[b] - countByPdf[a]) || (a < b ? -1 : 1);
      });
      allowed = new Set(ranked.slice(0, maxPdfs));
    }
    var promptRows = allowed ? reachable.filter(function (r) { return allowed.has(pdfKey(r)); }) : reachable;
    var unreachablePdfs = new Set(unreachable.map(pdfKey).filter(Boolean)).size;
    return {
      method: method, classes: classes, terms: terms, mode: mode,
      candidates: promptRows, unreachable: unreachable,
      stats: {
        matched: matched.length, reachableNotifications: reachable.length, pdfsMatched: pdfs.length,
        pdfsInPrompt: allowed ? maxPdfs : pdfs.length,
        truncated: truncated,
        droppedPdfs: truncated ? pdfs.length - maxPdfs : 0,
        unreachable: unreachable.length, unreachablePdfs: unreachablePdfs,
        reachablePdfs: pdfs.length
      }
    };
  }

  function escCell(s) {
    return String(s == null ? '' : s).replace(/\|/g, '/').replace(/\s+/g, ' ').trim();
  }

  function shortSubject(s) {
    s = escCell(s);
    return s.length > 160 ? s.slice(0, 157) + '...' : s;
  }

  function candidatesMarkdown(rows) {
    var groups = [], byKey = {};
    (rows || []).forEach(function (r) {
      var k = pdfKey(r);
      if (!byKey[k]) { byKey[k] = { url: r.url || '', wayback: r.wayback_url || '', rows: [] }; groups.push(byKey[k]); }
      byKey[k].rows.push(r);
    });
    return groups.map(function (g, i) {
      var head = '### PDF ' + (i + 1) + ' — ' + (g.url || g.wayback) +
        ' (' + g.rows.length + ' notification' + (g.rows.length === 1 ? '' : 's') + ')';
      if (g.url && g.wayback) head += '\nWayback: ' + g.wayback;
      var lines = [head, '',
        '| Notification | Date | Issue | Subject |',
        '|---|---|---|---|'];
      g.rows.forEach(function (r) {
        lines.push('| ' + escCell(r.notification_no) + ' | ' + escCell(r.issue_date) +
          ' | ' + escCell(r.issue_no) + ' | ' + shortSubject(r.subject) + ' |');
      });
      return lines.join('\n');
    }).join('\n\n');
  }

  function unreachableMarkdown(rows) {
    if (!rows || !rows.length) return '(none in this scope)';
    var seen = {}, items = [];
    rows.forEach(function (r) {
      var k = pdfKey(r) || (r.issue_date + '/' + r.issue_no);
      if (seen[k]) return; seen[k] = 1;
      items.push('- ' + (r.issue_date || '') + ' · issue ' + (r.issue_no == null ? '' : r.issue_no) +
        ' · ' + (pdfKey(r) || 'no URL in catalogue'));
    });
    return items.join('\n');
  }

  function fill(text, values) {
    var out = String(text);
    Object.keys(values).forEach(function (k) {
      out = out.split('{{' + k + '}}').join(values[k] == null ? '' : String(values[k]));
    });
    return out;
  }

  function scopeDescription(match, yearsLabel) {
    var s = match.stats;
    var what = match.method === 'class-scope'
      ? 'complete ' + match.classes.join(' or ') + ' scope (any matched class; subjects are unreliable, so recall beats precision)'
      : 'keyword shortlist (' + match.method + '; terms: ' + (match.terms.join(', ') || 'none') + ')';
    var text = what + ', ' + yearsLabel + ': ' + s.matched + ' notifications matched (' +
      (s.reachableNotifications != null ? s.reachableNotifications : s.matched) + ' reachable in ' +
      s.pdfsMatched + ' PDFs; ' + s.unreachablePdfs + ' PDF(s) unreachable at catalogue time and excluded).';
    if (s.truncated) {
      text += ' Prompt includes the ' + s.pdfsInPrompt + ' highest-ranked PDFs by goal-term match in metadata (' + s.droppedPdfs +
        ' more omitted — narrow the years to see them).';
    }
    if (match.mode === 'chat') text += ' Chat mode: at most ' + s.pdfsInPrompt + ' PDFs — details may be incomplete.';
    return text;
  }

  function buildPrompt(template, ctx) {
    var sec = template.sections;
    /* Target shapes: 'harness' (Claude Code/Codex/Hermes: SKILL.md + fetch
       script), 'chat' (no shell: no bash block), 'generic' (any agent with
       tools). Legacy callers pass only ctx.match.mode. */
    var target = ctx.target ||
      (ctx.match && ctx.match.mode === 'chat' ? 'chat' : 'generic');
    if (target !== 'harness' && target !== 'chat') target = 'generic';
    var goalLine = String(ctx.goal || '').replace(/\s+/g, ' ').trim().slice(0, 160);
    var values = {
      GOAL: ctx.goal || '',
      GOAL_LINE: goalLine,
      SLUG: ctx.slug || slugify(ctx.goal),
      SCOPE: scopeDescription(ctx.match, ctx.yearsLabel || ''),
      SNAPSHOT: ctx.snapshot || '',
      CATALOG_URL: ctx.catalogUrl || '',
      CANDIDATES: candidatesMarkdown(ctx.match.candidates),
      CANDIDATES_SUMMARY: ctx.match.candidates.length + ' notifications in ' +
        ctx.match.stats.pdfsInPrompt + ' PDFs — rows in candidates.jsonl, links in candidates.tsv.',
      UNREACHABLE: unreachableMarkdown(ctx.match.unreachable)
    };
    var modeKey = target === 'chat' ? 'chat' : (target === 'harness' ? 'harness' : 'agentic');
    var parts = [];
    if (target === 'harness' && sec.harness_header) parts.push(fill(sec.harness_header, values));
    parts.push(
      sec.role,
      fill(sec.goal, values),
      fill(sec.scope, values),
      (sec.mode && sec.mode[modeKey]) || '',
      sec.data_note,
      sec.procedure
    );
    if (target === 'chat') {
      if (sec.chat_note) parts.push(sec.chat_note);
    } else {
      if (sec.prefilter_note) parts.push(fill(sec.prefilter_note, values));
      if (target === 'harness') {
        if (sec.harness_workspace) parts.push(sec.harness_workspace);
        if (sec.harness_script) parts.push(sec.harness_script);
      } else {
        parts.push(sec.run_block);
      }
    }
    /* Large shell-target scopes reference the sidecar files instead of
       inlining hundreds of table rows (prompt size is the dominant token
       cost; chat keeps inline links because it has no files). */
    if (target !== 'chat' && ctx.match.stats && ctx.match.stats.pdfsInPrompt > 50 && sec.candidates_file) {
      parts.push(fill(sec.candidates_file, values));
    } else {
      parts.push(fill(sec.candidates_intro, values));
    }
    if (ctx.match.unreachable.length) parts.push(fill(sec.unreachable_intro, values));
    parts.push(fill(sec.fallback, values), sec.rules,
      (sec.language && sec.language[ctx.language === 'ta' ? 'ta' : 'en']) || '');
    return parts.filter(function (p) { return p && String(p).trim(); }).join('\n\n') + '\n';
  }

  function csvCell(v) {
    var s = String(v == null ? '' : v);
    return /[",\n]/.test(s) ? '"' + s.replace(/"/g, '""') + '"' : s;
  }

  function candidatesToCsv(rows) {
    var cols = ['uid', 'issue_date', 'issue_no', 'notification_no', 'department',
                'subject', 'url', 'wayback_url', 'status'];
    var lines = [cols.join(',')];
    (rows || []).forEach(function (r) {
      lines.push(cols.map(function (c) { return csvCell(r[c]); }).join(','));
    });
    return lines.join('\n') + '\n';
  }

  function candidatesToJsonl(rows) {
    var cols = ['uid', 'issue_date', 'issue_no', 'gazette_number', 'category',
                'department', 'subject', 'notification_no', 'url',
                'wayback_url', 'status', 'reachable'];
    return (rows || []).map(function (r) {
      var o = {};
      cols.forEach(function (c) { o[c] = r[c] == null ? '' : r[c]; });
      return JSON.stringify(o);
    }).join('\n') + ((rows && rows.length) ? '\n' : '');
  }

  function candidatesToTsv(rows) {
    var seen = {}, lines = [];
    (rows || []).forEach(function (r) {
      var k = pdfKey(r);
      if (!k || seen[k]) return; seen[k] = 1;
      lines.push((r.url || '') + '\t' + (r.wayback_url || ''));
    });
    return lines.join('\n') + (lines.length ? '\n' : '');
  }

  function slugify(text) {
    var s = String(text || '').toLowerCase().replace(/[^a-z0-9]+/g, '-')
      .replace(/^-+|-+$/g, '').slice(0, 60);
    return s || 'gazette-research';
  }

  var api = {
    CLASSES: CLASSES, STOPWORDS: STOPWORDS,
    detectClasses: detectClasses, extractTerms: extractTerms,
    queryGroups: queryGroups, matchRows: matchRows,
    candidatesMarkdown: candidatesMarkdown, buildPrompt: buildPrompt,
    candidatesToCsv: candidatesToCsv, candidatesToTsv: candidatesToTsv,
    candidatesToJsonl: candidatesToJsonl,
    scopeDescription: scopeDescription, slugify: slugify
  };
  global.GazettePrompt = api;
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
})(typeof globalThis !== 'undefined' ? globalThis : this);
