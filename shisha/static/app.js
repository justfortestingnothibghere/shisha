(function () {
  function $(s, r) { return (r || document).querySelector(s); }
  var toggle = $('#theme-toggle');
  if (toggle) toggle.addEventListener('click', function () {
    var next = document.documentElement.dataset.theme === 'dark' ? 'light' : 'dark';
    document.documentElement.dataset.theme = next;
    try { localStorage.setItem('theme', next); } catch (e) {}
  });
  document.addEventListener('submit', function (e) {
    var msg = e.submitter && e.submitter.dataset.confirm;
    if (msg && !confirm(msg)) e.preventDefault();
  });
  document.addEventListener('click', function (e) {
    var b = e.target.closest('[data-copy]');
    if (b && navigator.clipboard) navigator.clipboard.writeText(b.dataset.copy).then(function () { b.textContent = 'Copied'; });
  });
  var order = $('#order');
  if (order && order.dataset.status === 'pending') {
    var left = +order.dataset.left, clock = $('#clock');
    setInterval(function () {
      left = Math.max(0, left - 1);
      clock.textContent = Math.floor(left / 60) + ':' + ('0' + left % 60).slice(-2);
    }, 1000);
    setInterval(function () {
      fetch(order.dataset.url).then(function (r) { return r.json(); })
        .then(function (d) { if (d.status !== 'pending') location.reload(); }).catch(function () {});
    }, 8000);
  }
  function tick() {
    document.querySelectorAll('[data-countdown]').forEach(function (n) {
      var s = Math.floor((new Date(n.dataset.countdown + ':00+05:30') - Date.now()) / 1000);
      n.textContent = s <= 0 ? 'Live now' :
        Math.floor(s / 86400) + 'd ' + Math.floor(s % 86400 / 3600) + 'h ' + Math.floor(s % 3600 / 60) + 'm ' + s % 60 + 's';
    });
  }
  if ($('[data-countdown]')) { tick(); setInterval(tick, 1000); }
})();
