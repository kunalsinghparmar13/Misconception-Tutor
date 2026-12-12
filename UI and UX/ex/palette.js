/* Command palette (Cmd/Ctrl+K), keyboard shortcuts and optional sound. Every command calls a control that already exists. */
(() => {
  const prefs = window.sikoraPrefs || { get: (k, d) => d, set() {} };
  const $ = (s, r = document) => r.querySelector(s), $$ = (s, r = document) => [...r.querySelectorAll(s)];
  const onHumex = /code\.html$/.test(location.pathname);
  const mac = /Mac|iPhone|iPad/.test(navigator.platform || navigator.userAgent);

  // ---------- sound: off until asked for; the audio context only starts after a click or key press ----------
  let ac = null;
  const sound = {
    get on() { return prefs.get('sound', 'off') === 'on'; },
    set(v) { prefs.set('sound', v ? 'on' : 'off'); if (v) sound.play('on'); },
    play(kind) {
      if (!sound.on) return;
      try {
        ac = ac || new (window.AudioContext || window.webkitAudioContext)(); if (ac.state === 'suspended') ac.resume();
        const t = ac.currentTime, f = { open: [520, 780], pick: [660, 990], on: [440, 660], off: [660, 440], theme: [392, 587] }[kind] || [600, 800];
        f.forEach((hz, i) => { const o = ac.createOscillator(), g = ac.createGain(); o.type = 'sine'; o.frequency.value = hz;
          g.gain.setValueAtTime(0, t + i * .07); g.gain.linearRampToValueAtTime(.05, t + i * .07 + .012); g.gain.exponentialRampToValueAtTime(.0001, t + i * .07 + .16);
          o.connect(g).connect(ac.destination); o.start(t + i * .07); o.stop(t + i * .07 + .18); });
      } catch (e) { /* audio blocked: nothing to do */ }
    },
  };
  window.sikoraSound = sound;
  addEventListener('sikora:theme', () => sound.play('theme'));

  // ---------- commands ----------
  const go = v => () => $(`.nav [data-view=${v}]`)?.click();
  const clickIf = sel => () => $(sel)?.click();
  const commands = () => {
    const list = [];
    if (onHumex) {
      list.push({ t: 'Back to Sikora', k: 'go home tutor', g: 'Go to', run: () => $('workspace-switch a[data-world=tutor]')?.click() || (location.href = '/') });
    } else {
      list.push(
        { t: 'Overview', k: 'home dashboard', g: 'Go to', run: go('overview'), keys: 'G O' },
        { t: 'My library', k: 'saved sessions history', g: 'Go to', run: go('library'), keys: 'G L' },
        { t: 'Practice', k: 'exercises problems', g: 'Go to', run: go('practice'), keys: 'G P' },
        { t: 'Progress', k: 'knowledge map mastery charts', g: 'Go to', run: go('progress'), keys: 'G R' },
        { t: 'Humex', k: 'voice studio humo', g: 'Go to', run: clickIf('workspace-switch a[data-world=code]') },
        { t: 'Ask a question', k: 'composer tutor', g: 'Do', run: () => { go('overview')(); setTimeout(() => $('#composer-input')?.focus(), 300); }, keys: '/' },
        { t: 'Search saved sessions', k: 'library find', g: 'Do', run: () => { go('library')(); setTimeout(() => $('#lib-search-input')?.focus(), 300); } },
        { t: 'Open settings', k: 'preferences motion cursor', g: 'Do', run: clickIf('#settings-btn') },
      );
      $$('.practice-pill').forEach(p => list.push({ t: 'Practice: ' + p.textContent.trim(), k: 'topic', g: 'Practice a topic', run: () => { go('practice')(); const name = p.textContent.trim(); setTimeout(() => $$('.practice-pill').find(x => x.textContent.trim() === name)?.click(), 400); } }));
    }
    list.push(
      { t: 'Switch to ' + (prefs.theme?.() === 'dark' ? 'light' : 'dark') + ' theme', k: 'dark light appearance mode', g: 'Preferences', run: () => prefs.toggleTheme?.(), keys: 'T' },
      { t: sound.on ? 'Turn sound off' : 'Turn sound on', k: 'audio mute volume effects', g: 'Preferences', run: () => sound.set(!sound.on) },
    );
    return list;
  };

  // ---------- the dialog ----------
  let dlg, input, listEl, items = [], active = 0;
  const build = () => {
    dlg = document.createElement('dialog'); dlg.className = 'palette'; dlg.setAttribute('aria-label', 'Command palette');
    dlg.innerHTML = '<div class="palette-box"><div class="palette-field"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" aria-hidden="true"><circle cx="11" cy="11" r="7"/><path d="m20 20-3.5-3.5"/></svg><input type="text" role="combobox" aria-expanded="true" aria-controls="palette-list" aria-autocomplete="list" placeholder="Go to a page, start practice, change a setting…" autocomplete="off" spellcheck="false"></div><ul id="palette-list" role="listbox" aria-label="Commands"></ul><p class="palette-foot"><span><kbd>↑</kbd><kbd>↓</kbd> move</span><span><kbd>↵</kbd> choose</span><span><kbd>esc</kbd> close</span><span class="palette-sound">Sound is ' + (sound.on ? 'on' : 'off') + '</span></p></div>';
    document.body.append(dlg); input = $('input', dlg); listEl = $('ul', dlg);
    input.addEventListener('input', render);
    dlg.addEventListener('keydown', e => {
      if (e.key === 'ArrowDown') { e.preventDefault(); move(1); } else if (e.key === 'ArrowUp') { e.preventDefault(); move(-1); }
      else if (e.key === 'Enter') { e.preventDefault(); choose(active); } else if (e.key === 'Home') { active = 0; mark(); } else if (e.key === 'End') { active = items.length - 1; mark(); }
    });
    dlg.addEventListener('click', e => { if (e.target === dlg || e.target.classList.contains('palette-box') && false) dlg.close(); const li = e.target.closest('li[data-i]'); if (li) choose(+li.dataset.i); });
    dlg.addEventListener('mousemove', e => { const li = e.target.closest('li[data-i]'); if (li && +li.dataset.i !== active) { active = +li.dataset.i; mark(); } });
  };
  const score = (c, q) => { const hay = (c.t + ' ' + c.k + ' ' + c.g).toLowerCase(); let s = 0; for (const w of q.split(/\s+/)) { const i = hay.indexOf(w); if (i < 0) return -1; s += c.t.toLowerCase().startsWith(w) ? 3 : c.t.toLowerCase().includes(w) ? 2 : 1; } return s; };
  const render = () => {
    const q = input.value.trim().toLowerCase(), all = commands();
    items = (q ? all.map(c => [c, score(c, q)]).filter(x => x[1] > 0).sort((a, b) => b[1] - a[1]).map(x => x[0]) : all).slice(0, 40);
    active = 0; let g = '';
    listEl.innerHTML = items.length ? items.map((c, i) => (c.g !== g ? (g = c.g, `<li role="presentation" class="palette-group">${g}</li>`) : '') +
      `<li role="option" id="pal-${i}" data-i="${i}" aria-selected="${i === 0}"><span>${c.t.replace(/</g, '&lt;')}</span>${c.keys ? `<span class="palette-keys">${c.keys.split(' ').map(k => `<kbd>${k}</kbd>`).join('')}</span>` : ''}</li>`).join('') : '<li class="palette-empty" role="presentation">Nothing matches. Try “practice”, “library” or “theme”.</li>';
    mark();
  };
  const mark = () => {
    $$('li[data-i]', listEl).forEach(li => { const on = +li.dataset.i === active; li.setAttribute('aria-selected', on); if (on) { li.scrollIntoView({ block: 'nearest' }); input.setAttribute('aria-activedescendant', li.id); } });
  };
  const move = d => { if (!items.length) return; active = (active + d + items.length) % items.length; mark(); };
  const choose = i => { const c = items[i]; if (!c) return; sound.play('pick'); dlg.close(); setTimeout(c.run, 60); };
  const open = () => { if (!dlg) build(); if (dlg.open) return; $('.palette-sound', dlg).textContent = 'Sound is ' + (sound.on ? 'on' : 'off'); input.value = ''; render(); dlg.showModal(); sound.play('open'); input.focus(); };
  window.sikoraPalette = { open };

  // ---------- keyboard ----------
  const typing = e => /^(INPUT|TEXTAREA|SELECT)$/.test(e.target.tagName) || e.target.isContentEditable;
  let seq = 0;
  addEventListener('keydown', e => {
    if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') { e.preventDefault(); dlg?.open ? dlg.close() : open(); return; }
    if (typing(e) || e.metaKey || e.ctrlKey || e.altKey || $('dialog[open]')) return;
    const k = e.key.toLowerCase();
    if (seq && Date.now() - seq < 1200) { seq = 0; const m = { o: 'overview', l: 'library', p: 'practice', r: 'progress' }[k]; if (m && !onHumex) { e.preventDefault(); go(m)(); } return; }
    if (k === 'g') { seq = Date.now(); return; }
    if (k === '/' && !onHumex) { e.preventDefault(); go('overview')(); setTimeout(() => $('#composer-input')?.focus(), 150); }
    else if (k === 't') prefs.toggleTheme?.();
    else if (k === '?') open();
  });

  // a visible way in, for people who don't know the shortcut
  const tools = $('.dock-tools');
  if (tools) {
    const b = document.createElement('button'); b.type = 'button'; b.className = 'icon-btn palette-btn'; b.id = 'palette-btn';
    b.title = 'Commands (' + (mac ? '⌘' : 'Ctrl+') + 'K)'; b.setAttribute('aria-label', 'Open command palette'); b.setAttribute('aria-keyshortcuts', 'Control+K Meta+K');
    b.innerHTML = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round"><circle cx="11" cy="11" r="6.5"/><path d="m20 20-4.2-4.2"/></svg>';
    b.addEventListener('click', open); tools.prepend(b);
  }
})();
