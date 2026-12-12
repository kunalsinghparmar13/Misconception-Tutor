/* Motion, cursor, charts and settings. All progressive: every control works without this file. */
(() => {
  const { calm, fine, get, set } = window.sikoraPrefs;
  const g = window.gsap, ST = window.ScrollTrigger, moving = g && !calm;
  const $ = (s, el = document) => el.querySelector(s), $$ = (s, el = document) => [...el.querySelectorAll(s)];
  if (g && ST) g.registerPlugin(ST);
  const make = (tag, cls, html) => { const e = document.createElement(tag); if (cls) e.className = cls; if (html) e.innerHTML = html; return e; };

  // ---------- cursor: a ring that trails the pointer and says what a 3D surface does ----------
  if (moving && fine && get('cursor', 'on') === 'on') {
    const ring = make('div', 'cursor', '<span></span>'); ring.setAttribute('aria-hidden', 'true'); document.body.append(ring);
    const x = g.quickTo(ring, 'x', { duration: .35, ease: 'power3' }), y = g.quickTo(ring, 'y', { duration: .35, ease: 'power3' });
    addEventListener('pointermove', e => {
      x(e.clientX); y(e.clientY); ring.classList.add('on');
      const t = e.target, control = t.closest?.('a,button,select,label,.session'), field = t.closest?.('input,textarea');
      const drag = !control && t.closest?.('.story-view,#path-stage,#sky-stage');
      ring.classList.toggle('over', !!control); ring.classList.toggle('drag', !!drag); ring.classList.toggle('off', !!field);
      ring.firstElementChild.textContent = drag ? 'Drag' : '';
    }, { passive: true });
    document.documentElement.addEventListener('pointerleave', () => ring.classList.remove('on'));
    addEventListener('pointerdown', () => ring.classList.add('down')); addEventListener('pointerup', () => ring.classList.remove('down'));
  }

  // ---------- magnetic buttons ----------
  if (moving && fine) $$('.magnetic,.focus-action,.portal-go').forEach(el => {
    const x = g.quickTo(el, 'x', { duration: .4, ease: 'power3' }), y = g.quickTo(el, 'y', { duration: .4, ease: 'power3' });
    el.addEventListener('pointermove', e => { const r = el.getBoundingClientRect(); x((e.clientX - r.left - r.width / 2) * .22); y((e.clientY - r.top - r.height / 2) * .3); });
    el.addEventListener('pointerleave', () => { x(0); y(0); });
  });

  // ---------- start a practice topic from anywhere ----------
  $$('[data-start-topic]').forEach(b => b.addEventListener('click', () => {
    $('.nav [data-view=practice]').click();
    let n = 0; const wait = setInterval(() => { const pill = $(`.practice-pill[data-topic="${b.dataset.startTopic}"]`);
      if (pill || ++n > 30) { clearInterval(wait); pill?.click(); } }, 100);
  }));

  // ---------- view changes and scroll ----------
  if (moving) {
    $$('.t-view').forEach(view => new MutationObserver(() => {
      if (view.hidden) return;
      const lead = view.querySelector('.view-header h2');
      if (lead) g.fromTo(lead, { clipPath: 'inset(0 100% 0 0)' }, { clipPath: 'inset(0 -2% 0 0)', duration: .7, ease: 'power3.inOut', clearProps: 'clipPath' });
      requestAnimationFrame(() => ST?.refresh());
    }).observe(view, { attributes: true, attributeFilter: ['hidden'] }));
    if (ST) {
      const humo = $('.portal img');
      if (humo) g.fromTo(humo, { yPercent: 14 }, { yPercent: 0, ease: 'none', scrollTrigger: { trigger: '.portal', start: 'top bottom', end: 'center center', scrub: true } });
      g.fromTo('.path-stage', { scale: .94 }, { scale: 1, ease: 'none', scrollTrigger: { trigger: '.path-stage', start: 'top bottom', end: 'top 30%', scrub: true } });
    }
    // answer cards slide in as the agents create them
    const results = $('#llm-response');
    if (results) new MutationObserver(list => {
      const cards = list.flatMap(m => [...m.addedNodes]).filter(n => n.classList?.contains('t-card'));
      if (cards.length) g.from(cards, { y: 34, autoAlpha: 0, duration: .5, ease: 'power3.out', stagger: .07, clearProps: 'all' });
    }).observe(results, { childList: true });
  }

  // ---------- practice feedback: a small burst when it is right, a nudge when it is not ----------
  const feedback = $('#practice-feedback-wrap');
  if (feedback && moving) new MutationObserver(() => {
    const pass = feedback.classList.contains('is-pass'), fail = feedback.classList.contains('is-fail');
    if (fail) g.fromTo(feedback, { x: -9 }, { x: 0, duration: .5, ease: 'elastic.out(1,.35)' });
    if (!pass) return;
    const r = feedback.getBoundingClientRect(), colours = ['#1b4237', '#ff7424', '#8cc7a1', '#ffd166'];
    for (let i = 0; i < 28; i++) {
      const bit = make('i', 'spark'); bit.style.background = colours[i % 4]; bit.style.left = r.left + 40 + 'px'; bit.style.top = r.top + 10 + 'px'; document.body.append(bit);
      g.to(bit, { x: Math.random() * 360 - 80, y: -60 - Math.random() * 150, rotation: Math.random() * 360, duration: .55, ease: 'power2.out' });
      g.to(bit, { y: '+=190', autoAlpha: 0, delay: .55, duration: .6, ease: 'power2.in', onComplete: () => bit.remove() });
    }
  }).observe(feedback, { attributes: true, attributeFilter: ['class'] });

  // ---------- progress: counting numbers and a mastery radar ----------
  const NS = 'http://www.w3.org/2000/svg';
  const svg = (tag, attrs, parent) => { const e = document.createElementNS(NS, tag); for (const k in attrs) e.setAttribute(k, attrs[k]); parent?.append(e); return e; };
  function charts(data) {
    const view = $('#view-progress'), grid = $('.progress-stat-grid', view); if (!grid) return;
    let box = $('.charts', view);
    if (!box) { box = make('div', 'charts'); $('.slips-card', view).before(box); }
    box.replaceChildren();
    const concepts = Object.values(data.bkt_concept_mastery || {}).flat();
    if (concepts.length > 2) {
      const card = make('figure', 'chart radar', '<figcaption>Shape of your mastery</figcaption>');
      const s = svg('svg', { viewBox: '-170 -130 340 260', role: 'img', 'aria-label': concepts.map(c => `${c.concept} ${c.percent}%`).join(', ') }, card);
      const at = (i, r) => { const a = i / concepts.length * Math.PI * 2 - Math.PI / 2; return [Math.cos(a) * r, Math.sin(a) * r]; };
      [25, 50, 75, 100].forEach(level => svg('polygon', { class: 'ring', points: concepts.map((_, i) => at(i, level)).join(' ') }, s));
      concepts.forEach((c, i) => { const [x, y] = at(i, 100); svg('line', { class: 'ring', x1: 0, y1: 0, x2: x, y2: y }, s);
        const [tx, ty] = at(i, 114); svg('text', { x: tx, y: ty + 4, 'text-anchor': Math.abs(tx) < 10 ? 'middle' : tx > 0 ? 'start' : 'end' }, s).textContent = c.concept.split(/[ &]/)[0] + ' ' + c.percent; });
      const shape = svg('polygon', { class: 'shape', points: concepts.map((c, i) => at(i, c.percent)).join(' ') }, s);
      if (moving) g.from(shape, { scale: 0, transformOrigin: '0 0', svgOrigin: '0 0', duration: 1, ease: 'power3.out' });
      box.append(card);
    }
    if (moving) $$('.stat-num', view).forEach(el => {
      const text = el.textContent, m = text.match(/\d+/); if (!m) return;
      const o = { v: 0 }; g.to(o, { v: +m[0], duration: .9, ease: 'power2.out', onUpdate: () => { el.textContent = text.replace(m[0], Math.round(o.v)); }, onComplete: () => { el.textContent = text; } });
    });
  }
  addEventListener('sikora:dashboard', e => setTimeout(() => charts(e.detail), 250));
  if (window.sikoraDashboard) charts(window.sikoraDashboard);

  // ---------- settings: preferences kept in this browser ----------
  const tools = $('.dock-tools');
  if (tools) {
    const open = make('button', 'icon-btn', '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round"><path d="M4 7h9m4 0h3M4 17h3m4 0h9"/><circle cx="15" cy="7" r="2"/><circle cx="9" cy="17" r="2"/></svg>');
    open.type = 'button'; open.id = 'settings-btn'; open.title = 'Settings'; open.setAttribute('aria-label', 'Settings'); tools.prepend(open);
    const th = make('button', 'icon-btn theme-btn', '<svg class="sun" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round"><circle cx="12" cy="12" r="4"/><path d="M12 3v2m0 14v2M3 12h2m14 0h2M5.6 5.6 7 7m10 10 1.4 1.4M5.6 18.4 7 17m10-10 1.4-1.4"/></svg><svg class="moon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"><path d="M20 14.5A8 8 0 0 1 9.5 4a8 8 0 1 0 10.5 10.5z"/></svg>');
    th.type = 'button'; th.id = 'theme-btn'; tools.prepend(th);
    const labelTheme = () => { const d = window.sikoraPrefs.theme() === 'dark'; th.title = d ? 'Switch to light' : 'Switch to dark'; th.setAttribute('aria-label', th.title); th.setAttribute('aria-pressed', String(d)); };
    labelTheme(); th.addEventListener('click', () => window.sikoraPrefs.toggleTheme()); addEventListener('sikora:theme', labelTheme);
    const row = (key, title, note, value, on) => `<label class="setting"><span><b>${title}</b><small>${note}</small></span><input type="checkbox" role="switch" data-key="${key}" data-on="${on[0]}" data-off="${on[1]}" ${value === on[0] ? 'checked' : ''}></label>`;
    const dialog = make('dialog', 'settings', '<h2>Settings</h2>' +
      row('motion', 'Full motion', 'Story, 3D movement and transitions', get('motion', 'full'), ['full', 'calm']) +
      row('cursor', 'Cursor ring', 'On devices with a mouse', get('cursor', 'on'), ['on', 'off']) +
      row('sound', 'Sound effects', 'Quiet tones for the palette and theme. Off until you turn it on', get('sound', 'off'), ['on', 'off']) +
      row('fps', 'Frame rate', 'Show how smoothly this device draws', get('fps', 'off'), ['on', 'off']) +
      '<p class="setting-note">Saved in this browser. Your system’s reduced-motion setting always applies.</p><form method="dialog"><button class="welcome-action">Done</button></form>');
    dialog.id = 'settings'; document.body.append(dialog);
    let reload = false;
    open.addEventListener('click', () => dialog.showModal());
    dialog.addEventListener('change', e => { const i = e.target; set(i.dataset.key, i.checked ? i.dataset.on : i.dataset.off); if (i.dataset.key === 'fps') meter(); else if (i.dataset.key === 'sound') window.sikoraSound?.play(i.checked ? 'on' : 'off'); else reload = true; });
    dialog.addEventListener('click', e => { if (e.target === dialog) dialog.close(); });
    dialog.addEventListener('close', () => { if (reload) location.reload(); });
  }
  let fpsRaf = 0;
  function meter() {
    let out = $('.fps'); cancelAnimationFrame(fpsRaf);
    if (get('fps', 'off') !== 'on') { out?.remove(); return; }
    if (!out) { out = make('output', 'fps'); document.body.append(out); }
    let n = 0, since = performance.now();
    const tick = now => { n++; if (now - since > 1000) { out.textContent = Math.round(n * 1000 / (now - since)) + ' frames a second'; n = 0; since = now; } fpsRaf = requestAnimationFrame(tick); };
    fpsRaf = requestAnimationFrame(tick);
  }
  meter();

  // ---------- crossing between Sikora and Humex: dusk spreads from where you clicked ----------
  const wipe = (x, y) => { const w = make('div', 'wipe'); w.style.setProperty('--x', x + 'px'); w.style.setProperty('--y', y + 'px'); document.body.append(w); return w; };
  addEventListener('click', e => {
    const a = e.target.closest?.('a[href="code.html"]');
    if (!a || e.defaultPrevented || e.button || e.metaKey || e.ctrlKey || e.shiftKey || !moving) return;
    e.preventDefault();
    const r = a.getBoundingClientRect(), w = wipe(e.clientX || r.left + r.width / 2, e.clientY || r.top + r.height / 2);
    g.fromTo(w, { '--r': '0%' }, { '--r': '150%', duration: .5, ease: 'power3.in', onComplete: () => { location.href = a.href; } });
  });
  addEventListener('pageshow', () => $$('.wipe').forEach(w => w.remove()));

  addEventListener('load', () => ST?.refresh());
})();
