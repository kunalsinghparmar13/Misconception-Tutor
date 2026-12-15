/* Progress check page (study.html).
 * Pretest -> practice in Sikora -> posttest -> results. Questions come from POST /api/study/test and each answer
 * goes to POST /api/study/answer. The server grades and keeps the answers; this page never sees what is right,
 * and shows no right/wrong during a test so the test itself does not teach. Results come from GET /api/study/me.
 */
(async () => {
  'use strict';

  const auth = window.tutorAuth || null;
  if (auth) await auth.requireUser();
  const api = auth ? auth.apiFetch : fetch.bind(window);
  // Text is set in English; i18n.js translates it on screen (and again when the language changes).
  const t = (s) => s;
  const $ = (id) => document.getElementById(id);
  const KEY = 'sikora_study_test';   // the test in progress, so a reload resumes it

  const screens = { home: $('st-home'), test: $('st-test'), results: $('st-results') };
  const show = (name) => {
    $('st-loading').hidden = true;
    for (const [k, el] of Object.entries(screens)) el.hidden = k !== name;
    window.scrollTo({ top: 0, behavior: 'smooth' });
  };

  const saveRun = (run) => { try { sessionStorage.setItem(KEY, JSON.stringify(run)); } catch (e) { /* private mode */ } };
  const loadRun = () => { try { return JSON.parse(sessionStorage.getItem(KEY) || 'null'); } catch (e) { return null; } };
  const clearRun = () => { try { sessionStorage.removeItem(KEY); } catch (e) { /* private mode */ } };

  async function getJSON(url, options) {
    const res = await api(url, options);
    let body = {};
    try { body = await res.json(); } catch (e) { /* empty body */ }
    if (!res.ok) throw new Error(body.error || `HTTP ${res.status}`);
    return body;
  }

  // ---------------------------------------------------------------- overview
  let me = { pre: null, post: null };

  async function renderHome() {
    try { me = await getJSON('/api/study/me'); } catch (e) { me = { pre: null, post: null }; }
    const preDone = !!(me.pre && me.pre.answered >= 6);
    const postDone = !!(me.post && me.post.answered >= 6);
    $('step-pre').classList.toggle('is-done', preDone);
    $('step-practice').classList.toggle('is-done', postDone);
    $('step-post').classList.toggle('is-done', postDone);
    $('badge-pre').textContent = preDone ? t('Done') : '';
    $('badge-post').textContent = postDone ? t('Done') : '';
    $('btn-pre').textContent = preDone ? t('Retake pretest') : t('Start pretest');
    $('btn-pre').classList.toggle('st-ghost', preDone);
    $('btn-post').disabled = !preDone;
    $('btn-post').textContent = postDone ? t('Retake posttest') : t('Start posttest');
    $('btn-results').disabled = !(preDone && postDone);
    $('st-note').textContent = !preDone ? t('Start with the pretest. It takes about 3 minutes.')
      : !postDone ? t('Pretest done. Practise fractions in Sikora, then come back for the posttest.')
        : t('Both tests done. Open your results to see what changed.');
    show('home');
  }

  // ---------------------------------------------------------------- a test
  let run = null;   // { phase, test_id, items:[{id,text}], index }

  async function startTest(phase) {
    const btn = $(phase === 'pre' ? 'btn-pre' : 'btn-post');
    btn.disabled = true;
    try {
      const test = await getJSON('/api/study/test', {
        method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ phase }),
      });
      run = { phase, test_id: test.test_id, items: test.items, index: 0 };
      saveRun(run);
      renderQuestion();
    } catch (e) {
      $('st-note').textContent = t('Could not start the test. Check your connection and try again.');
    } finally {
      btn.disabled = false;
    }
  }

  function renderQuestion() {
    const n = run.items.length;
    const item = run.items[run.index];
    $('test-label').textContent = run.phase === 'pre' ? t('Pretest') : t('Posttest');
    $('test-count').textContent = t('Question {0} of {1}').replace('{0}', run.index + 1).replace('{1}', n);
    $('test-bar').style.width = `${(run.index / n) * 100}%`;
    $('test-question').textContent = item.text;
    $('test-answer').value = '';
    $('test-error').textContent = '';
    show('test');
    $('test-answer').focus();
  }

  async function submit(answer) {
    const next = $('btn-next'), skip = $('btn-skip');
    next.disabled = skip.disabled = true;
    try {
      const res = await api('/api/study/answer', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ item_id: run.items[run.index].id, answer }),
      });
      if (res.status === 404) {   // the key expired (tests last 7 days) or belongs to another sign-in
        clearRun();
        $('test-error').textContent = t('This test has expired. Start it again from the steps.');
        return;
      }
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      run.index += 1;
      if (run.index >= run.items.length) {
        clearRun();
        const finished = run.phase;
        run = null;
        if (finished === 'post') await renderResults(); else await renderHome();
        return;
      }
      saveRun(run);
      renderQuestion();
    } catch (e) {
      $('test-error').textContent = t('Could not save that answer. Try again.');
    } finally {
      next.disabled = skip.disabled = false;
    }
  }

  $('test-form').addEventListener('submit', (ev) => {
    ev.preventDefault();
    const value = $('test-answer').value.trim();
    if (!/^-?\d+(\s+\d+)?(\s*\/\s*\d+)?$|^-?\d*\.\d+$/.test(value)) {
      $('test-error').textContent = t('Write a fraction like 5/12, a whole number, or a mixed number like 1 1/2.');
      return;
    }
    submit(value);
  });
  $('btn-skip').addEventListener('click', () => submit('-'));   // counts as not answered correctly

  // ---------------------------------------------------------------- results
  const pct = (x) => (x == null ? '–' : `${Math.round(x * 100)}%`);

  async function renderResults() {
    try { me = await getJSON('/api/study/me'); } catch (e) { /* keep what we have */ }
    const rows = [
      ['Overall score', 'accuracy', true],
      ['Questions like the practice', 'near_accuracy', true],
      ['New kinds of question (transfer)', 'transfer_accuracy', true],
      ['Answers that show a known mistake', 'misconception_error_rate', false],
    ];
    const box = $('res-rows');
    box.textContent = '';
    for (const [label, key, higherIsBetter] of rows) {
      const pre = me.pre ? me.pre[key] : null;
      const post = me.post ? me.post[key] : null;
      const row = document.createElement('div');
      row.className = 'st-row';
      row.setAttribute('role', 'row');
      const cells = [t(label), pct(pre), pct(post)];
      let change = '–', cls = '';
      if (pre != null && post != null) {
        const d = Math.round((post - pre) * 100);
        change = `${d > 0 ? '+' : ''}${d}`;
        if (d !== 0) cls = (d > 0) === higherIsBetter ? 'st-up' : 'st-down';
      }
      cells.push(change);
      cells.forEach((text, i) => {
        const span = document.createElement('span');
        span.setAttribute('role', i ? 'cell' : 'rowheader');
        span.textContent = text;
        if (i === 3 && cls) span.className = cls;
        row.appendChild(span);
      });
      box.appendChild(row);
    }
    const gain = me.gain;
    $('res-note').textContent = gain == null ? t('Finish both tests to see your change.')
      : gain > 0 ? t('Your score went up after practice. Changes are in percentage points.')
        : gain < 0 ? t('Your score went down this time. Try more practice on the mistakes Sikora found, then retake the posttest.')
          : t('Your score stayed the same. Try more practice on the mistakes Sikora found, then retake the posttest.');
    show('results');
  }

  $('btn-pre').addEventListener('click', () => startTest('pre'));
  $('btn-post').addEventListener('click', () => startTest('post'));
  $('btn-results').addEventListener('click', renderResults);
  $('btn-home').addEventListener('click', renderHome);

  // Resume a test in progress after a reload; otherwise show the steps.
  run = loadRun();
  if (run && run.items && run.index < run.items.length) renderQuestion(); else { run = null; await renderHome(); }
})();
