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

(function () {
  if (!document.body.classList.contains('site') || matchMedia('(prefers-reduced-motion: reduce)').matches) return;
  var bar = document.createElement('div');
  bar.id = 'progress';
  document.body.appendChild(bar);
  addEventListener('scroll', function () {
    var max = document.documentElement.scrollHeight - innerHeight;
    bar.style.transform = 'scaleX(' + (max > 0 ? scrollY / max : 0) + ')';
  }, { passive: true });
  if ('IntersectionObserver' in window) {
    var seen = new IntersectionObserver(function (entries) {
      entries.forEach(function (e) {
        if (e.isIntersecting) { e.target.classList.add('seen'); seen.unobserve(e.target); }
      });
    }, { threshold: 0.05 });
    document.querySelectorAll('.grid > .card, section > h2').forEach(function (n) {
      if (n.getBoundingClientRect().top > innerHeight) { n.classList.add('reveal'); seen.observe(n); }
    });
  }
  document.querySelectorAll('[data-count]').forEach(function (n) {
    var end = +n.dataset.count, start = performance.now();
    if (!end) return;
    (function step(t) {
      var k = Math.max(0, Math.min(1, (t - start) / 900));
      n.textContent = Math.round(end * k);
      if (k < 1) requestAnimationFrame(step);
    })(start);
  });
})();
