(function () {
  var share = document.querySelector('[data-share]');
  if (share) share.addEventListener('click', function () {
    var url = location.href.split('?')[0];
    if (navigator.share) navigator.share({ title: document.title, url: url }).catch(function () {});
    else if (navigator.clipboard) navigator.clipboard.writeText(url).then(function () { share.textContent = 'Link copied'; });
  });
  if (matchMedia('(prefers-reduced-motion: reduce)').matches) return;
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
