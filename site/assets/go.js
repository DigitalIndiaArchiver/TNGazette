/* G.O. index search over go/index.json (loaded lazily on first use). */
(function () {
  var input = document.getElementById('go-q');
  var yearSel = document.getElementById('go-year');
  var typeSel = document.getElementById('go-type');
  var status = document.getElementById('go-status');
  var results = document.getElementById('go-results');
  if (!input || !results) return;
  var BASE = new URL('.', window.location.href).href;
  var index = null, loading = null, timer = null;

  function esc(s) {
    return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
    });
  }
  function load() {
    if (index) return Promise.resolve(index);
    if (!loading) {
      status.textContent = 'Loading G.O. index…';
      loading = Promise.all([
        fetch(BASE + 'go/index.json').then(function (r) {
          if (!r.ok) throw new Error(r.status); return r.json();
        }),
        fetch(BASE + 'go/manifest.json').then(function (r) { return r.ok ? r.json() : null; })
      ]).then(function (pair) {
        index = pair[0];
        var years = {};
        index.forEach(function (e) { years[e.year] = 1; });
        Object.keys(years).sort().reverse().forEach(function (y) {
          var opt = document.createElement('option');
          opt.value = y; opt.textContent = y;
          yearSel.appendChild(opt);
        });
        var total = pair[1] ? pair[1].totals.go_entries : index.length;
        status.textContent = Number(total).toLocaleString('en-IN') +
          ' G.O.s indexed. Start typing to search.';
        return index;
      }).catch(function () {
        loading = null;
        status.textContent = 'Could not load the G.O. index — try the downloads on the home page.';
        throw new Error('load failed');
      });
    }
    return loading;
  }
  function render(hits, q) {
    if (!q && !yearSel.value && !typeSel.value) { results.innerHTML = ''; return; }
    if (!hits.length) {
      results.innerHTML = '<p class="small">No G.O. matches “' + esc(q) +
        '”. Try fewer words, or search the <a href="./">homepage</a> by keyword.</p>';
      return;
    }
    var shown = hits.slice(0, 50);
    status.textContent = hits.length.toLocaleString('en-IN') + ' matches — showing first ' + shown.length + '.';
    results.innerHTML = '<ul class="search-results">' + shown.map(function (e) {
      var links = e.refs.slice(0, 3).map(function (r) {
        var href = r.status === 'live' ? r.url : (r.wayback_url || r.url);
        var note = r.status !== 'live' ? ' (' + esc(r.status) + ')' : '';
        return '<a href="' + esc(href) + '" target="_blank" rel="noopener">' +
          esc(r.issue_date) + ' · Gazette ' + esc(r.issue_no) + note + '</a>';
      }).join(' · ');
      return '<li><strong>' + esc(e.go) + '</strong> — ' + esc(e.department || '') +
        (e.date ? ' · ' + esc(e.date) : '') +
        '<br><span class="small">' + esc(e.subject || '') + '</span>' +
        '<br><span class="small">' + links +
        (e.ref_count > 3 ? ' · +' + (e.ref_count - 3) + ' more' : '') + '</span></li>';
    }).join('') + '</ul>';
  }
  function run() {
    var q = input.value.trim().toLowerCase();
    load().then(function (data) {
      var hits = data.filter(function (e) {
        if (yearSel.value && String(e.year) !== yearSel.value) return false;
        if (typeSel.value && e.type !== typeSel.value) return false;
        if (!q) return true;
        var hay = (e.go + ' ' + e.department + ' ' + e.subject + ' ' + e.type + ' ' + e.number).toLowerCase();
        return q.split(/\s+/).every(function (t) { return hay.indexOf(t) !== -1; });
      });
      render(hits, input.value.trim());
    }).catch(function () { /* status already explains */ });
  }
  function schedule() { clearTimeout(timer); timer = setTimeout(run, 180); }
  input.addEventListener('input', schedule);
  input.addEventListener('focus', function () { load().catch(function () {}); });
  [yearSel, typeSel].forEach(function (el) { el.addEventListener('change', run); });
  var params = new URLSearchParams(window.location.search);
  var initialQ = params.get('q');
  if (initialQ) { input.value = initialQ; run(); }
})();
