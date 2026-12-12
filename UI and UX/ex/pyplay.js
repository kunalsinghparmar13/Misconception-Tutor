/* Python playground for the Practice screen: a real editor (line numbers, highlighting, auto-indent) plus "Run and trace",
   which runs the code in a worker with Pyodide and shows what really happened, step by step. If Python cannot run here,
   it says so. It never shows a made-up result, and it never replaces "Verify Solution". */
(() => {
  const $ = (s, r = document) => r.querySelector(s);
  const ta = $('#practice-solution-input'); if (!ta) return;
  const calm = () => !!window.sikoraPrefs?.calm || matchMedia('(prefers-reduced-motion: reduce)').matches;
  const esc = s => s.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
  const KW = new Set('False None True and as assert async await break class continue def del elif else except finally for from global if import in is lambda nonlocal not or pass raise return try while with yield'.split(' '));
  const BI = new Set('print len range int str float list dict set tuple sum min max abs sorted enumerate zip map filter isinstance type input open bool round reversed any all'.split(' '));

  // ---------- highlighting ----------
  function highlightLine(line) {
    let out = '', i = 0;
    const re = /(#.*$)|("""|'''|"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*')|(\b\d+(?:\.\d+)?\b)|([A-Za-z_]\w*)/y;
    let prevWord = '';
    while (i < line.length) {
      re.lastIndex = i; const m = re.exec(line);
      if (!m) { out += esc(line[i]); i++; continue; }
      const t = m[0];
      if (m[1]) out += `<i class="c">${esc(t)}</i>`;
      else if (m[2]) out += `<i class="s">${esc(t)}</i>`;
      else if (m[3]) out += `<i class="n">${esc(t)}</i>`;
      else if (KW.has(t)) { out += `<i class="k">${esc(t)}</i>`; prevWord = t; i += t.length; continue; }
      else if (prevWord === 'def' || prevWord === 'class') out += `<i class="f">${esc(t)}</i>`;
      else if (BI.has(t)) out += `<i class="b">${esc(t)}</i>`;
      else out += esc(t);
      prevWord = ''; i += t.length;
    }
    return out;
  }

  // ---------- editor shell ----------
  const wrap = document.createElement('div'); wrap.className = 'pe-wrap';
  const gut = document.createElement('div'); gut.className = 'pe-gutter'; gut.setAttribute('aria-hidden', 'true');
  const stack = document.createElement('div'); stack.className = 'pe-stack';
  const hl = document.createElement('pre'); hl.className = 'pe-hl'; hl.setAttribute('aria-hidden', 'true');
  ta.before(wrap); wrap.append(gut, stack); stack.append(hl, ta); ta.setAttribute('wrap', 'off'); ta.spellcheck = false; ta.classList.add('pe-ta');
  let marks = { current: 0, error: 0 };
  function paint() {
    const lines = ta.value.split('\n');
    hl.innerHTML = lines.map((l, i) => `<span class="ln${marks.error === i + 1 ? ' is-error' : ''}${marks.current === i + 1 ? ' is-now' : ''}">${highlightLine(l) || ' '}</span>`).join('\n') + '\n';
    gut.innerHTML = lines.map((_, i) => `<span class="${marks.error === i + 1 ? 'is-error' : marks.current === i + 1 ? 'is-now' : ''}">${i + 1}</span>`).join('');
    sync();
  }
  function sync() { hl.style.transform = `translate(${-ta.scrollLeft}px,${-ta.scrollTop}px)`; gut.style.transform = `translateY(${-ta.scrollTop}px)`; }
  ta.addEventListener('input', () => { marks = { current: 0, error: 0 }; paint(); });
  ta.addEventListener('scroll', sync);
  new MutationObserver(paint).observe(ta, { attributes: true });
  // programmatic value changes (a new practice problem fills the box): poll the value cheaply
  let last = ta.value; setInterval(() => { if (ta.value !== last) { last = ta.value; marks = { current: 0, error: 0 }; paint(); } }, 250);
  // Tab and Esc are already handled by learn.js; this only adds auto-indent after Enter.
  ta.addEventListener('keydown', e => {
    if (!wrap.classList.contains('pe-on') || e.key !== 'Enter' || e.shiftKey || e.isComposing) return;
    const s = ta.selectionStart; if (s !== ta.selectionEnd) return;
    const v = ta.value, ls = v.lastIndexOf('\n', s - 1) + 1, line = v.slice(ls, s), ind = line.match(/^\s*/)[0] + (/:\s*$/.test(line) ? '    ' : '');
    if (ind) { e.preventDefault(); ta.setRangeText('\n' + ind, s, s, 'end'); ta.dispatchEvent(new Event('input', { bubbles: true })); }
  });

  // ---------- run panel ----------
  const panel = document.createElement('section'); panel.className = 'pe-run'; panel.hidden = true; panel.setAttribute('aria-label', 'Run and trace');
  panel.innerHTML = `
    <div class="pe-bar"><button type="button" class="pe-go t-btn">Run and trace</button><button type="button" class="pe-stop t-btn is-ghost" hidden>Stop</button>
      <span class="pe-state" role="status" aria-live="polite" data-s="idle"><i></i><b>Not run yet</b></span>
      <span class="pe-note">Runs in your browser with Python (Pyodide).</span></div>
    <div class="pe-out" hidden><div class="pe-label">Output</div><pre class="pe-stdout"></pre></div>
    <div class="pe-err" hidden role="alert"></div>
    <div class="pe-trace" hidden>
      <div class="pe-ctl"><button type="button" class="pe-prev" aria-label="Previous step">◀</button><button type="button" class="pe-play">Play</button><button type="button" class="pe-next" aria-label="Next step">▶</button>
        <input class="pe-scrub" type="range" min="0" max="0" value="0" aria-label="Step in the run"><span class="pe-pos"></span></div>
      <p class="pe-where" aria-live="polite"></p>
      <div class="pe-cols">
        <div><div class="pe-label">Variables at this step</div><table class="pe-vars"><thead><tr><th>Name</th><th>Type</th><th>Value</th><th>~Bytes</th></tr></thead><tbody></tbody></table><p class="pe-mem"></p></div>
        <div><div class="pe-label">Call stack</div><ol class="pe-stackl"></ol><div class="pe-label">Depth over the run</div><svg class="pe-depth" viewBox="0 0 300 60" preserveAspectRatio="none" role="img" aria-label="Call depth over the run"></svg><p class="pe-rec"></p></div>
      </div>
      <p class="pe-trunc" hidden></p>
    </div>`;
  const anchor = $('.practice-editor-wrap'); anchor.after(panel);
  const q = s => $(s, panel);
  const state = (s, text) => { const el = q('.pe-state'); el.dataset.s = s; el.querySelector('b').textContent = text; };
  let worker = null, timer = null, trace = null, idx = 0, playing = null;

  function ensureWorker() {
    if (worker) return worker;
    worker = new Worker('ex/pytrace-worker.js');
    worker.onmessage = ({ data }) => {
      if (data.type === 'state') {
        state(data.state === 'loading' ? 'loading' : 'running', data.state === 'loading' ? 'Loading the Python runtime (first run only)' : 'Running');
        clearTimeout(timer);
        timer = setTimeout(timeout, data.state === 'loading' ? 90000 : 20000);
      }
      if (data.type === 'result') { clearTimeout(timer); finish(data); }
      if (data.type === 'failed') { clearTimeout(timer); fail(data.message); }
    };
    worker.onerror = e => { clearTimeout(timer); fail(e.message || 'The worker could not start.'); };
    return worker;
  }
  const idle = () => { q('.pe-go').disabled = false; q('.pe-stop').hidden = true; };
  function fail(msg) {
    idle(); worker?.terminate(); worker = null; state('error', 'Python could not run here');
    const e = q('.pe-err'); e.hidden = false; e.replaceChildren();
    const blocked = /content security|wasm|webassembly/i.test(msg || '');
    const b = document.createElement('b'); b.textContent = 'Nothing was run. ';
    e.append(b, blocked ? 'This site\'s security policy does not allow the in-browser Python runtime (WebAssembly), so there is no result to show. The editor still works, and Verify Solution is unaffected.'
      : 'The Python runtime did not load, so there is no result to show. Check your connection and try again.' + (msg ? ` (${msg.slice(0, 120)})` : ''));
  }
  function run() {
    const code = ta.value; if (!code.trim()) { state('error', 'Write some code first'); ta.focus(); return; }
    stop(true); trace = null; marks = { current: 0, error: 0 }; paint();
    ['.pe-out', '.pe-err', '.pe-trace'].forEach(s => q(s).hidden = true);
    q('.pe-go').disabled = true; q('.pe-stop').hidden = false; state('loading', 'Starting');
    ensureWorker().postMessage({ type: 'run', code });
    timer = setTimeout(timeout, 90000);
  }
  function timeout() {
    const loading = q('.pe-state').dataset.s === 'loading'; worker?.terminate(); worker = null; idle(); state('stopped', loading ? 'The runtime did not load' : 'Stopped after 20 seconds');
    const e = q('.pe-err'); e.hidden = false;
    e.textContent = loading ? 'The Python runtime took more than 90 seconds to load, so nothing was run.' : 'The code ran for more than 20 seconds, so it was stopped. Check for a loop that never ends.';
  }
  function stop(quiet) { clearTimeout(timer); clearInterval(playing); playing = null; q('.pe-play').textContent = 'Play'; if (!quiet && worker) { worker.terminate(); worker = null; idle(); state('stopped', 'Stopped'); } }
  q('.pe-go').addEventListener('click', run); q('.pe-stop').addEventListener('click', () => stop(false));

  function finish({ trace: t, stdout }) {
    idle(); trace = t;
    const ok = !t.error;
    state(ok ? 'done' : 'error', ok ? (t.truncated ? 'Finished (trace cut short)' : 'Finished without errors') : `Stopped by ${t.error.type}`);
    q('.pe-out').hidden = false; q('.pe-stdout').textContent = (stdout || '').trim() || '(no output)';
    const e = q('.pe-err');
    if (t.error) { e.hidden = false; e.replaceChildren(); const b = document.createElement('b'); b.textContent = t.error.type + (t.error.line ? ` on line ${t.error.line}` : ''); e.append(b, ': ' + t.error.message); marks.error = t.error.line || 0; paint(); }
    else e.hidden = true;
    const tr = q('.pe-trunc'); tr.hidden = !t.truncated; if (t.truncated) tr.textContent = 'The trace stops at 1,500 steps to stay fast. The code kept running past that point, so later steps are not shown.';
    if (t.steps.length) { q('.pe-trace').hidden = false; const sc = q('.pe-scrub'); sc.max = t.steps.length - 1; go(0); drawDepth(); }
  }
  function go(i) {
    if (!trace) return; idx = Math.max(0, Math.min(trace.steps.length - 1, i)); const s = trace.steps[idx];
    q('.pe-scrub').value = idx; q('.pe-pos').textContent = `Step ${idx + 1} of ${trace.steps.length}`;
    const verb = { line: 'about to run', call: 'called', return: 'returning from', exception: 'raised an error in' }[s.e] || s.e;
    q('.pe-where').textContent = s.l ? `Line ${s.l}: ${verb} ${s.s[s.s.length - 1] || 'main'}${s.e === 'return' ? ' with ' + s.r : ''}${s.x ? ' (' + s.x + ')' : ''}` : 'The program starts';
    marks.current = s.l; paint();
    const rows = Object.entries(s.v); const tb = q('.pe-vars tbody'); tb.replaceChildren();
    if (!rows.length) { const tr = tb.insertRow(); const c = tr.insertCell(); c.colSpan = 4; c.textContent = 'No variables yet'; }
    let bytes = 0; rows.forEach(([k, [type, val, size]]) => { bytes += size; const tr = tb.insertRow(); [k, type, val, size].forEach((x, n) => { const c = tr.insertCell(); c.textContent = x; if (n === 0) c.className = 'pe-name'; }); });
    q('.pe-mem').textContent = rows.length ? `About ${bytes} bytes held by these variables (shallow size, not the whole program).` : '';
    const ol = q('.pe-stackl'); ol.replaceChildren(); s.s.slice().reverse().forEach((n, k) => { const li = document.createElement('li'); li.textContent = n + (k === 0 ? '  (running now)' : ''); ol.append(li); });
    drawDepth(true);
  }
  function drawDepth(onlyMarker) {
    const svg = q('.pe-depth'), steps = trace.steps, max = Math.max(...steps.map(s => s.s.length), 1), W = 300, H = 60, n = Math.max(steps.length - 1, 1);
    const x = i => i / n * W, y = d => H - 4 - (d / max) * (H - 10);
    if (!onlyMarker) {
      const pts = steps.map((s, i) => `${x(i).toFixed(1)},${y(s.s.length).toFixed(1)}`).join(' ');
      svg.innerHTML = `<polyline points="${pts}" fill="none" stroke="currentColor" stroke-width="1.6" vector-effect="non-scaling-stroke"/><line class="mk" y1="0" y2="${H}" stroke="#ff7424" stroke-width="2" vector-effect="non-scaling-stroke"/>`;
      const names = steps.map(s => s.s); const rec = names.some(st => st.length > 1 && new Set(st).size < st.length);
      const peak = Math.max(...steps.map(s => s.s.length));
      q('.pe-rec').textContent = rec ? `Recursion: the same function called itself. Deepest call stack: ${peak}.` : `Deepest call stack: ${peak}.`;
    }
    const mk = svg.querySelector('.mk'); if (mk) { mk.setAttribute('x1', x(idx)); mk.setAttribute('x2', x(idx)); }
  }
  q('.pe-prev').addEventListener('click', () => go(idx - 1)); q('.pe-next').addEventListener('click', () => go(idx + 1));
  q('.pe-scrub').addEventListener('input', e => go(+e.target.value));
  q('.pe-play').addEventListener('click', () => {
    if (playing) { stop(true); return; }
    if (idx >= trace.steps.length - 1) go(0);
    q('.pe-play').textContent = 'Pause'; playing = setInterval(() => { if (idx >= trace.steps.length - 1) { stop(true); return; } go(idx + 1); }, calm() ? 700 : 320);
  });

  // ---------- turn the editor mode on for Python topics only ----------
  let wasOn = null;
  function sync2() {
    const view = $('#view-practice'); const pill = $('.practice-pill.active');
    const on = !!view && !view.hidden && /^py_/.test(pill?.dataset.topic || '');
    if (on === wasOn) return; wasOn = on; wrap.classList.toggle('pe-on', on); panel.hidden = !on; if (on) paint();
  }
  new MutationObserver(sync2).observe(document.body, { subtree: true, attributes: true, attributeFilter: ['class', 'hidden'] }); sync2(); paint();
})();
