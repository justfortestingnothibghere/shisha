/*!
 * Liquid Glass refraction — vanilla JS port of the Angular directive in
 * stormaref/LiquidGlassSkill (MIT, (c) 2026 Aref Azizian).
 *
 * The refraction field is a port of the fragment shader in liquid-glass-js
 * (https://github.com/dashersw/liquid-glass-js) — Copyright (c) 2025 Armagan
 * Amcalar, MIT. Permission is hereby granted, free of charge, to any person
 * obtaining a copy of that software to deal in it without restriction,
 * provided this notice travels with it; it is provided "as is", without
 * warranty of any kind. Keep this header on any copy or port.
 */
(function () {
  var brands = navigator.userAgentData && navigator.userAgentData.brands;
  var chromium = brands ? brands.some(function (b) { return /Chromium|Google Chrome|Microsoft Edge/i.test(b.brand); })
    : /Chrome\//.test(navigator.userAgent);
  if (!chromium) return; // other engines keep the CSS blur fallback

  var NS = 'http://www.w3.org/2000/svg', cache = {}, next = 0, defs;
  var C = { edge: 0.015, rim: 0.028, edgeD: 0.5, rimD: 1.7, corner: 0.06, ripple: 0.26, blur: 2 };

  function byte(v) { return Math.max(0, Math.min(255, Math.round(v))); }

  function bake(w, h, radius, pw, ph) {
    var ss = Math.max(0.25, Math.min(2, 1400 / Math.max(w, h)));
    var bw = Math.max(1, Math.round(w * ss)), bh = Math.max(1, Math.round(h * ss));
    var r = radius * ss, min = Math.min(w, h), max = 0;
    var dx = new Float32Array(bw * bh), dy = new Float32Array(bw * bh);
    for (var y = 0; y < bh; y++) for (var x = 0; x < bw; x++) {
      var cx = (x + 0.5) / bw, cy = (y + 0.5) / bh;
      var tx = Math.abs(x + 0.5 - bw / 2) - (bw / 2 - r), ty = Math.abs(y + 0.5 - bh / 2) - (bh / 2 - r);
      var d = Math.max(-(Math.hypot(Math.max(tx, 0), Math.max(ty, 0)) + Math.min(Math.max(tx, ty), 0) - r), 0) / ss;
      var rimFall = Math.exp(-d * C.rimD);
      var total = Math.exp(-d * C.edgeD) * C.edge + rimFall * C.rim;
      var nx = cx - 0.5, ny = cy - 0.5, len = Math.hypot(nx, ny);
      if (len > 0) { nx /= len; ny /= len; }
      var corner = Math.exp(-Math.max(Math.min(cx, 1 - cx), Math.min(cy, 1 - cy)) * min * 0.3) * C.corner;
      var rip = Math.sin((d / min) * 25) * C.ripple * rimFall;
      var fx = (nx * (total + corner) - ny * rip) * pw, fy = (ny * (total + corner) + nx * rip) * ph;
      var i = y * bw + x;
      dx[i] = fx; dy[i] = fy;
      max = Math.max(max, Math.abs(fx), Math.abs(fy));
    }
    var scale = Math.max(max * 2, 1e-4), bias = scale * (128 / 255 - 0.5);
    var canvas = document.createElement('canvas');
    canvas.width = bw; canvas.height = bh;
    var ctx = canvas.getContext('2d'), img = ctx.createImageData(bw, bh);
    for (var j = 0; j < bw * bh; j++) {
      img.data[j * 4] = byte(255 * (0.5 + (dx[j] - bias) / scale));
      img.data[j * 4 + 1] = byte(255 * (0.5 + (dy[j] - bias) / scale));
      img.data[j * 4 + 2] = 128;
      img.data[j * 4 + 3] = 255;
    }
    ctx.putImageData(img, 0, 0);
    return { url: canvas.toDataURL(), scale: scale };
  }

  function el(name, attrs) {
    var n = document.createElementNS(NS, name);
    for (var k in attrs) n.setAttribute(k, attrs[k]);
    return n;
  }

  function filterFor(w, h, radius) {
    var pw = innerWidth, ph = innerHeight, key = [w, h, radius, pw, ph].join('|');
    if (cache[key]) return cache[key];
    if (!defs) {
      var svg = el('svg', { width: 0, height: 0, 'aria-hidden': 'true' });
      svg.style.position = 'fixed';
      defs = svg.appendChild(el('defs'));
      document.body.appendChild(svg);
    }
    var map = bake(w, h, radius, pw, ph), id = 'lg-' + next++;
    var m = map.scale / 2 + 3 * C.blur * 0.35, mx = m / w * 100, my = m / h * 100;
    var f = el('filter', { id: id, x: -mx + '%', y: -my + '%', width: 100 + 2 * mx + '%', height: 100 + 2 * my + '%',
      'color-interpolation-filters': 'sRGB' });
    f.appendChild(el('feImage', { href: map.url, x: 0, y: 0, width: w, height: h, preserveAspectRatio: 'none', result: 'map' }));
    f.appendChild(el('feDisplacementMap', { in: 'SourceGraphic', in2: 'map', scale: map.scale,
      xChannelSelector: 'R', yChannelSelector: 'G', result: 'd' }));
    f.appendChild(el('feGaussianBlur', { in: 'd', stdDeviation: C.blur * 0.35 }));
    defs.appendChild(f);
    return (cache[key] = id);
  }

  function apply(node) {
    var w = Math.round(node.offsetWidth), h = Math.round(node.offsetHeight);
    if (w < 2 || h < 2 || w * h > 900000) return; // very large panels keep the plain blur
    var raw = getComputedStyle(node).borderTopLeftRadius, radius = parseFloat(raw) || 0;
    if (raw.indexOf('%') > -1) radius = radius / 100 * Math.min(w, h);
    var blur = getComputedStyle(node).getPropertyValue('--user-blur').trim();
    node.style.backdropFilter = 'url(#' + filterFor(w, h, Math.min(radius, Math.min(w, h) / 2)) + ')' +
      (blur ? ' blur(' + blur + ')' : '');
  }

  var nodes = [].slice.call(document.querySelectorAll('[data-glass]'));
  var observer = new ResizeObserver(function (entries) {
    entries.forEach(function (e) { requestAnimationFrame(function () { apply(e.target); }); });
  });
  nodes.forEach(function (n) { observer.observe(n); });
  var timer;
  addEventListener('resize', function () {
    clearTimeout(timer);
    timer = setTimeout(function () {
      cache = {};
      if (defs) defs.textContent = '';
      nodes.forEach(apply);
    }, 200);
  });
})();
