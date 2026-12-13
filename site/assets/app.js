// Live-refresh the runs table from the public GitHub API (best effort).
// The page already carries a build-time snapshot; if the API is unreachable
// or rate-limited, the snapshot stays untouched.
(function () {
  var el = document.getElementById('embedded-data');
  var note = document.getElementById('runs-note');
  if (!el || !note) return;
  var data;
  try { data = JSON.parse(el.textContent); } catch (e) { return; }
  if (!data.repo) return;
  fetch('https://api.github.com/repos/' + data.repo + '/actions/runs?per_page=15', {
    headers: { 'Accept': 'application/vnd.github+json' }
  }).then(function (r) { return r.ok ? r.json() : Promise.reject(r.status); })
    .then(function (j) {
      var runs = (j.workflow_runs || []).map(function (r) {
        return { name: r.name, status: r.status, conclusion: r.conclusion,
                 event: r.event, branch: r.head_branch, created_at: r.created_at,
                 html_url: r.html_url, run_number: r.run_number };
      });
      var tbody = document.querySelector('#runs-table tbody');
      if (!tbody || !runs.length) return;
      tbody.innerHTML = runs.map(function (r) {
        var cls = r.status !== 'completed' ? 'run' : (r.conclusion === 'success' ? 'ok' : (r.conclusion ? 'fail' : 'idle'));
        var label = r.status !== 'completed' ? r.status : (r.conclusion || r.status);
        return '<tr><td>#' + r.run_number + '</td><td style="text-align:left"><a href="' + r.html_url + '">' +
          r.name + '</a></td><td><span class="pill ' + cls + '">' + label + '</span></td><td>' +
          (r.branch || '') + '</td><td>' + (r.event || '') + '</td><td>' +
          (r.created_at || '').replace('T', ' ').slice(0, 16) + ' UTC</td></tr>';
      }).join('');
      note.textContent = 'Live from GitHub API just now (' + runs.length + ' recent runs). ' +
        'Snapshot at build time is in data.json.';
    }).catch(function () { /* keep snapshot */ });
})();

// Issuer explorer: nearest issuers by centroid cosine from issuers.json.
// Vectors are L2-normalised at build time, so cosine is a plain dot product.
(function () {
  var input = document.getElementById('issuer-q');
  var out = document.getElementById('issuer-results');
  var list = document.getElementById('issuer-names');
  if (!input || !out) return;
  var rows = null, loading = null;
  function esc(s) {
    return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
    });
  }
  function load() {
    if (rows) return Promise.resolve(rows);
    if (!loading) {
      loading = fetch('issuers.json').then(function (r) {
        if (!r.ok) throw new Error(r.status);
        return r.json();
      }).then(function (data) {
        rows = data;
        if (list) {
          list.innerHTML = data.map(function (r) {
            return '<option value="' + esc(r.issuer) + '">';
          }).join('');
        }
        return rows;
      }).catch(function () { loading = null; throw new Error('issuers load failed'); });
    }
    return loading;
  }
  function fmt(n) { return Number(n).toLocaleString('en-IN'); }
  function show() {
    var q = input.value.trim().toLowerCase();
    if (!q) { out.textContent = 'Start typing — nearest issuers by centroid cosine appear here.'; return; }
    load().then(function (data) {
      var self = null, i, r;
      for (i = 0; i < data.length; i++) {
        if (data[i].issuer.toLowerCase() === q) { self = data[i]; break; }
      }
      if (!self) {
        for (i = 0; i < data.length; i++) {
          if (data[i].issuer.toLowerCase().indexOf(q) !== -1) { self = data[i]; break; }
        }
      }
      if (!self) {
        out.innerHTML = 'No issuer matches “' + esc(input.value.trim()) + '”. Try a shorter name.';
        return;
      }
      var scored = [];
      for (i = 0; i < data.length; i++) {
        r = data[i];
        if (r === self) continue;
        var dot = 0;
        for (var j = 0; j < self.vector.length; j++) dot += self.vector[j] * r.vector[j];
        scored.push([dot, r]);
      }
      scored.sort(function (a, b) { return b[0] - a[0]; });
      var top = scored.slice(0, 8);
      out.innerHTML = '<p><strong>' + esc(self.issuer) + '</strong> · ' + fmt(self.count) +
        ' entries · nearest issuers:</p><ul class="search-results">' +
        top.map(function (p) {
          return '<li><a href="#" data-issuer="' + esc(p[1].issuer) + '">' + esc(p[1].issuer) +
            '</a> <span class="small">· ' + fmt(p[1].count) + ' entries · cosine ' +
            p[0].toFixed(3) + '</span></li>';
        }).join('') + '</ul>';
      out.querySelectorAll('[data-issuer]').forEach(function (a) {
        a.addEventListener('click', function (ev) {
          ev.preventDefault();
          input.value = a.getAttribute('data-issuer');
          show();
        });
      });
    }).catch(function () {
      out.textContent = 'Could not load issuers.json — the static similarity table below still applies.';
    });
  }
  var timer = null;
  input.addEventListener('input', function () {
    clearTimeout(timer);
    timer = setTimeout(show, 180);
  });
  input.addEventListener('focus', function () { load().catch(function () {}); });
})();
