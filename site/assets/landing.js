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
