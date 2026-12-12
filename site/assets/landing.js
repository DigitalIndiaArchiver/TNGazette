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
  if (!input || !results) return;
  var index = null, loading = null, timer = null;

  function esc(s) {
    return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
    });
  }
  function load() {
    if (index) return Promise.resolve(index);
    if (!loading) {
      status.textContent = 'Loading search index…';
      loading = fetch('search-index.json').then(function (r) {
        if (!r.ok) throw new Error(r.status);
        return r.json();
      }).then(function (data) {
        index = data;
        status.textContent = index.length.toLocaleString() + ' entries loaded. Start typing.';
        return index;
      }).catch(function () {
        status.textContent = 'Search index could not be loaded — try the downloads below instead.';
        loading = null;
        throw new Error('load failed');
      });
    }
    return loading;
  }
  function render(list, query) {
    if (!query) { results.innerHTML = ''; return; }
    if (!list.length) {
      results.innerHTML = '<p class="small">No matches for “' + esc(query) + '”. Try fewer, different words, or another year.</p>';
      return;
    }
    var shown = list.slice(0, 50);
    status.textContent = list.length.toLocaleString() + ' matches — showing first ' + shown.length + '.';
    results.innerHTML = '<ul class="search-results">' + shown.map(function (r) {
      var href = r.w && !r.u ? r.w : r.u;
      var note = r.w && !r.u ? 'archived copy' : '';
      return '<li><a href="' + esc(href) + '" target="_blank" rel="noopener">' + esc(r.t || ('Issue ' + r.i)) + '</a>' +
        ' <span class="small">Issue ' + esc(r.i) + ' · ' + esc(r.d) + ' · ' + esc(r.k) + (note ? ' · ' + note : '') + '</span></li>';
    }).join('') + '</ul>';
  }
  function runSearch() {
    var q = input.value.trim().toLowerCase();
    var year = yearFilter ? yearFilter.value : '';
    if (!q && !year) {
      results.innerHTML = '';
      if (index) status.textContent = index.length.toLocaleString() + ' entries loaded. Start typing.';
      return;
    }
    load().then(function (data) {
      var words = q ? q.split(/\s+/) : [];
      var hits = data.filter(function (r) {
        if (year && String(r.d).indexOf(year) !== 0) return false;
        var hay = (r.t + ' ' + r.i + ' ' + r.d + ' ' + r.k).toLowerCase();
        return words.every(function (w) { return hay.indexOf(w) !== -1; });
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
