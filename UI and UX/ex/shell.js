/* Navigation, small motion and the agent relay. Everything here is progressive: the page works without it. */
(() => {
  const { calm, fine } = window.sikoraPrefs;
  const nav = document.querySelector('.nav'), buttons = [...nav.querySelectorAll('button')], ind = nav.querySelector('.nav-ind');
  const crumb = document.querySelector('.crumb b');
  const place = () => { const b = nav.querySelector('.active'); ind.style.setProperty('--w', b.offsetWidth + 'px'); ind.style.setProperty('--x', b.offsetLeft + 'px'); };
  buttons.forEach(b => b.addEventListener('click', () => {
    buttons.forEach(x => { x.classList.toggle('active', x === b); x.toggleAttribute('aria-current', x === b); });
    window.switchView?.(b.dataset.view); crumb.textContent = b.querySelector('span').textContent; place();
    scrollTo({ top: 0, behavior: calm ? 'auto' : 'smooth' });
  }));
  // app.js also switches views (for example "See all"), so follow whichever button it marks active.
  new MutationObserver(place).observe(nav, { subtree: true, attributes: true, attributeFilter: ['class'] });
  addEventListener('resize', place); document.fonts?.ready.then(place); place();

  window.loadSessionByQuery = q => { window.switchView?.('overview'); stagePrompt(q); };
  if (new URLSearchParams(location.search).get('from') === 'code') {      // question handed over from Humex
    const question = sessionStorage.getItem('sikora-code-question');
    if (question) { sessionStorage.removeItem('sikora-code-question'); setSubject('python'); stagePrompt(question); }
  }

  const days = document.querySelectorAll('.week>div i'); days[(new Date().getDay() + 6) % 7]?.classList.add('today');

  // cursor spotlight on cards
  document.querySelectorAll('.subject,.prompt,.daily-challenge-card,.plan-card').forEach(el => el.classList.add('spot'));
  if (fine && !calm) {
    addEventListener('pointermove', e => {
      const card = e.target.closest?.('.spot'); if (!card) return;
      const r = card.getBoundingClientRect(); card.style.setProperty('--mx', e.clientX - r.left + 'px'); card.style.setProperty('--my', e.clientY - r.top + 'px');
    }, { passive: true });
  }
  // headline letters drop into place, with the last word arriving on a bent path. The heading is rebuilt when the
  // interface language changes (ex/i18n.js); Indian scripts drop in word by word, because splitting their letters
  // into separate spans breaks how the letters join.
  const headlines = [...document.querySelectorAll('.chapter h1 span,.chapter h1 em')];
  headlines.forEach(line => { line.dataset.en = line.textContent; });
  const drawHeadlines = () => {
    let i = 0;
    const tr = s => (window.sikoraI18n ? window.sikoraI18n.t(s) : s);
    headlines.forEach(line => {
      const text = tr(line.dataset.en), latin = /^[\x00-\x7F]*$/.test(text);
      line.setAttribute('aria-label', text); line.textContent = '';
      text.split(' ').forEach((word, w) => {
        const bend = line.tagName === 'EM', group = document.createElement('b'); group.className = 'word'; group.ariaHidden = 'true';
        if (w) line.append(' ');
        for (const c of latin ? word : [word]) {
          const s = document.createElement('span'); s.className = 'ch'; s.textContent = c; group.append(s);
          if (!calm) s.animate([{ opacity: 0, transform: `translate(${bend ? 26 : 0}px, .5em) rotate(${bend ? 14 : 0}deg)` }, { opacity: 1, transform: 'none' }],
            { duration: 700, delay: 80 + i++ * (latin ? 32 : 120), easing: 'cubic-bezier(.23,1,.32,1)', fill: 'backwards' });
        }
        line.append(group);
      });
    });
  };
  if (!calm) drawHeadlines();
  addEventListener('sikora:lang', drawHeadlines);

  // Signature: the relay mirrors the real state chips of the four tutor agents as the answer streams in.
  const results = document.getElementById('llm-response') || document.querySelector('.t-results');
  if (results) {
    const names = ['Explain', 'Solve', 'Practise', 'Review'];
    new MutationObserver(() => {
      const cards = [...results.querySelectorAll(':scope > .t-card')]; if (cards.length < 4) return;
      let relay = results.querySelector('.relay');
      if (!relay) {
        relay = document.createElement('div'); relay.className = 'relay'; relay.setAttribute('aria-hidden', 'true');
        relay.innerHTML = '<i></i>' + names.map((n, i) => `<span><b>${i + 1}</b>${n}</span>`).join('');
        cards[0].before(relay);
        results.scrollIntoView({ behavior: calm ? 'auto' : 'smooth', block: 'start' });
      }
      let reached = 0;
      relay.querySelectorAll('span').forEach((node, i) => {
        const chip = cards[i].querySelector('.t-chip'), cls = chip?.className || '';
        const state = cls.includes('is-work') ? 'work' : cls.includes('is-done') ? 'done' : cls.includes('is-warn') ? 'warn' : '';
        if (node.dataset.state !== state) node.dataset.state = state;
        if (state) reached = i;
      });
      const p = String(reached / 3); if (relay.style.getPropertyValue('--p') !== p) relay.style.setProperty('--p', p);
    }).observe(results, { subtree: true, childList: true, attributes: true, attributeFilter: ['class'] });
  }
})();
