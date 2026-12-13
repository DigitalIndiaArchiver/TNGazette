// Client-side search over search-index.json (loaded lazily on first keystroke).
// Index keys: i=issue, d=date, t=title/text, u=live URL, w=wayback URL, k=kind label.
// Entry points: hero search box (#q-hero), section search box (#q), ?q= deep link.
(function () {
  var input = document.getElementById('q');
  var heroInput = document.getElementById('q-hero');
  var heroForm = document.getElementById('hero-search');
  var yearFilter = document.getElementById('year-filter');
  var status = document.getElementById('search-status');
  var results = document.getElementById('results');
  var INDEX_URL = (document.querySelector('meta[name="index-url"]') || {}).content || 'search-index.json';
  var L = document.documentElement.lang === 'ta' ? {
    loading: 'தேடல் குறியீடு ஏற்றப்படுகிறது…',
    loaded: ' உள்ளீடுகள் ஏற்றப்பட்டன. தட்டச்சு செய்யத் தொடங்குங்கள்.',
    fail: 'தேடல் குறியீட்டை ஏற்ற முடியவில்லை — கீழே உள்ள பதிவிறக்கங்களை முயற்சிக்கவும்.',
    nomatchPre: 'எந்தப் பொருத்தமும் இல்லை: “',
    nomatch: '” — குறைவான அல்லது வேறு சொற்களை, அல்லது வேறு ஆண்டை முயற்சிக்கவும்.',
    _unused: 'க்கு எந்தப் பொருத்தமும் இல்லை. குறைவான அல்லது வேறு சொற்களை, அல்லது வேறு ஆண்டை முயற்சிக்கவும்.',
    matches: ' பொருத்தங்கள் — முதல் ',
    showing: ' காட்டப்படுகின்றன.',
    archived: 'காப்புப் பிரதி',
    issue: 'இதழ் '
  } : {
    loading: 'Loading search index…',
    loaded: ' entries loaded. Start typing.',
    fail: 'Search index could not be loaded — try the downloads below instead.',
    nomatchPre: 'No matches for “',
    nomatch: '”. Try fewer, different words, or another year.',
    matches: ' matches — showing first ',
    showing: '.',
    archived: 'archived copy',
    issue: 'Issue '
  };
  if (!input || !results) return;
  var index = null, loading = null, timer = null;

  function esc(s) {
    return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
    });
  }
  // Tamil query expansion: index metadata is in English, so Tamil words are
  // expanded to English equivalents. Each query token becomes a group of
  // alternatives (OR within a group, AND across groups); matching is by
  // substring, so Tamil stems (e.g. \u0BA8\u0BBF\u0BB2\u0BAE\u0Bcd for land) also
  // match suffixed forms. '' means the token imposes no constraint.
  var TA_MAP = {
    '\u0BA8\u0BBF\u0BB2\u0BAE\u0BCD': ['land'], '\u0B95\u0BC8\u0BAF\u0B95\u0BAA\u0BCD\u0BAA\u0B9F\u0BC1\u0BA4\u0BCD\u0BA4\u0BB2\u0BCD': ['acquisition'],
    '\u0BAA\u0BC6\u0BAF\u0BB0\u0BCD': ['name'], '\u0BAE\u0BBE\u0BB1\u0BCD\u0BB1\u0BAE\u0BCD': ['change'],
    '\u0B85\u0BB0\u0B9A\u0BBE\u0BA3\u0BC8': ['government', 'order'], '\u0B85\u0BB1\u0BBF\u0BB5\u0BBF\u0BAA\u0BCD\u0BAA\u0BC1': ['notification'],
    '\u0B85\u0BB0\u0B9A\u0BBF\u0BA4\u0BB4\u0BCD': [''], '\u0BB5\u0BA3\u0BBF\u0B95\u0BAE\u0BCD': ['commerce', 'trade'],
    '\u0BA4\u0BAE\u0BBF\u0BB4\u0BCD': ['tamil'], '\u0BA4\u0BAE\u0BBF\u0BB4\u0BCD\u0BA8\u0BBE\u0B9F\u0BC1': ['tamil nadu'],
    '\u0BA8\u0BC0\u0BA4\u0BBF\u0BAE\u0BA9\u0BCD\u0BB1': ['court'], '\u0BB5\u0BB0\u0BC1\u0BB5\u0BBE\u0BAF\u0BCD': ['revenue'],
    '\u0B9A\u0BC1\u0B95\u0BBE\u0BA4\u0BBE\u0BB0': ['health'], '\u0BAE\u0BB0\u0BC1\u0BA4\u0BCD\u0BA4\u0BC1\u0BB5': ['medical', 'health'],
    '\u0B95\u0BB2\u0BCD\u0BB5\u0BBF': ['education'], '\u0BAA\u0BCB\u0B95\u0BCD\u0B95\u0BC1\u0BB5\u0BB0\u0BA4\u0BCD\u0BA4\u0BC1': ['transport'],
    '\u0BB5\u0BBF\u0BB5\u0B9A\u0BBE\u0BAF': ['agriculture'], '\u0BB5\u0BC7\u0BB3\u0BBE\u0BA3\u0BCD': ['agriculture'],
    '\u0BA8\u0BC0\u0BB0\u0BCD': ['water'], '\u0BAE\u0BBF\u0BA9\u0BCD\u0B9A\u0BBE\u0BB0': ['electricity', 'power'],
    '\u0B9A\u0BBE\u0BB2\u0BC8': ['road'], '\u0BAA\u0BBE\u0BB2\u0BAE\u0BCD': ['bridge'],
    '\u0B95\u0B9F\u0BCD\u0B9F\u0BBF\u0B9F\u0BAE\u0BCD': ['building'], '\u0BB5\u0BC0\u0B9F\u0BC1': ['housing'],
    '\u0BA4\u0BC6\u0BBE\u0BB4\u0BBF\u0BB2\u0BCD': ['industry', 'labour'], '\u0BB5\u0B99\u0BCD\u0B95\u0BBF': ['bank'],
    '\u0B95\u0B9F\u0BA9\u0BCD': ['loan'], '\u0BB5\u0BB0\u0BBF': ['tax'], '\u0BB5\u0BBF\u0BB2\u0BC8': ['price'],
    '\u0B89\u0BA3\u0BB5\u0BC1': ['food'], '\u0BAA\u0BBE\u0BA4\u0BC1\u0B95\u0BBE\u0BAA\u0BCD\u0BAA\u0BC1': ['safety', 'protection'],
    '\u0B9A\u0BC1\u0BB1\u0BCD\u0BB1\u0BC1\u0B9A\u0BCD\u0B9A\u0BC2\u0BB4\u0BB2\u0BCD': ['environment'],
    '\u0B95\u0BBE\u0B9F\u0BC1': ['forest'], '\u0BAE\u0BC0\u0BA9\u0BCD\u0BB5\u0BB3\u0BAE\u0BCD': ['fisheries'],
    '\u0B95\u0BBE\u0BB2\u0BCD\u0BA8\u0B9F\u0BC8': ['animal', 'livestock'], '\u0BAA\u0BBE\u0BB2\u0BCD': ['milk', 'dairy'],
    '\u0BA8\u0BBF\u0BAF\u0BAE\u0BA9\u0BAE\u0BCD': ['appointment'], '\u0BAA\u0BA4\u0BB5\u0BBF': ['post'],
    '\u0B89\u0BAF\u0BB0\u0BCD\u0BB5\u0BC1': ['promotion'], '\u0B93\u0BAF\u0BCD\u0BB5\u0BC2\u0BA4\u0BBF\u0BAF\u0BAE\u0BCD': ['pension'],
    '\u0B9A\u0BAE\u0BCD\u0BAA\u0BB3\u0BAE\u0BCD': ['salary', 'pay'], '\u0BB5\u0BBF\u0B9F\u0BC1\u0BAA\u0BCD\u0BAA\u0BC1': ['leave', 'holiday'],
    '\u0BA4\u0BC7\u0BB0\u0BCD\u0BB5\u0BC1': ['exam', 'examination'], '\u0BAE\u0BBE\u0BA3\u0BB5\u0BB0\u0BCD': ['student'],
    '\u0B86\u0B9A\u0BBF\u0BB0\u0BBF\u0BAF\u0BB0\u0BCD': ['teacher'], '\u0BAA\u0BB3\u0BCD\u0BB3\u0BBF': ['school'],
    '\u0BAE\u0BB0\u0BC1\u0BA4\u0BCD\u0BA4\u0BC1\u0BB5\u0BAE\u0BA9\u0BC8': ['hospital'],
    '\u0B85\u0BB0\u0B9A\u0BC1': ['government'], '\u0B87\u0BA8\u0BCD\u0BA4\u0BBF\u0BAF\u0BBE': ['india'],
    '\u0B9A\u0BC6\u0BA9\u0BCD\u0BA9\u0BC8': ['chennai'], '\u0BAE\u0BBE\u0BB5\u0B9F\u0BCD\u0B9F\u0BAE\u0BCD': ['district'],
    '\u0B8A\u0BB0\u0BBE\u0B9F\u0BCD\u0B9A\u0BBF': ['panchayat'], '\u0BA8\u0B95\u0BB0\u0BBE\u0B9F\u0BCD\u0B9A\u0BBF': ['municipality'],
    '\u0BAE\u0BBE\u0BA8\u0B95\u0BB0\u0BBE\u0B9F\u0BCD\u0B9A\u0BBF': ['corporation'],
    '\u0B95\u0BC6\u0BB2\u0BC8': ['murder'], '\u0BA4\u0BBF\u0BB0\u0BC1\u0B9F\u0BCD\u0B9F\u0BC1': ['theft'],
    '\u0BB5\u0BBF\u0BAA\u0BA4\u0BCD\u0BA4\u0BC1': ['accident'], '\u0BB5\u0BC6\u0BB3\u0BCD\u0BB3\u0BAE\u0BCD': ['flood'],
    '\u0BAE\u0BB4\u0BC8': ['rain'], '\u0BAA\u0BC1\u0BAF\u0BB2\u0BCD': ['cyclone', 'storm'],
    '\u0B9A\u0B9F\u0BCD\u0B9F\u0BAE\u0BCD': ['law'], '\u0B9A\u0B9F\u0BCD\u0B9F\u0BAE\u0BCD\u0BA9\u0BCD\u0BB1': ['law'],
    'nilam': ['land'], 'peyar': ['name'], 'kayagapaduthal': ['acquisition']
  };
  function queryGroups(q) {
    return q.split(/\s+/).filter(Boolean).map(function (tok) {
      var alts = [tok];
      Object.keys(TA_MAP).forEach(function (stem) {
        if (tok.indexOf(stem) !== -1) alts = alts.concat(TA_MAP[stem]);
      });
      return Array.from(new Set(alts));
    });
  }
  function load() {
    if (index) return Promise.resolve(index);
    if (!loading) {
      status.textContent = L.loading;
      loading = fetch(INDEX_URL).then(function (r) {
        if (!r.ok) throw new Error(r.status);
        return r.json();
      }).then(function (data) {
        index = data;
        status.textContent = index.length.toLocaleString() + L.loaded;
        return index;
      }).catch(function () {
        status.textContent = L.fail;
        loading = null;
        throw new Error('load failed');
      });
    }
    return loading;
  }
  var modeSel = document.getElementById('search-mode');
  var EMB_URL = (document.querySelector('meta[name="embeddings-url"]') || {}).content || 'embeddings.bin';
  var emb = null, embLoading = null;
  function effnva(token) {
    var h = 2166136261, bytes = new TextEncoder().encode(token);
    for (var i = 0; i < bytes.length; i++) { h ^= bytes[i]; h = Math.imul(h, 16777619); }
    return h >>> 0;
  }
  function loadEmbeddings() {
    if (emb) return Promise.resolve(emb);
    if (!embLoading) {
      var metaUrl = EMB_URL.replace('embeddings.bin', 'embeddings-meta.json');
      var scalesUrl = EMB_URL.replace('embeddings.bin', 'embeddings-scales.bin');
      embLoading = Promise.all([
        fetch(metaUrl).then(function (r) { if (!r.ok) throw new Error(r.status); return r.json(); }),
        fetch(EMB_URL).then(function (r) { if (!r.ok) throw new Error(r.status); return r.arrayBuffer(); }),
        fetch(scalesUrl).then(function (r) { if (!r.ok) throw new Error(r.status); return r.arrayBuffer(); })
      ]).then(function (res) {
        emb = { meta: res[0], codes: new Int8Array(res[1]), scales: new Float32Array(res[2]) };
        return emb;
      }).catch(function () { embLoading = null; throw new Error('emb load failed'); });
    }
    return embLoading;
  }
  function queryVec(q, idf) {
    var dim = idf.length, counts = {}, v = new Array(dim).fill(0);
    (q.toLowerCase().match(/[^\W_]+/gu) || []).filter(function (t) { return t.length >= 2; }).forEach(function (t) {
      var h = effnva(t), b = h % dim, sgn = ((h >> 16) & 1) ? -1 : 1;
      counts[b] = (counts[b] || 0) + sgn;
    });
    Object.keys(counts).forEach(function (b) {
      var c = counts[b];
      if (c) v[b] = (1 + Math.log(Math.abs(c))) * (c > 0 ? 1 : -1) * idf[b];
    });
    var n = Math.sqrt(v.reduce(function (a, x) { return a + x * x; }, 0)) || 1;
    return v.map(function (x) { return x / n; });
  }
  function runSemantic(data) {
    var q = input.value.trim();
    if (!q) { results.innerHTML = ''; return; }
    var isTa = document.documentElement.lang === 'ta';
    status.textContent = isTa ? 'பொருள் தேடல் கணக்கிடப்படுகிறது…' : 'Computing semantic matches…';
    loadEmbeddings().then(function (e) {
      var dim = e.meta.dim, qv = queryVec(q, e.meta.idf), year = yearFilter ? yearFilter.value : '';
      var scored = [];
      for (var idx = 0; idx < data.length; idx++) {
        var r = data[idx];
        if (year && String(r.d).indexOf(year) !== 0) continue;
        var base = idx * dim, sc = e.scales[idx] || 1, dot = 0;
        for (var j = 0; j < dim; j++) dot += e.codes[base + j] * sc * qv[j];
        if (dot > 0.02) scored.push([dot, idx]);
      }
      scored.sort(function (a, b) { return b[0] - a[0]; });
      var hits = scored.slice(0, 50).map(function (pp) { return data[pp[1]]; });
      render(hits, q);
      status.textContent = scored.length.toLocaleString() + (isTa ? ' பொருத்தங்கள் (பொருள் தேடல்) — முதல் ' : ' matches (semantic) — showing first ') + hits.length + '.';
    }).catch(function () {
      status.textContent = isTa ? 'பொருள் தேடல் ஏற்ற முடியவில்லை — முக்கியச் சொல் தேடலுக்கு மாறவும்.' : 'Semantic search could not load — switch to Keyword mode.';
    });
  }
  function render(list, query) {
    if (!query) { results.innerHTML = ''; return; }
    if (!list.length) {
      results.innerHTML = '<p class="small">' + L.nomatchPre + esc(query) + L.nomatch + '</p>';
      return;
    }
    var shown = list.slice(0, 50);
    status.textContent = list.length.toLocaleString() + L.matches + shown.length + L.showing;
    results.innerHTML = '<ul class="search-results">' + shown.map(function (r) {
      var href = r.w && !r.u ? r.w : r.u;
      var note = r.w && !r.u ? L.archived : '';
      return '<li><a href="' + esc(href) + '" target="_blank" rel="noopener">' + esc(r.t || (L.issue + r.i)) + '</a>' +
        ' <span class="small">' + L.issue + esc(r.i) + ' · ' + esc(r.d) + ' · ' + esc(r.k) + (note ? ' · ' + note : '') + '</span></li>';
    }).join('') + '</ul>';
  }
  function runSearch() {
    var q = input.value.trim().toLowerCase();
    var year = yearFilter ? yearFilter.value : '';
    if (!q && !year) {
      results.innerHTML = '';
      if (index) status.textContent = index.length.toLocaleString() + L.loaded;
      return;
    }
    load().then(function (data) {
      if (modeSel && modeSel.value === 'semantic') { runSemantic(data); return; }
      var groups = q ? queryGroups(q) : [];
      var hits = data.filter(function (r) {
        if (year && String(r.d).indexOf(year) !== 0) return false;
        var hay = (r.t + ' ' + r.i + ' ' + r.d + ' ' + r.k).toLowerCase();
        return groups.every(function (g) {
          return g.some(function (w) { return hay.indexOf(w) !== -1; });
        });
      });
      render(hits, input.value.trim() || ('year ' + year));
    }).catch(function () { /* status already explains */ });
  }
  function schedule() {
    clearTimeout(timer);
    timer = setTimeout(runSearch, 180);
  }
  input.addEventListener('input', function () {
    if (heroInput) heroInput.value = input.value;
    schedule();
  });
  if (heroInput) {
    heroInput.addEventListener('input', function () {
      input.value = heroInput.value;
      schedule();
    });
  }
  if (heroForm) {
    heroForm.addEventListener('submit', function (e) {
      e.preventDefault();
      input.value = heroInput ? heroInput.value : input.value;
      document.getElementById('search').scrollIntoView({ behavior: 'smooth' });
      runSearch();
    });
  }
  if (yearFilter) yearFilter.addEventListener('change', runSearch);
  if (modeSel) modeSel.addEventListener('change', runSearch);
  // Deep link: /?q=land+acquisition&year=2023
  var params = new URLSearchParams(window.location.search);
  var initialQ = params.get('q');
  if (initialQ) {
    input.value = initialQ;
    if (heroInput) heroInput.value = initialQ;
    var initialYear = params.get('year');
    if (initialYear && yearFilter) yearFilter.value = initialYear;
    runSearch();
  }
})();
