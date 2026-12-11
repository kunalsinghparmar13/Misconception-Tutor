/* Composition and choreography. Nothing here is needed for the app to work. */
(() => {
  const { calm } = window.sikoraPrefs;
  const g = window.gsap, moving = g && !calm;
  const $ = (s, el = document) => el.querySelector(s), $$ = (s, el = document) => [...el.querySelectorAll(s)];

  // the rail belongs to the overview: it becomes the "today" ledger under the first exercise
  const rail = $('.right-panel'), hero = $('#view-overview>.hero');
  if (rail && hero) hero.after(rail);

  // which page are we on
  const views = $$('.t-view');
  const current = () => views.find(v => !v.hidden)?.id.replace('view-', '') || 'overview';

  // composer: waits behind a button on every page but the overview
  const fab = document.createElement('button'); fab.type = 'button'; fab.className = 'ask-fab'; fab.textContent = 'Ask Sikora'; document.body.append(fab);
  const wrap = $('.composer-wrap'), input = $('#composer-input');
  const close = () => document.body.classList.remove('asking');
  fab.addEventListener('click', () => { document.body.classList.add('asking'); setTimeout(() => input.focus(), 60); });
  wrap.addEventListener('keydown', e => { if (e.key === 'Escape' && current() !== 'overview') { close(); fab.focus(); } });
  document.addEventListener('pointerdown', e => { if (!wrap.contains(e.target) && !fab.contains(e.target) && !input.value) close(); });

  // each page arrives its own way
  const enter = {
    library: v => { g.from($$('.lib-toolbar>*', v), { y: -14, autoAlpha: 0, duration: .35, stagger: .06, ease: 'power3.out', clearProps: 'all' }); },
    practice: v => { const pills = $$('.practice-pill', v); if (pills.length) g.from(pills, { x: -28, autoAlpha: 0, duration: .4, stagger: .04, ease: 'power3.out', clearProps: 'all' });
      g.from($('.practice-canvas', v), { clipPath: 'inset(0 0 100% 0)', duration: .6, ease: 'power3.inOut', clearProps: 'all' }); },
    progress: v => { g.from($$('.stat-card', v), { yPercent: 40, autoAlpha: 0, duration: .5, stagger: .07, ease: 'power4.out', clearProps: 'all' });
      g.from($('.sky', v), { clipPath: 'circle(0% at 50% 40%)', duration: .8, ease: 'power3.inOut', clearProps: 'all' }); },
    overview: () => {},
  };
  let was = '';
  const arrive = () => {
    const name = current(); if (name === was) return; was = name;
    document.body.dataset.view = name; close();
    if (moving) enter[name]?.($('#view-' + name));
  };
  views.forEach(v => new MutationObserver(arrive).observe(v, { attributes: true, attributeFilter: ['hidden'] }));
  arrive();

  // results that arrive later (library rows) cascade once
  const grid = $('#lib-grid');
  if (grid && moving) new MutationObserver(() => { const rows = $$('.lib-card', grid); if (rows.length) g.from(rows, { x: 40, autoAlpha: 0, duration: .45, stagger: .05, ease: 'power3.out', clearProps: 'all' }); })
    .observe(grid, { childList: true });

  // sections below the first screen arrive as you reach them, each with its own gesture.
  // IntersectionObserver rather than scroll positions, so late layout changes can't strand content.
  if (!calm && 'IntersectionObserver' in window) {
    const looks = [
      ['#view-overview>.right-panel', [{ clipPath: 'inset(0 100% 0 0)' }, { clipPath: 'inset(0 0 0 0)' }]],
      ['.subjects', [{ clipPath: 'inset(0 50% 0 50% round 14px)' }, { clipPath: 'inset(0 0% 0 0% round 14px)' }]],
      ['.prompts', [{ transform: 'translateX(-48px)' }, { transform: 'none' }]],
      ['.portal', [{ clipPath: 'circle(8% at 82% 60%)' }, { clipPath: 'circle(150% at 82% 60%)' }]],
    ];
    const io = new IntersectionObserver(entries => entries.forEach(e => {
      if (!e.isIntersecting && e.boundingClientRect.top > 0) return;
      io.unobserve(e.target); e.target.classList.remove('rv');
      const frames = looks.find(([s]) => e.target.matches(s))[1];
      e.target.animate(frames.map((f, i) => ({ ...f, opacity: i ? 1 : 0 })), { duration: 800, easing: 'cubic-bezier(.23,1,.32,1)' });
    }), { rootMargin: '0px 0px -6% 0px' });
    looks.forEach(([s]) => { const el = $(s); if (el) { el.classList.add('rv'); io.observe(el); } });
  }

  // ink follows the pointer on buttons
  document.addEventListener('pointerover', e => { const b = e.target.closest?.('.welcome-action,.arcade-key,.t-btn,.daily-btn,.path-fix,.portal-go,.focus-action'); if (!b) return;
    const r = b.getBoundingClientRect(); b.style.setProperty('--mx', e.clientX - r.left + 'px'); b.style.setProperty('--my', e.clientY - r.top + 'px'); });

  // icon buttons get a styled tooltip in place of the system one
  $$('.icon-btn[title]').forEach(b => { b.dataset.tip = b.title; b.removeAttribute('title'); });

  // practice: show that a new problem is on its way
  const canvas = $('#practice-canvas');
  if (canvas) {
    let timer; const done = () => { canvas.classList.remove('is-busy'); canvas.removeAttribute('aria-busy'); clearTimeout(timer); };
    $('#view-practice').addEventListener('click', e => { if (!e.target.closest('.practice-pill,#practice-new-btn')) return;
      canvas.classList.add('is-busy'); canvas.setAttribute('aria-busy', 'true'); timer = setTimeout(done, 5000); });
    new MutationObserver(done).observe($('#practice-prompt'), { childList: true, characterData: true, subtree: true });
    new MutationObserver(done).observe($('#practice-title'), { childList: true, characterData: true, subtree: true });
  }

  // answers are written on the overview: if you asked from another page, go to the answer
  new MutationObserver(records => {
    if (current() === 'overview' || !records.some(r => [...r.addedNodes].some(n => n.classList?.contains('t-results-head')))) return;
    window.switchView?.('overview');
    requestAnimationFrame(() => $('#llm-response').scrollIntoView({ behavior: calm ? 'auto' : 'smooth', block: 'start' }));
  }).observe($('#view-overview'), { childList: true, subtree: true });
})();

/* Pages open out of the button you pressed. */
(() => {
  const nav = document.querySelector('.nav'), real = window.switchView;
  if (!nav || !real || !document.startViewTransition || window.sikoraPrefs.calm) return;
  let from = null;
  nav.addEventListener('click', e => { from = e.target.closest('button[data-view]'); }, true);
  window.switchView = name => {
    const b = from; from = null;                          // only navigation clicks: code that scrolls straight after needs it at once
    if (!b || b.dataset.view !== name || b.classList.contains('active')) return real(name);
    const r = b.getBoundingClientRect(), root = document.documentElement;
    root.style.setProperty('--vx', r.x + r.width / 2 + 'px'); root.style.setProperty('--vy', r.y + r.height / 2 + 'px');
    document.startViewTransition(() => real(name));
  };
})();
