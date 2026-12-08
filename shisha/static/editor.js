(function () {
  var boot = JSON.parse(document.getElementById('boot').textContent);
  var S = boot.state, M = boot.meta, rank = { free: 0, pro: 1, partner: 2 };
  var csrf = document.querySelector('meta[name=csrf]').content;
  var frame = document.getElementById('preview'), status = document.getElementById('save-status');
  var timer, dirty = false;

  function h(tag, attrs, kids) {
    var n = document.createElement(tag);
    Object.keys(attrs || {}).forEach(function (k) {
      if (k.slice(0, 2) === 'on') n.addEventListener(k.slice(2), attrs[k]);
      else if (k in n && k !== 'list') n[k] = attrs[k];
      else n.setAttribute(k, attrs[k]);
    });
    [].concat(kids || []).forEach(function (c) { n.append(c); });
    return n;
  }
  function post(url, body, json) {
    var headers = { 'X-CSRF': csrf };
    if (json) { headers['Content-Type'] = 'application/json'; body = JSON.stringify(body); }
    return fetch(url, { method: 'POST', headers: headers, body: body });
  }
  function changed() {
    dirty = true;
    status.textContent = 'Not saved yet';
    clearTimeout(timer);
    timer = setTimeout(refresh, 450);
  }
  function refresh() {
    post('/dashboard/preview', S, true).then(function (r) { return r.ok ? r.text() : null; })
      .then(function (html) { if (html) frame.srcdoc = html; });
  }
  function field(label, control) { return h('label', { className: 'field' }, [h('span', { textContent: label }), control]); }
  function input(obj, key, type, extra) {
    var attrs = Object.assign({ type: type || 'text', value: obj[key] == null ? '' : obj[key] }, extra || {});
    attrs.oninput = function (e) { obj[key] = type === 'range' ? +e.target.value : e.target.value; changed(); };
    return h(type === 'textarea' ? 'textarea' : 'input', type === 'textarea' ?
      { value: attrs.value, rows: 3, oninput: attrs.oninput, maxLength: 4000 } : attrs);
  }
  function select(obj, key, options) {
    var n = h('select', { onchange: function (e) { obj[key] = e.target.value; changed(); } },
      options.map(function (o) { return h('option', { value: o, textContent: o }); }));
    n.value = obj[key];
    return n;
  }
  function check(obj, key, label, disabled) {
    return h('label', { className: 'check' }, [h('input', { type: 'checkbox', checked: !!obj[key], disabled: !!disabled,
      onchange: function (e) { obj[key] = e.target.checked; changed(); } }), label]);
  }
  function upload(kind, after) {
    return h('input', { type: 'file', accept: 'image/png,image/jpeg,image/webp,image/gif', onchange: function (e) {
      var data = new FormData();
      data.append('file', e.target.files[0]);
      status.textContent = 'Uploading…';
      post('/dashboard/upload/' + kind, data).then(function (r) { return r.json(); }).then(function (d) {
        if (d.error) { status.textContent = d.error; return; }
        after(d.url);
        status.textContent = 'Uploaded';
        refresh();
      }).catch(function () { status.textContent = 'Upload failed (max 6 MB)'; });
    } });
  }

  function imageButton(done) {
    return upload('media', function (url) { done(url); draw(); changed(); });
  }
  function imagesTab(root) {
    var L = M.library.media;
    root.append(h('p', { className: 'muted', textContent: L.length + ' of ' + M.perks.images + ' images used' }),
      field('Upload an image', upload('media', function (url) { location.hash = 'images'; reloadLibrary(url); })));
    root.append(h('div', { className: 'library' }, L.map(function (m) {
      return h('figure', {}, [h('img', { src: m.url, alt: '' }),
        h('button', { type: 'button', textContent: 'Add to page', onclick: function () {
          if (S.blocks.length >= M.limit) return;
          var b = newBlock('image'); b.url = m.url; S.blocks.push(b); current = 'blocks'; draw(); changed();
        } }),
        h('button', { type: 'button', textContent: 'Delete', onclick: function () {
          if (!confirm('Delete this image? It will disappear from your page.')) return;
          post('/dashboard/media/' + m.id + '/delete', {}, true).then(function (r) {
            if (r.ok) { L.splice(L.indexOf(m), 1); draw(); refresh(); }
          });
        } })]);
    })));
  }
  function reloadLibrary(url) {
    // the new id is needed for deleting, so read it back from the editor page
    fetch('/dashboard/edit').then(function (r) { return r.text(); }).then(function (t) {
      var doc = new DOMParser().parseFromString(t, 'text/html');
      M.library = JSON.parse(doc.getElementById('boot').textContent).meta.library;
      draw();
    });
  }
  function applyTheme(theme) { Object.assign(S.theme, theme); draw(); changed(); }
  function savedThemes(root) {
    var L = M.library.themes, name = { value: '' }, code = { value: '' };
    root.append(h('h3', { textContent: 'My themes' }),
      h('p', { className: 'muted', textContent: L.length + ' of ' + M.perks.themes + ' saved' }),
      field('Name for the current design', input(name, 'value', 'text', { maxLength: 30 })),
      h('button', { type: 'button', textContent: 'Save current design', onclick: function () {
        post('/dashboard/themes', { name: name.value, theme: S.theme }, true).then(function (r) { return r.json(); }).then(function (d) {
          if (d.error) { status.textContent = d.error; return; }
          L.unshift(d); draw(); status.textContent = 'Theme saved';
        });
      } }));
    L.forEach(function (t) {
      root.append(h('div', { className: 'row' }, [h('b', { className: 'raw', textContent: t.name }),
        h('button', { type: 'button', textContent: 'Apply', onclick: function () { applyTheme(t.theme); } }),
        h('button', { type: 'button', textContent: 'Delete', onclick: function () {
          post('/dashboard/themes/' + t.id + '/delete', {}, true).then(function (r) { if (r.ok) { L.splice(L.indexOf(t), 1); draw(); } });
        } })]));
    });
    root.append(field('Theme code (copy to share, or paste a friend\'s code)', input(code, 'value', 'text', { placeholder: 'Paste code here' })),
      h('div', { className: 'row' }, [
        h('button', { type: 'button', textContent: 'Copy my code', onclick: function () {
          var text = btoa(unescape(encodeURIComponent(JSON.stringify(S.theme))));
          navigator.clipboard.writeText(text).then(function () { status.textContent = 'Theme code copied'; });
        } }),
        h('button', { type: 'button', textContent: 'Use pasted code', onclick: function () {
          try { applyTheme(JSON.parse(decodeURIComponent(escape(atob(code.value.trim()))))); }
          catch (e) { status.textContent = 'That theme code is not valid'; }
        } })]));
  }

  var nameNote = h('p', { className: 'muted', role: 'status' }), nameTimer;
  function nameInput() {
    var box = input(S, 'handle', 'text', { maxLength: 24, placeholder: 'yourname' });
    box.addEventListener('input', function () {
      clearTimeout(nameTimer);
      nameTimer = setTimeout(function () {
        var asked = box.value;
        fetch('/dashboard/check-name?handle=' + encodeURIComponent(asked)).then(function (r) { return r.json(); })
          .then(function (d) { if (box.value === asked) nameNote.textContent = (d.ok ? '✅ ' : '⛔ ') + d.message; }).catch(function () {});
      }, 400);
    });
    return box;
  }
  function profileTab(root) {
    root.append(
      field('Username (your link)', nameInput()), nameNote,
      field('Display name', input(S, 'display_name', 'text', { maxLength: 60 })),
      field('Bio', input(S, 'bio', 'textarea')),
      field('I am a', select(S, 'category', M.categories)),
      field('Profile photo', upload('avatar', function (u) { S.avatar = u; })),
      check(S, 'discoverable', 'Show me on the Explore page'));
  }

  function newBlock(type, title, text) {
    return { id: Math.random().toString(36).slice(2, 10), type: type, title: title || '', text: text || '', url: '', on: true,
      icon: 'instagram', emoji: '', highlight: 'none', image: '', start: '', end: '' };
  }
  function templatesTab(root) {
    root.append(h('p', { className: 'muted', textContent: 'A template changes your theme and adds starter blocks below the ones you have. Nothing is published until you press Publish.' }));
    Object.keys(M.templates).forEach(function (name) {
      var t = M.templates[name];
      root.append(h('button', { type: 'button', className: 'btn', textContent: 'Use ' + name, onclick: function () {
        var p = M.presets[t[0].preset];
        Object.assign(S.theme, t[0]);
        if (p) Object.assign(S.theme, { c1: p[0], c2: p[1], c3: p[2], page: p[3], accent: p[0] });
        t[1].forEach(function (b) { if (S.blocks.length < M.limit) S.blocks.push(newBlock(b[0], b[1], b[2])); });
        current = 'blocks'; draw(); changed();
      } }), ' ');
    });
  }

  function blocksTab(root) {
    var add = h('div', { className: 'row' }, M.blockTypes.filter(function (t) { return M.plan !== 'free' || ['tip', 'subscribe'].indexOf(t) < 0; }).map(function (type) {
      return h('button', { type: 'button', className: 'liquid-glass-chip', textContent: '+ ' + type, onclick: function () {
        if (S.blocks.length >= M.limit) { status.textContent = 'Block limit reached (' + M.limit + '). Upgrade for more.'; return; }
        S.blocks.push(newBlock(type));
        draw(); changed();
      } });
    }));
    root.append(h('p', { className: 'muted', textContent: S.blocks.length + ' of ' + M.limit + ' blocks used' }), add);
    S.blocks.forEach(function (b, i) {
      function move(d) {
        var j = i + d;
        if (j < 0 || j >= S.blocks.length) return;
        S.blocks.splice(j, 0, S.blocks.splice(i, 1)[0]);
        draw(); changed();
      }
      var body = [];
      if (['link', 'heading', 'image', 'countdown', 'youtube', 'project', 'gallery', 'faq', 'quote', 'skills', 'contact', 'poll', 'schedule', 'stats', 'timeline', 'tip', 'subscribe', 'ask', 'guestbook'].indexOf(b.type) > -1)
        body.push(field(b.type === 'faq' ? 'Question' : b.type === 'quote' ? 'Who said it' : 'Title', input(b, 'title')));
      var textLabel = { link: 'Small description', text: 'Text', project: 'Description', faq: 'Answer', quote: 'Quote',
        skills: 'One per line, like  Python: 90', poll: 'Options, one per line (2 to 6)', schedule: 'One per line, like  Monday: 8 PM live',
        stats: 'One per line, like  Subscribers: 10K', timeline: 'One per line, like  2024: Started my channel', ticker: 'Scrolling text', gallery: 'Image addresses (https), one per line' }[b.type];
      if (textLabel) body.push(field(textLabel, input(b, 'text', 'textarea')));
      if (b.type === 'project') body.push(field('Cover image', input(b, 'image')), field('…or upload', imageButton(function (u) { b.image = u; })));
      if (b.type === 'gallery') body.push(field('Upload into gallery', imageButton(function (u) { b.text = (b.text + '\n' + u).trim(); })));
      if (b.type === 'image') body.push(field('Upload', imageButton(function (u) { b.url = u; })));
      if (b.type === 'link') body.push(field('Emoji', input(b, 'emoji', 'text', { maxLength: 8 })), field('Attention effect', select(b, 'highlight', M.highlights)));
      if (b.type === 'social') body.push(field('Platform', select(b, 'icon', M.socials)));
      if (['link', 'social', 'image', 'youtube', 'spotify', 'project'].indexOf(b.type) > -1)
        body.push(field(b.type === 'image' ? 'Image address' : 'Link', input(b, 'url', 'text', { placeholder: 'https://' })));
      if (b.type === 'tip') body.push(field('Your UPI ID', input(b, 'url', 'text', { placeholder: 'name@bank' })));
      if (b.type === 'link' && M.plan !== 'free') body.push(field(b.locked ? 'Locked. Type a new password to change it' : 'Lock with a password (optional)', input(b, 'password', 'password', { autocomplete: 'new-password' })));
      if (b.type === 'link' && b.locked) body.push(h('button', { type: 'button', textContent: 'Remove lock', onclick: function () { b.locked = false; b.password = ''; draw(); changed(); } }));
      if (b.type === 'countdown') body.push(field('Date and time (IST)', input(b, 'url', 'datetime-local')));
      if (M.plan !== 'free') body.push(h('details', {}, [h('summary', { textContent: 'Schedule (IST)' }),
        field('Show from', input(b, 'start', 'datetime-local')), field('Hide after', input(b, 'end', 'datetime-local'))]));
      var box = h('fieldset', { className: 'block' }, [
        h('legend', { textContent: b.type }),
        h('div', { className: 'row' }, [
          check(b, 'on', 'Visible'),
          h('button', { type: 'button', textContent: '↑', title: 'Move up', onclick: function () { move(-1); } }),
          h('button', { type: 'button', textContent: '↓', title: 'Move down', onclick: function () { move(1); } }),
          h('button', { type: 'button', textContent: 'Copy', onclick: function () {
            if (S.blocks.length >= M.limit) return;
            S.blocks.splice(i + 1, 0, Object.assign({}, b, { id: newBlock(b.type).id })); draw(); changed();
          } }),
          h('button', { type: 'button', textContent: 'Remove', onclick: function () { S.blocks.splice(i, 1); draw(); changed(); } }),
          h('span', { className: 'drag', textContent: '⠿ drag', draggable: true,
            ondragstart: function (e) { e.dataTransfer.setData('text/plain', String(i)); } })
        ])].concat(body));
      box.addEventListener('dragover', function (e) { e.preventDefault(); });
      box.addEventListener('drop', function (e) {
        var from = e.dataTransfer.getData('text/plain');
        if (!/^\d+$/.test(from)) return;
        e.preventDefault();
        S.blocks.splice(i, 0, S.blocks.splice(+from, 1)[0]); draw(); changed();
      });
      root.append(box);
    });
  }

  function designTab(root) {
    var T = S.theme, paid = M.plan !== 'free';
    root.append(h('h3', { textContent: 'Themes' }), h('div', { className: 'row' }, Object.keys(M.presets).map(function (name) {
      var p = M.presets[name], locked = rank[M.plan] < rank[p[4]];
      var b = h('button', { type: 'button', className: 'swatch' + (T.preset === name ? ' on' : ''), disabled: locked,
        textContent: name + (locked ? ' · ' + (p[4] === 'pro' ? 'premium' : p[4]) : ''), onclick: function () {
          Object.assign(T, { preset: name, c1: p[0], c2: p[1], c3: p[2], page: p[3], accent: p[0] });
          draw(); changed();
        } });
      b.style.background = 'linear-gradient(135deg,' + p[0] + ',' + p[1] + ',' + p[2] + ')';
      return b;
    })));
    var colours = { c1: 'Glow 1', c2: 'Glow 2', c3: 'Glow 3', page: 'Page', text: 'Text', accent: 'Accent' };
    root.append(h('div', { className: 'row' }, Object.keys(colours).map(function (k) { return field(colours[k], input(T, k, 'color')); })));
    var labels = { bio_effect: 'Bio animation', background: 'Background', motion: 'Motion', button: 'Button style', avatar_shape: 'Photo shape', layout: 'Link layout', align: 'Alignment', font: 'Font',
      card: 'Glass style', name_effect: 'Name effect', ring: 'Photo ring', hover: 'Hover effect', entrance: 'Entrance animation', cursor: 'Cursor effect' };
    Object.keys(labels).forEach(function (k) {
      if (k === 'bio_effect' && !paid) return;
      var opts = M.choices[k].filter(function (o) {
        return (paid || (o !== 'image' && o !== 'sparkle')) && (M.plan === 'partner' || o !== 'holographic');
      });
      root.append(field(labels[k], select(T, k, opts)));
    });
    var nums = { blur: 'Glass blur', tint: 'Glass tint', radius: 'Corner roundness', width: 'Page width' };
    Object.keys(nums).forEach(function (k) {
      root.append(field(nums[k], input(T, k, 'range', { min: M.numbers[k][0], max: M.numbers[k][1] })));
    });
    root.append(check(T, 'refraction', 'Liquid refraction (Chrome and Edge)'));
    root.append(check(T, 'show_views', 'Show view count on my page'), check(T, 'reactions', 'Show reaction buttons'));
    if (paid) root.append(check(T, 'confetti', 'Confetti when someone opens my page'));
    savedThemes(root);
    root.append(h('h3', { textContent: 'Premium design' }));
    if (!paid) root.append(h('p', { className: 'muted' }, ['Background image, custom CSS and hiding our badge need ', h('a', { href: '/pricing', textContent: 'Premium' }), '.']));
    else root.append(
      field('Background image upload', upload('background', function (u) { T.bg_image = u; T.background = 'image'; })),
      field('…or image address (https)', input(T, 'bg_image')),
      check(T, 'hide_branding', 'Hide site badge'),
      field('Custom CSS (classes: .p-name .p-bio .p-link .p-avatar)', input(T, 'custom_css', 'textarea')),
      field('Link preview title', input(T, 'seo_title', 'text', { maxLength: 60 })),
      field('Link preview description', input(T, 'seo_desc', 'text', { maxLength: 160 })),
      field('Link preview image (upload)', imageButton(function (u) { T.share_image = u; })));
  }

  var tabs = { templates: templatesTab, profile: profileTab, blocks: blocksTab, images: imagesTab, design: designTab }, current = 'profile';
  var panel = document.getElementById('panel');
  function draw() {
    panel.textContent = '';
    tabs[current](panel);
    document.querySelectorAll('[data-tab]').forEach(function (b) { b.setAttribute('aria-selected', b.dataset.tab === current); });
  }
  document.querySelectorAll('[data-tab]').forEach(function (b) {
    b.addEventListener('click', function () { current = b.dataset.tab; draw(); });
  });
  document.getElementById('save').addEventListener('click', function () {
    status.textContent = 'Saving…';
    post('/dashboard/save', S, true).then(function (r) { return r.json(); }).then(function (d) {
      if (d.error) { status.textContent = d.error; return; }
      dirty = false;
      S.blocks = d.blocks; S.theme = d.theme;
      status.textContent = 'Saved. ';
      status.append(h('a', { href: d.url, target: '_blank' }, ['Open ', h('span', { className: 'raw', textContent: d.url })]));
      draw(); refresh();
    }).catch(function () { status.textContent = 'Could not save. Reload and try again.'; });
  });
  addEventListener('beforeunload', function (e) { if (dirty) e.preventDefault(); });
  draw();
  refresh();
})();
