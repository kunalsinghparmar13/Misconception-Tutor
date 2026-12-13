/* Tutor states and the mistake map. Nothing here is invented: the states are read from what the tutor is really doing
   (agent chips, the error banner, the microphone and voice), and the map only re-arranges sentences the tutor already wrote. */
(() => {
  const root = document.documentElement, $ = (s, r = document) => r.querySelector(s);
  const calm = () => !!window.sikoraPrefs?.calm || matchMedia('(prefers-reduced-motion: reduce)').matches;
  const STATES = {
    idle: 'Ready', listening: 'Listening', thinking: 'Thinking', processing: 'Checking the work',
    explaining: 'Explaining', completed: 'Done', error: 'Needs attention',
  };
  let state = '', holdUntil = 0, lastQuestion = '';

  function pill(host, before) {
    const p = document.createElement('span'); p.id = 'tutor-state'; p.className = 'tutor-state'; p.setAttribute('role', 'status'); p.setAttribute('aria-live', 'polite');
    p.innerHTML = '<i class="orb" aria-hidden="true"></i><b></b>';
    before ? host.insertBefore(p, before) : host.prepend(p); return p;
  }
  function set(next) {
    if (next === state) return; state = next; root.dataset.tutor = next;
    const p = $('#tutor-state'); if (p) { p.dataset.state = next; p.querySelector('b').textContent = STATES[next]; }
    dispatchEvent(new CustomEvent('sikora:tutor-state', { detail: next }));
  }

  // ---------- Sikora: read the state from the agent chips ----------
  function sikoraState() {
    const chips = [...document.querySelectorAll('.t-results .t-chip')].map(c => ({ t: c.textContent.trim().toLowerCase(), c }));
    const banner = $('#result-banner');
    if ((banner && !banner.hidden && banner.textContent.trim()) || chips.some(x => /stopped|retry/.test(x.t))) return 'error';
    const working = chips.filter(x => /working|re-checking|waking|new round/.test(x.t));
    const done = chips.filter(x => /^(done|mastered|round|needs care|none)/.test(x.t));
    const verifying = $('#practice-submit-btn')?.disabled;
    if (working.length) {
      if (chips.some(x => /re-checking/.test(x.t)) || chips.find(x => x.c.closest('.t-card')?.querySelector('[data-agent-title=reviewer]') && /working/.test(x.t))) return 'processing';
      const explainerDone = chips.find(x => x.c.closest('.t-card')?.querySelector('[data-agent-title=explainer]') && /^done/.test(x.t));
      return explainerDone ? 'explaining' : 'thinking';
    }
    if (verifying) return 'processing';
    if (chips.length && done.length === chips.length) return 'completed';
    const input = $('#composer-input');
    if (input && (document.activeElement === input || input.value.trim())) return 'listening';
    return 'idle';
  }
  function initSikora() {
    const meta = $('.compose-meta'); if (!meta) return false;
    pill(meta, meta.firstChild);
    const input = $('#composer-input');
    const grab = () => { if (input?.value.trim()) lastQuestion = input.value.trim(); };
    input?.addEventListener('input', grab);
    input?.addEventListener('keydown', e => { if (e.key === 'Enter' && !e.shiftKey) grab(); }, true);
    $('.send')?.addEventListener('click', grab, true);
    let t; const run = () => { clearTimeout(t); t = setTimeout(() => { const s = sikoraState(); set(s); enhance(); }, 60); };
    new MutationObserver(run).observe(document.body, { subtree: true, childList: true, characterData: true, attributes: true, attributeFilter: ['class', 'hidden', 'disabled'] });
    ['focusin', 'focusout', 'input'].forEach(ev => document.addEventListener(ev, run)); run(); return true;
  }

  // ---------- the mistake map ----------
  const firstSentence = (txt, max = 170) => { const s = (txt || '').replace(/\s+/g, ' ').trim(); const m = s.match(/^(.+?[.!?])(\s|$)/); const out = (m ? m[1] : s); return out.length > max ? out.slice(0, max - 1).trimEnd() + '…' : out; };
  function sections(card) {
    const out = {}; card.querySelectorAll('.t-section').forEach(sec => { const l = sec.querySelector('.t-label')?.textContent.trim(); if (l) out[l] = sec.textContent.replace(l, '').trim(); }); return out;
  }
  function enhance() {
    const title = $('[data-agent-title=explainer]'); const card = title?.closest('.t-card'); if (!card || /right/i.test(title.textContent)) return;
    const body = card.querySelector('.t-body'); if (!body || body.querySelector('.mistake-map')) return;
    const s = sections(body); const idea = s['The idea that tripped you up'], wrong = s['What went wrong'], right = s['How to think about it'];
    if (!wrong || !right) return;
    const steps = [
      lastQuestion && { kind: 'start', label: 'What you wrote', text: lastQuestion.length > 190 ? lastQuestion.slice(0, 189).trimEnd() + '…' : lastQuestion },
      idea && { kind: 'idea', label: 'The idea behind it', text: firstSentence(idea) },
      { kind: 'wrong', label: 'Where it went wrong', text: firstSentence(wrong) },
      { kind: 'right', label: 'The corrected step', text: firstSentence(right) },
    ].filter(Boolean);
    const map = document.createElement('section'); map.className = 'mistake-map'; map.setAttribute('aria-label', 'Mistake map');
    const head = document.createElement('div'); head.className = 'mm-head';
    head.innerHTML = '<h4>Your mistake, step by step</h4><p>These are the tutor\'s own sentences, laid out as a path. Nothing is added.</p>';
    const list = document.createElement('ol'); list.className = 'mm-path';
    steps.forEach((st, i) => { const li = document.createElement('li'); li.className = 'mm-step is-' + st.kind; li.hidden = i > 0; li.innerHTML = '<span class="mm-dot" aria-hidden="true"></span><div><b></b><p></p></div>'; li.querySelector('b').textContent = st.label; li.querySelector('p').textContent = st.text; list.append(li); });
    const bar = document.createElement('div'); bar.className = 'mm-bar';
    const next = document.createElement('button'); next.type = 'button'; next.className = 'mm-next'; next.textContent = 'Show the next step';
    const all = document.createElement('button'); all.type = 'button'; all.className = 'mm-all'; all.textContent = 'Show all';
    const reveal = (n) => { const hidden = [...list.children].filter(x => x.hidden); hidden.slice(0, n).forEach((x, k) => { x.hidden = false; if (!calm()) x.style.animationDelay = k * .12 + 's'; }); const left = [...list.children].some(x => x.hidden); next.hidden = all.hidden = !left; if (left) next.focus({ preventScroll: true }); };
    next.addEventListener('click', () => reveal(1)); all.addEventListener('click', () => reveal(9));
    bar.append(next, all);
    const prac = [...document.querySelectorAll('.t-card')].find(c => /practice for you/i.test(c.querySelector('[data-agent-title]')?.textContent || ''));
    if (prac) { const go = document.createElement('button'); go.type = 'button'; go.className = 'mm-practice'; go.textContent = 'See practice for this'; go.addEventListener('click', () => prac.scrollIntoView({ behavior: calm() ? 'auto' : 'smooth', block: 'center' })); bar.append(go); }
    map.append(head, list, bar); body.prepend(map);
    if (steps.length < 2) { next.hidden = all.hidden = true; }
  }

  // ---------- practice: show the gap between your answer and the expected one (both are real values) ----------
  function gap() {
    const wrap = $('#practice-feedback-wrap'); if (!wrap || wrap.hidden || !wrap.classList.contains('is-fail') || wrap.querySelector('.gap')) return;
    const mine = $('#practice-solution-input')?.value.trim(), exp = wrap.querySelector('.t-muted')?.textContent.trim(); if (!mine || !exp) return;
    const g = document.createElement('div'); g.className = 'gap';
    g.innerHTML = '<div class="gap-a"><small>Your answer</small><pre></pre></div><div class="gap-x" aria-hidden="true">→</div><div class="gap-b"><small>Expected</small><pre></pre></div>';
    g.querySelector('.gap-a pre').textContent = mine; g.querySelector('.gap-b pre').textContent = exp; wrap.querySelector('h4')?.after(g);
  }
  addEventListener('DOMContentLoaded', () => new MutationObserver(gap).observe($('#practice-feedback-wrap') || document.body, { childList: true, attributes: true, subtree: !!$('#practice-feedback-wrap') }));

  // ---------- Humex: same seven states, read from his status line ----------
  function initHumex() {
    const st = $('#state'), meta = st?.parentElement; if (!st) return false;
    const p = pill(meta, st.nextSibling); p.classList.add('on-humex');
    let was = '', timer;
    const read = () => {
      const t = st.textContent, n = $('#notice')?.textContent || '';
      let s = /thinking/i.test(t) ? 'thinking' : /listening/i.test(t) ? 'listening' : /speaking|paused/i.test(t) ? 'explaining' : 'idle';
      if (s === 'idle' && was === 'explaining') { s = 'completed'; clearTimeout(timer); timer = setTimeout(() => set(read2()), 2600); }
      if (s === 'idle' && /unavailable|offline|could not/i.test(n)) s = 'error';
      was = s === 'completed' ? 'idle' : s; set(s);
    };
    const read2 = () => /unavailable|offline|could not/i.test($('#notice')?.textContent || '') ? 'error' : 'idle';
    new MutationObserver(read).observe(st, { childList: true, characterData: true, subtree: true });
    const n = $('#notice'); n && new MutationObserver(() => { if (state === 'idle') set(read2()); }).observe(n, { childList: true, characterData: true, subtree: true });
    read(); return true;
  }
  const boot = () => { if (!(initSikora() || initHumex())) return; };
  document.readyState === 'loading' ? addEventListener('DOMContentLoaded', boot) : boot();
  window.sikoraTutor = { state: () => state, states: Object.keys(STATES) };
})();
