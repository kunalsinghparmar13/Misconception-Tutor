/* Humo reads the tutor's answers aloud.
 * Adds a Listen button to the explanation, the solution and the practice feedback, and an opt-in switch that reads
 * each new answer by itself. The switch starts off: sound only plays when the learner asks for it.
 * Speech itself comes from ex/voice.js (studio voice when the server has it, the browser's voice otherwise).
 * Code is not read aloud. Long answers are read up to MAX_CHARS, because the studio voice is billed per character.
 */
(() => {
  'use strict';
  if (!window.humexVoice) return;
  const MAX_CHARS = 1500;
  const store = {
    get(k, d) { try { const v = localStorage.getItem(k); return v == null ? d : v; } catch { return d; } },
    set(k, v) { try { localStorage.setItem(k, v); } catch { /* not remembered in private mode */ } },
  };
  const AUTO = 'humex-autoread';
  let auto = store.get(AUTO, '0') === '1';

  // what to read, and where the Listen button goes
  const TARGETS = [
    { sel: '.t-results .t-card', body: card => card.querySelector('.t-body'), skip: card => !/why it went wrong|why your answer is right|the correct answer/i.test(card.querySelector('[data-agent-title], .t-card-title')?.textContent || '') },
    { sel: '#practice-feedback-wrap', body: n => n, skip: n => n.hidden },
    { sel: '.explain-feedback-box', body: n => n, skip: n => n.hidden },
  ];

  function readable(node) {
    const c = node.cloneNode(true);
    // Block boundaries become sentence breaks, so a heading is never run into the sentence after it.
    // The clone is detached, so read display from the live node: spans styled as blocks count too.
    const live = node.querySelectorAll('*'), cl = c.querySelectorAll('*');
    live.forEach((n, i) => { if (cl[i] && (n.tagName === 'BR' || !/^(inline|contents)/.test(getComputedStyle(n).display))) cl[i].append('\u0001'); });
    c.querySelectorAll('pre, code, button, .t-run, .t-label, .hx-listen, .t-chip, svg, script, style').forEach(n => n.remove());
    let text = c.textContent.split('\u0001').map(t => t.replace(/\s+/g, ' ').replace(/[*_`#>]+/g, '').trim()).filter(Boolean)
      .reduce((a, t) => a ? a + (/[.!?।:;,)]$/.test(a) ? ' ' : '. ') + t : t, '').trim();
    let cut = false;
    if (text.length > MAX_CHARS) {
      const head = text.slice(0, MAX_CHARS), end = Math.max(head.lastIndexOf('. '), head.lastIndexOf('? '), head.lastIndexOf('! '), head.lastIndexOf('।'));
      text = (end > 400 ? head.slice(0, end + 1) : head).trim(); cut = true;
    }
    return { text, cut };
  }

  // ---------------------------------------------------------------- bar
  const bar = document.createElement('div');
  bar.id = 'hx-voicebar'; bar.className = 'hx-voicebar'; bar.setAttribute('role', 'group'); bar.setAttribute('aria-label', 'Humo voice');
  bar.innerHTML = `<button type="button" id="hx-auto" aria-pressed="false"></button>
    <button type="button" id="hx-stop" hidden>■ Stop</button>
    <span id="hx-status" role="status" aria-live="polite"></span>`;
  document.body.appendChild(bar);
  const $ = id => document.getElementById(id);
  // On phones the bar spans the width, so it sits above whichever fixed bottom controls are showing
  // (the nav, the "Ask Sikora" button). Re-checked as they appear and disappear.
  let lastBottom = '';
  function placeBar() {
    let top = innerHeight;
    if (innerWidth <= 640) {
      const list = [...document.querySelectorAll('.nav, .ask-fab')];
      for (let e = document.getElementById('composer-input'); e && e !== document.body; e = e.parentElement) {
        if (getComputedStyle(e).position === 'fixed') { list.push(e); break; }   // the floating composer panel
      }
      list.forEach(e => {
        const cs = getComputedStyle(e);
        if (cs.position !== 'fixed' || cs.display === 'none' || cs.visibility === 'hidden') return;
        const r = e.getBoundingClientRect();
        if (r.width && r.height && r.bottom > innerHeight - 160) top = Math.min(top, r.top);
      });
    }
    const v = Math.max(8, Math.round(innerHeight - top + 8)) + 'px';
    if (v !== lastBottom) { lastBottom = v; bar.style.setProperty('--hx-bar-bottom', v); }
  }
  placeBar(); addEventListener('resize', placeBar); addEventListener('load', placeBar); setInterval(() => { if (!document.hidden) placeBar(); }, 500);
  const label = () => { $('hx-auto').textContent = auto ? '🔊 Humo reads answers: On' : '🔈 Humo reads answers: Off'; $('hx-auto').setAttribute('aria-pressed', String(auto)); };
  label();
  $('hx-auto').onclick = () => { auto = !auto; store.set(AUTO, auto ? '1' : '0'); label(); humexVoice.unlock(); if (!auto) { queue.length = 0; humexVoice.stop(); } else scan(); };
  $('hx-stop').onclick = () => { queue.length = 0; humexVoice.stop(); };

  // ---------------------------------------------------------------- reading
  const queue = [];
  let note = '';
  function status(extra) {
    const s = humexVoice.state();
    $('hx-status').textContent = extra || ({ speaking: 'Humo is speaking', paused: 'Paused', thinking: '', listening: '', error: 'Voice unavailable', idle: '' }[s] || '') || note;
    $('hx-stop').hidden = !(s === 'speaking' || s === 'paused');
  }
  function speakNow(item) {
    note = item.cut ? 'Reading the first part of a long answer.' : '';
    humexVoice.unlock();
    humexVoice.speak(item.text, { force: true });
    status(note);
  }
  humexVoice.on('state', state => {
    status();
    if (state === 'idle' && queue.length) speakNow(queue.shift());
  });

  // ---------------------------------------------------------------- Listen buttons and auto-read
  const seen = new WeakMap();   // node -> text last offered
  function scan() {
    for (const t of TARGETS) {
      document.querySelectorAll(t.sel).forEach(node => {
        if (t.skip(node)) return;
        const body = t.body(node); if (!body) return;
        const { text, cut } = readable(body);
        if (text.length < 12 || /will appear here\.?$/i.test(text)) return;
        let btn = node.querySelector(':scope > .hx-listen') || body.querySelector(':scope > .hx-listen');
        if (!btn) {
          btn = document.createElement('button');
          btn.type = 'button'; btn.className = 'hx-listen'; btn.textContent = '🔊 Listen'; btn.setAttribute('aria-label', 'Listen to this answer');
          (body === node ? node : body).appendChild(btn);
          btn.addEventListener('click', () => { const cur = readable(body); queue.length = 0; speakNow(cur); });
        }
        if (seen.get(node) !== text) {
          seen.set(node, text);
          if (auto) queue.push({ text, cut });
        }
      });
    }
    if (queue.length && humexVoice.state() === 'idle') speakNow(queue.shift());
  }
  let timer = 0;
  new MutationObserver(() => { clearTimeout(timer); timer = setTimeout(scan, 500); })
    .observe(document.body, { childList: true, subtree: true, characterData: true });
  scan();
})();
