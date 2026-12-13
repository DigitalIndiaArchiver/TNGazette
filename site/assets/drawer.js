/* Shared drawer panels: <button data-drawer="panel-id"> opens
 * <aside class="drawer" id="panel-id" hidden role="dialog">.
 * Overlay + Esc close, focus returns to the opener, Tab stays inside.
 * No-dependency; harmless when no drawers exist on the page. */
(function () {
  'use strict';
  if (!document.querySelector('[data-drawer]')) return;
  var overlay = document.createElement('div');
  overlay.className = 'drawer-overlay';
  overlay.hidden = true;
  document.body.appendChild(overlay);
  var lastFocus = null, openPanel = null;

  function focusables(panel) {
    return Array.prototype.filter.call(
      panel.querySelectorAll('a[href], button:not([disabled]), input, select, textarea, [tabindex]:not([tabindex="-1"])'),
      function (el) { return el.offsetParent !== null || el === document.activeElement; });
  }
  function open(id) {
    var panel = document.getElementById(id);
    if (!panel) return;
    lastFocus = document.activeElement;
    openPanel = panel;
    panel.hidden = false;
    overlay.hidden = false;
    requestAnimationFrame(function () { panel.classList.add('open'); overlay.classList.add('open'); });
    document.body.classList.add('drawer-lock');
    var closeBtn = panel.querySelector('.drawer-close');
    (closeBtn || panel).focus();
  }
  function close() {
    if (!openPanel) return;
    var panel = openPanel;
    openPanel = null;
    panel.classList.remove('open');
    overlay.classList.remove('open');
    document.body.classList.remove('drawer-lock');
    setTimeout(function () {
      panel.hidden = true;
      overlay.hidden = true;
      if (lastFocus && lastFocus.focus) lastFocus.focus();
    }, 180);
  }
  document.querySelectorAll('[data-drawer]').forEach(function (btn) {
    btn.addEventListener('click', function () { open(btn.getAttribute('data-drawer')); });
  });
  document.querySelectorAll('[data-drawer-close]').forEach(function (btn) {
    btn.addEventListener('click', close);
  });
  overlay.addEventListener('click', close);
  document.addEventListener('keydown', function (e) {
    if (!openPanel) return;
    if (e.key === 'Escape') { close(); return; }
    if (e.key !== 'Tab') return;
    var f = focusables(openPanel);
    if (!f.length) return;
    var first = f[0], last = f[f.length - 1];
    if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus(); }
    else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
  });
})();
