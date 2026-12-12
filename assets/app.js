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
