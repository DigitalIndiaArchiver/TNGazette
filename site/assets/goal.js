/* Goal page wiring: load manifest + template + year shards, rebuild prompt.
 * All computation is client-side over the static catalog index. */
(function () {
  'use strict';
  var P = window.GazettePrompt;
  if (!P) return;
  var BASE = new URL('.', window.location.href).href;
  var els = {
    goal: document.getElementById('goal'),
    from: document.getElementById('year-from'),
    to: document.getElementById('year-to'),
    mode: document.getElementById('mode'),
    lang: document.getElementById('lang'),
    out: document.getElementById('prompt-out'),
    status: document.getElementById('scope-status'),
    preview: document.getElementById('preview'),
    ver: document.getElementById('prompt-version'),
    snap: document.getElementById('snapshot'),
    chatgpt: document.getElementById('link-chatgpt'),
    claude: document.getElementById('link-claude'),
    statN: document.getElementById('stat-notifications'),
    statP: document.getElementById('stat-pdfs'),
    statU: document.getElementById('stat-unreachable'),
    statY: document.getElementById('stat-years'),
    chars: document.getElementById('prompt-chars')
  };
  if (!els.goal || !els.out) return;

  var manifest = null, template = null, rowsByYear = {}, current = null, timer = null;
  var params = new URLSearchParams(window.location.search);

  function esc(s) {
    return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
    });
  }
  function yearsInManifest() {
    return Object.keys(manifest.years).map(Number).filter(function (y) { return y > 0; })
      .sort(function (a, b) { return a - b; });
  }
  function fillYearSelects() {
    var ys = yearsInManifest();
    [els.from, els.to].forEach(function (sel) {
      sel.innerHTML = ys.map(function (y) { return '<option value="' + y + '">' + y + '</option>'; }).join('');
    });
    var max = ys[ys.length - 1];
    els.from.value = String(params.get('from') || max - 2);
    els.to.value = String(params.get('to') || max);
    if (Number(els.from.value) > Number(els.to.value)) els.from.value = els.to.value;
  }
  function loadShard(year) {
    if (rowsByYear[year]) return Promise.resolve(rowsByYear[year]);
    return fetch(BASE + 'catalog/' + year + '.json').then(function (r) {
      if (!r.ok) throw new Error('catalog/' + year + '.json ' + r.status);
      return r.json();
    }).then(function (rows) { rowsByYear[year] = rows; return rows; });
  }
  function loadRange(from, to) {
    var ys = yearsInManifest().filter(function (y) { return y >= from && y <= to; });
    els.status.textContent = 'Loading catalog shards ' + from + '–' + to + ' (' + ys.length + ')…';
    return Promise.all(ys.map(loadShard)).then(function () {
      var rows = [];
      ys.forEach(function (y) { rows = rows.concat(rowsByYear[y] || []); });
      return rows;
    });
  }
  function download(name, text, type) {
    var blob = new Blob([text], { type: type || 'text/plain;charset=utf-8' });
    var url = URL.createObjectURL(blob);
    var a = document.createElement('a');
    a.href = url; a.download = name;
    document.body.appendChild(a); a.click(); a.remove();
    setTimeout(function () { URL.revokeObjectURL(url); }, 2000);
  }
  function renderPreview(match) {
    var rows = match.candidates.slice(0, 20);
    if (!rows.length) {
      els.preview.innerHTML = '<p>No reachable candidates in this scope. ' +
        'Try wider years, different wording, or the full-catalog fallback in the prompt.</p>';
      return;
    }
    els.preview.innerHTML = '<ul class="search-results">' + rows.map(function (r) {
      var href = r.url || r.wayback_url || '';
      return '<li><a href="' + esc(href) + '" target="_blank" rel="noopener">' +
        esc(r.subject || r.notification_no || 'Gazette entry') + '</a> ' +
        '<span class="small">· ' + esc(r.issue_date) + ' · ' + esc(r.notification_no || r.gazette_number || '') + '</span></li>';
    }).join('') + '</ul>' +
      (match.stats.matched > rows.length
        ? '<p class="small">…and ' + (match.stats.matched - rows.length) + ' more in the full prompt.</p>' : '');
  }
  function rebuild() {
    if (!manifest || !template) return;
    var from = Number(els.from.value), to = Number(els.to.value);
    if (from > to) { var t = from; from = to; to = t; els.from.value = String(from); els.to.value = String(to); }
    var goal = els.goal.value.trim();
    loadRange(from, to).then(function (rows) {
      var target = els.mode.value || 'harness';
      var match = P.matchRows(rows, goal, { mode: target === 'chat' ? 'chat' : 'agentic' });
      var snapshot = (manifest.generated_at || '').slice(0, 10) +
        ' · catalog schema v' + manifest.schema_version +
        ' · prompt v' + template.prompt_version;
      var prompt = P.buildPrompt(template, {
        goal: goal, match: match, language: els.lang.value, target: target,
        slug: P.slugify(goal),
        yearsLabel: from + '–' + to, snapshot: snapshot,
        catalogUrl: BASE + 'artifacts/catalog.jsonl.gz'
      });
      current = { prompt: prompt, match: match, rows: match.candidates };
      els.out.value = prompt;
      var s = match.stats;
      els.status.textContent =
        P.scopeDescription(match, from + '–' + to) +
        ' Method: ' + match.method +
        (match.classes.length ? ' (' + match.classes.join(' + ') + ')' : '') + '.';
      els.snap.textContent = snapshot;
      if (els.statN) els.statN.textContent = s.matched.toLocaleString();
      if (els.statP) els.statP.textContent = s.pdfsMatched.toLocaleString();
      if (els.statU) els.statU.textContent = s.unreachablePdfs.toLocaleString();
      if (els.statY) els.statY.textContent = from + '–' + to;
      if (els.chars) els.chars.textContent = prompt.length.toLocaleString() + ' chars';
      renderPreview(match);
      var enc = encodeURIComponent(prompt);
      els.chatgpt.href = 'https://chatgpt.com/?q=' + enc;
      els.claude.href = 'https://claude.ai/new?q=' + enc;
      var q = new URLSearchParams({ g: goal, from: String(from), to: String(to), lang: els.lang.value, mode: els.mode.value });
      window.history.replaceState(null, '', window.location.pathname + '?' + q.toString());
    }).catch(function (e) {
      els.status.textContent = 'Could not load the catalog (' + (e && e.message) + '). ' +
        'Try the downloads on the home page, or open with network access.';
    });
  }
  function schedule() { clearTimeout(timer); timer = setTimeout(rebuild, 250); }

  [els.goal].forEach(function (el) { el.addEventListener('input', schedule); });
  [els.from, els.to, els.mode, els.lang].forEach(function (el) {
    el.addEventListener('change', schedule);
  });
  document.querySelectorAll('.chip').forEach(function (chip) {
    chip.addEventListener('click', function () {
      els.goal.value = chip.getAttribute('data-goal') || '';
      els.from.value = chip.getAttribute('data-from') || els.from.value;
      els.to.value = chip.getAttribute('data-to') || els.to.value;
      schedule();
      els.goal.focus();
    });
  });

  document.getElementById('btn-copy').addEventListener('click', function () {
    var done = function () { els.status.textContent = 'Prompt copied. Paste it into your agent.'; };
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(els.out.value).then(done, function () { els.out.select(); document.execCommand('copy'); done(); });
    } else { els.out.select(); document.execCommand('copy'); done(); }
  });
  document.getElementById('btn-md').addEventListener('click', function () {
    if (!current) return;
    var suffix = els.mode.value === 'harness' ? '-SKILL.md' : '-prompt.md';
    download(P.slugify(els.goal.value) + suffix, current.prompt);
  });
  document.getElementById('btn-csv').addEventListener('click', function () {
    if (current) download(P.slugify(els.goal.value) + '-candidates.csv', P.candidatesToCsv(current.rows), 'text/csv;charset=utf-8');
  });
  document.getElementById('btn-jsonl').addEventListener('click', function () {
    if (current) download(P.slugify(els.goal.value) + '-candidates.jsonl', P.candidatesToJsonl(current.rows), 'application/x-ndjson;charset=utf-8');
  });
  document.getElementById('btn-tsv').addEventListener('click', function () {
    if (current) download(P.slugify(els.goal.value) + '-candidates.tsv', P.candidatesToTsv(current.rows), 'text/tab-separated-values;charset=utf-8');
  });

  /* Defaults: deep link wins; otherwise the highway-acquisition seed. */
  var initialGoal = params.get('g');
  if (els.lang) els.lang.value = params.get('lang') === 'ta' ? 'ta' : 'en';
  if (els.mode) {
    var mv = params.get('mode');
    if (mv === 'agentic') mv = 'generic';  // legacy deep links
    if (mv === 'harness' || mv === 'generic' || mv === 'chat') els.mode.value = mv;
  }

  Promise.all([
    fetch(BASE + 'catalog/manifest.json').then(function (r) {
      if (!r.ok) throw new Error('catalog/manifest.json ' + r.status); return r.json();
    }),
    fetch(BASE + 'prompts/template.json').then(function (r) {
      if (!r.ok) throw new Error('prompts/template.json ' + r.status); return r.json();
    })
  ]).then(function (res) {
    manifest = res[0]; template = res[1];
    if (els.ver) els.ver.textContent = template.prompt_version;
    fillYearSelects();
    if (initialGoal) {
      els.goal.value = initialGoal;
    } else {
      var chip = document.querySelector('.chip');
      els.goal.value = chip ? (chip.getAttribute('data-goal') || '') : '';
      els.from.value = (chip && chip.getAttribute('data-from')) || els.from.value;
      els.to.value = (chip && chip.getAttribute('data-to')) || els.to.value;
    }
    rebuild();
  }).catch(function (e) {
    els.status.textContent = 'Could not load the catalog or prompt template (' +
      (e && e.message) + '). Serve this page over http(s), not file://.';
  });
})();
