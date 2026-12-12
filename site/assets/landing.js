// Client-side search over search-index.json (loaded lazily on first keystroke).
// Index keys: i=issue, d=date, t=title/text, u=live URL, w=wayback URL, k=kind label.
(function () {
  var input = document.getElementById('q');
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
      results.innerHTML = '<p class="small">No matches for “' + esc(query) + '”. Try fewer or different words.</p>';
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
  input.addEventListener('input', function () {
    clearTimeout(timer);
    var q = input.value.trim().toLowerCase();
    timer = setTimeout(function () {
      if (!q) { results.innerHTML = ''; if (index) status.textContent = index.length.toLocaleString() + ' entries loaded. Start typing.'; return; }
      load().then(function (data) {
        var words = q.split(/\s+/);
        var hits = data.filter(function (r) {
          var hay = (r.t + ' ' + r.i + ' ' + r.d + ' ' + r.k).toLowerCase();
          return words.every(function (w) { return hay.indexOf(w) !== -1; });
        });
        render(hits, input.value.trim());
      }).catch(function () { /* status already explains */ });
    }, 180);
  });
})();
