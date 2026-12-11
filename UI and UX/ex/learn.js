/* The two ways of working: maths is drawn, Python is traced. */
(() => {
  const { calm } = window.sikoraPrefs;
  const $ = (s, el = document) => el.querySelector(s);
  const NS = 'http://www.w3.org/2000/svg';

  // subject cards: a curve with its tangent, and a loop running line by line
  const math = $('.subject[data-subject="math"]'), python = $('.subject[data-subject="python"]');
  if (math) {
    const art = document.createElementNS(NS, 'svg'); art.setAttribute('viewBox', '0 0 200 90'); art.setAttribute('class', 'subject-art'); art.setAttribute('aria-hidden', 'true');
    const f = x => 78 - Math.pow((x - 100) / 12, 2), d = x => -2 * (x - 100) / 144;
    art.innerHTML = '<path class="axis" d="M4 78H196M100 6V88"/><path class="curve" d="M' + Array.from({ length: 49 }, (_, i) => 4 + i * 4).map(x => x + ' ' + f(x).toFixed(1)).join(' L') + '"/><line class="tangent"/><circle r="4.5"/>';
    const place = x => { const y = f(x), m = d(x), t = $('.tangent', art); t.setAttribute('x1', x - 34); t.setAttribute('y1', y - 34 * m); t.setAttribute('x2', x + 34); t.setAttribute('y2', y + 34 * m); $('circle', art).setAttribute('cx', x); $('circle', art).setAttribute('cy', y); };
    place(132); math.append(art);
    math.addEventListener('pointermove', e => { const r = math.getBoundingClientRect(); place(16 + Math.min(1, Math.max(0, (e.clientX - r.left) / r.width)) * 168); });
  }
  if (python) {
    const code = document.createElement('code'); code.className = 'subject-code'; code.setAttribute('aria-hidden', 'true');
    ['def fall(n):', '    if n == 0: return', '    print(n)', '    fall(n - 1)'].forEach(line => { const s = document.createElement('span'); s.textContent = line; code.append(s); });
    python.append(code);
    let i = 0, timer;
    python.addEventListener('pointerenter', () => { if (calm) return; timer = setInterval(() => { [...code.children].forEach((s, k) => s.classList.toggle('on', k === i % 4)); i++; }, 420); });
    python.addEventListener('pointerleave', () => { clearInterval(timer); [...code.children].forEach(s => s.classList.remove('on')); });
  }

  // practice workspace: line numbers and Tab for Python, a symbol row for maths
  const view = $('#view-practice'), input = $('#practice-solution-input'); if (!view || !input) return;
  const wrap = document.createElement('div'); wrap.className = 'editor-wrap'; input.before(wrap);
  const gutter = document.createElement('pre'); gutter.className = 'gutter'; gutter.setAttribute('aria-hidden', 'true'); wrap.append(gutter, input);
  const keys = document.createElement('div'); keys.className = 'math-keys'; keys.setAttribute('role', 'group'); keys.setAttribute('aria-label', 'Insert a symbol');
  const hint = document.createElement('small'); hint.className = 'editor-hint'; hint.textContent = 'Tab indents. Press Esc, then Tab, to leave the editor.';
  wrap.after(keys, hint);
  const insert = text => { input.setRangeText(text, input.selectionStart, input.selectionEnd, 'end'); input.dispatchEvent(new Event('input', { bubbles: true })); };
  ['x²', '²', '√', '(', ')', '+', '−', '/', '=', '∫', 'π'].forEach(sym => { const b = document.createElement('button'); b.type = 'button'; b.textContent = sym; b.addEventListener('click', () => { input.focus(); insert(sym === '−' ? '-' : sym); }); keys.append(b); });
  const number = () => { gutter.textContent = Array.from({ length: Math.max(6, input.value.split('\n').length) }, (_, i) => i + 1).join('\n'); gutter.scrollTop = input.scrollTop; };
  input.addEventListener('input', number); input.addEventListener('scroll', () => { gutter.scrollTop = input.scrollTop; }); number();
  let leaving = false;
  input.addEventListener('keydown', e => {
    if (view.dataset.subject !== 'Python') return;
    if (e.key === 'Escape') { leaving = true; return; }
    if (e.key === 'Tab' && !e.shiftKey && !leaving) { e.preventDefault(); insert('    '); }
    leaving = false;
  });
  const apply = pill => { if (!pill) return; view.dataset.subject = /python/i.test(pill.dataset.subject) ? 'Python' : 'Mathematics'; setTimeout(number, 300); };
  view.addEventListener('click', e => apply(e.target.closest('.practice-pill')));
  new MutationObserver(() => apply($('.practice-pill.active', view))).observe(view, { subtree: true, childList: true });
})();
