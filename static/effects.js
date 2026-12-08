(function () {
  function count(name) {
    var d = document.body.dataset;
    if (d.handle) fetch('/s/tap/' + d.handle + '/' + name, { method: 'POST', headers: { 'X-CSRF': d.token }, keepalive: true }).catch(function () {});
  }
  document.addEventListener('click', function (e) {
    if (e.target.closest('[data-share]')) count('share');
    else if (e.target.closest('[data-tap]')) count('tip');
  });
  var share = document.querySelector('[data-share]');
  if (share) share.addEventListener('click', function () {
    var url = location.href.split('?')[0];
    if (navigator.share) navigator.share({ title: document.title, url: url }).catch(function () {});
    else if (navigator.clipboard) navigator.clipboard.writeText(url).then(function () { share.textContent = 'Link copied'; }, function () { prompt('Copy this link', url); });
  });
  if (matchMedia('(prefers-reduced-motion: reduce)').matches) return;
  if (document.body.dataset.confetti) for (var i = 0; i < 70; i++) {
    var c = document.createElement('span');
    c.className = 'confetti';
    c.style.left = Math.random() * 100 + 'vw';
    c.style.background = ['var(--c1)', 'var(--c2)', 'var(--c3)', 'var(--accent)'][i % 4];
    c.style.animationDuration = 2 + Math.random() * 2 + 's';
    document.body.appendChild(c);
    setTimeout(function (n) { n.remove(); }, 4200, c);
  }
  var mode = document.body.dataset.cursor, spot, last = 0;
  if (mode === 'spotlight') { spot = document.createElement('div'); spot.className = 'spot'; document.body.appendChild(spot); }
  addEventListener('pointermove', function (e) {
    if (spot) { spot.style.left = e.clientX + 'px'; spot.style.top = e.clientY + 'px'; }
    if (mode === 'sparkle' && Date.now() - last > 60) {
      last = Date.now();
      var s = document.createElement('span');
      s.className = 'spark'; s.textContent = '✦';
      s.style.left = e.clientX + 'px'; s.style.top = e.clientY + 'px';
      document.body.appendChild(s);
      setTimeout(function () { s.remove(); }, 700);
    }
    var link = document.body.classList.contains('hover-tilt') && e.target.closest && e.target.closest('.p-link');
    if (link) {
      var r = link.getBoundingClientRect();
      link.style.setProperty('--rx', ((0.5 - (e.clientY - r.top) / r.height) * 16) + 'deg');
      link.style.setProperty('--ry', (((e.clientX - r.left) / r.width - 0.5) * 10) + 'deg');
    }
  }, { passive: true });
})();
