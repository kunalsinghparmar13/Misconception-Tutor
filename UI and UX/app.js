/* Sikora AI (Misconception Tutor) - frontend controller for index.html.
 *
 * Talks to the Flask backend. A question runs through four agents (all powered by the
 * fine-tuned model) and each agent's result is rendered as soon as it arrives:
 *   1 Explain  ->  2 Solve  ->  3 Practice  ->  4 Review
 * Everything coming from the server is inserted with textContent / DOM nodes (never innerHTML).
 * Styles for the result cards live in tutor.css.
 */
(async function () {
  'use strict';

  // Signed-in learners only (auth.js). Without Supabase configured the page still works for local testing.
  const auth = window.tutorAuth || null;
  const user = auth ? await auth.requireUser() : null;
  const rawFetch = auth ? auth.apiFetch : fetch.bind(window);
  /** GET requests are retried twice on a network error or a 502/503/504 (short backoff); others are sent once,
   *  because repeating a POST could repeat its effect. */
  async function apiFetch(url, options = {}) {
    const method = String(options.method || 'GET').toUpperCase();
    const attempts = method === 'GET' ? 3 : 1;
    for (let i = 1; ; i++) {
      try {
        const res = await rawFetch(url, options);
        if (i < attempts && [502, 503, 504].includes(res.status)) throw new Error(`HTTP ${res.status}`);
        return res;
      } catch (err) {
        if (i >= attempts || (err && err.name === 'AbortError')) throw err;
        await new Promise((r) => setTimeout(r, 400 * i));
      }
    }
  }

  const MAX_CHARS = 4000;
  const textarea = document.getElementById('composer-input');
  const sendButton = document.querySelector('button[aria-label="Send"]');
  const hint = document.getElementById('compose-hint');
  const modelPill = document.getElementById('model-pill');
  const modelStatus = document.getElementById('model-status');
  const content = document.querySelector('main.content');
  if (!textarea || !sendButton || !content) return;

  let busy = false;
  let currentController = null;
  let currentSessionId = null; // Supabase row for the question on screen
  const history = []; // { question, subject }

  function learnerId() {
    if (user) return user.id;
    try {
      let id = localStorage.getItem('learner_id');
      if (!id) {
        id = 'learner_' + Math.random().toString(36).slice(2, 10);
        localStorage.setItem('learner_id', id);
      }
      return id;
    } catch (e) {
      return 'student_demo';
    }
  }

  /** The subject card the learner picked in index.html ('math' or 'python'), if any. */
  function selectedSubject() {
    const card = document.querySelector('.subject.selected');
    if (!card) return null;
    return card.dataset.subject === 'math' ? 'Mathematics' : 'Python';
  }

  /** Work the subject out from the question itself; the selected card only breaks a tie. */
  function detectSubject(question) {
    const q = question || '';
    const code = [/\bdef\s+\w+\s*\(/, /\bprint\s*\(/, /\bimport\s+\w+/, /```/, /Traceback|Error:/,
      /\bpython\b/i, /\b(list|dict|tuple|recursion|index|loop|variable|function)\b/i, /\n\s{2,}\S/, /\breturn\b/]
      .filter((re) => re.test(q)).length;
    const maths = [/\d+\s*\/\s*\d+/, /[=+\-×÷*^]\s*\d/, /\bx\s*[²^]/, /\b(solve|factor|factori[sz]e|integral|integrate|derivative|fraction|equation|simplify)\b/i, /[∫√π]/]
      .filter((re) => re.test(q)).length;
    if (code > maths) return 'Python';
    if (maths > code) return 'Mathematics';
    return selectedSubject() || 'Mathematics';
  }

  function activeSubject() {
    return selectedSubject() || 'Mathematics';
  }

  function setHint(text) {
    if (hint) hint.textContent = text;
  }

  // ---------------------------------------------------------------- tiny DOM helpers
  function el(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = text;
    return node;
  }

  function inline(text) {
    // `code` and **bold** only; everything else stays literal text.
    const frag = document.createDocumentFragment();
    String(text).split(/(`[^`\n]+`|\*\*[^*\n]+\*\*)/g).forEach((part) => {
      if (!part) return;
      if (part.startsWith('`') && part.endsWith('`') && part.length > 2) {
        frag.appendChild(el('code', 't-inline-code', part.slice(1, -1)));
      } else if (part.startsWith('**') && part.endsWith('**') && part.length > 4) {
        frag.appendChild(el('strong', '', part.slice(2, -2)));
      } else {
        frag.appendChild(document.createTextNode(part));
      }
    });
    return frag;
  }

  // ---------------------------------------------------------------- code colours
  // Colours code the way VS Code's default dark theme does (classes are coloured in tutor.css).
  const PY_CONTROL = new Set(['if', 'elif', 'else', 'for', 'while', 'in', 'return', 'break', 'continue', 'pass',
    'try', 'except', 'finally', 'with', 'as', 'raise', 'yield', 'await', 'async', 'import', 'from', 'del',
    'assert', 'global', 'nonlocal']);
  const PY_KEYWORD = new Set(['def', 'class', 'lambda', 'and', 'or', 'not', 'is', 'None', 'True', 'False', 'self', 'cls']);
  const PY_BUILTIN_TYPES = new Set(['int', 'float', 'str', 'list', 'dict', 'set', 'tuple', 'bool', 'bytes', 'object',
    'Exception', 'ValueError', 'TypeError', 'IndexError', 'KeyError', 'ZeroDivisionError', 'RecursionError']);
  const PY_TOKEN = new RegExp([
    '(#[^\\n]*)',                                                       // 1 comment
    '((?:[rRbBuUfF]{1,2})?(?:"""[\\s\\S]*?(?:"""|$)|\'\'\'[\\s\\S]*?(?:\'\'\'|$)|"(?:\\\\.|[^"\\\\\\n])*"?|\'(?:\\\\.|[^\'\\\\\\n])*\'?))', // 2 string
    '(\\b(?:0[xXoObB][\\da-fA-F_]+|\\d[\\d_]*\\.?\\d*(?:[eE][+-]?\\d+)?|\\.\\d+)[jJ]?\\b)', // 3 number
    '([A-Za-z_]\\w*)',                                                  // 4 name
    '([()[\\]{}])',                                                     // 5 bracket
    '([+\\-*/%=<>!&|^~@:.,;]+)',                                        // 6 operator / punctuation
  ].join('|'), 'g');

  function colourPython(code) {
    const frag = document.createDocumentFragment();
    let last = 0;
    let depth = 0;
    let prevName = '';
    const push = (text, cls) => {
      if (!text) return;
      frag.appendChild(cls ? el('span', cls, text) : document.createTextNode(text));
    };
    for (const m of code.matchAll(PY_TOKEN)) {
      push(code.slice(last, m.index));
      last = m.index + m[0].length;
      const [tok, comment, string, number, name, bracket] = m;
      if (comment) push(comment, 'c-comment');
      else if (string) push(string, 'c-string');
      else if (number) push(number, 'c-number');
      else if (name) {
        const next = code.slice(last).match(/^\s*(\(?)/);
        let cls = 'c-var';
        if (PY_CONTROL.has(name)) cls = 'c-control';
        else if (PY_KEYWORD.has(name)) cls = 'c-keyword';
        else if (prevName === 'class' || PY_BUILTIN_TYPES.has(name)) cls = 'c-type';
        else if (prevName === 'def' || (next && next[1] === '(')) cls = 'c-func';
        push(name, cls);
        prevName = name;
        continue;
      } else if (bracket) {
        const opening = '([{'.includes(bracket);
        if (!opening) depth = Math.max(0, depth - 1);
        push(bracket, 'c-bracket' + (depth % 3));
        if (opening) depth += 1;
      } else {
        push(tok, 'c-op');
      }
      prevName = '';
    }
    push(code.slice(last));
    return frag;
  }

  function codeBlock(code) {
    const pre = el('pre', 't-code');
    const inner = el('code');
    inner.appendChild(colourPython(String(code)));
    pre.appendChild(inner);
    return pre;
  }

  function markdown(text) {
    const root = el('div', 't-md');
    const chunks = String(text || '').split(/```[^\n]*\n([\s\S]*?)(?:```|$)/g);
    chunks.forEach((chunk, index) => {
      if (index % 2 === 1) {
        root.appendChild(codeBlock(chunk.replace(/\n$/, '')));
        return;
      }
      let list = null;
      chunk.split('\n').forEach((line) => {
        const heading = line.match(/^\s*#{1,4}\s+(.*)$/);
        const bullet = line.match(/^\s*(?:[-*]|\d+[.)])\s+(.*)$/);
        if (heading) {
          list = null;
          const h = el('h4');
          h.appendChild(inline(heading[1]));
          root.appendChild(h);
        } else if (bullet) {
          if (!list) {
            list = el('ul');
            root.appendChild(list);
          }
          const li = el('li');
          li.appendChild(inline(bullet[1]));
          list.appendChild(li);
        } else if (line.trim()) {
          list = null;
          const p = el('p');
          p.appendChild(inline(line.trim()));
          root.appendChild(p);
        } else {
          list = null;
        }
      });
    });
    return root;
  }

  // ---------------------------------------------------------------- results container
  const results = el('section', 't-results');
  results.id = 'llm-response';
  results.hidden = true;
  const greeting = content.querySelector('.greeting');
  if (greeting) greeting.after(results);
  else content.prepend(results);

  const AGENTS = [
    { key: 'explainer', number: 1, title: 'Why it went wrong', hint: 'Explanation agent' },
    { key: 'solver', number: 2, title: 'The correct answer', hint: 'Solution agent' },
    { key: 'practice', number: 3, title: 'Practice for you', hint: 'Practice agent' },
    { key: 'reviewer', number: 4, title: 'Review', hint: 'Review agent' },
  ];
  let panels = {};

  function buildPanels(question) {
    results.replaceChildren();
    panels = {};
    const head = el('div', 't-results-head');
    head.appendChild(el('div', 'eyebrow', 'YOUR QUESTION'));
    head.appendChild(el('p', 't-question', question));
    const close = el('button', 't-link', 'Clear');
    close.type = 'button';
    close.addEventListener('click', resetResults);
    head.appendChild(close);
    results.appendChild(head);
    const banner = el('div', 't-banner');
    banner.id = 'result-banner';
    banner.hidden = true;
    results.appendChild(banner);
    AGENTS.forEach((agent) => {
      const card = el('div', 't-card');
      const top = el('div', 't-card-head');
      const left = el('div', 't-card-title');
      left.appendChild(el('span', 't-num', String(agent.number)));
      const titleText = el('span', '', agent.title);
      titleText.dataset.agentTitle = agent.key;
      left.appendChild(titleText);
      const chip = el('span', 't-chip', 'Waiting');
      top.appendChild(left);
      top.appendChild(chip);
      const body = el('div', 't-body t-muted', agent.hint + ' will appear here.');
      card.appendChild(top);
      card.appendChild(body);
      results.appendChild(card);
      panels[agent.key] = { card, chip, body };
    });
    results.hidden = false;
  }

  function resetResults() {
    if (currentController) currentController.abort();
    results.hidden = true;
    results.replaceChildren();
    setHint('Choose a learning path or type your question');
  }

  function setChip(key, label, tone) {
    const chip = panels[key] && panels[key].chip;
    if (!chip) return;
    chip.textContent = label;
    chip.className = 't-chip' + (tone && tone !== 'idle' ? ' is-' + tone : '');
  }

  function showBanner(message, kind) {
    const banner = document.getElementById('result-banner');
    if (!banner) return;
    banner.className = 't-banner' + (kind === 'info' ? ' is-info' : '');
    banner.textContent = message;
    banner.hidden = false;
  }

  function freshBody(key) {
    const body = panels[key].body;
    body.replaceChildren();
    body.className = 't-body';
    return body;
  }

  // ---------------------------------------------------------------- agent renderers
  function labelled(label, text) {
    const wrap = el('div', 't-section');
    wrap.appendChild(el('div', 't-label', label));
    wrap.appendChild(markdown(text));
    return wrap;
  }

  function renderExplanation(data) {
    const body = freshBody('explainer');
    const s = data.sections || {};
    // The exact check proved the learner right: confirm, never frame it as a mistake.
    const titleEl = results.querySelector('[data-agent-title="explainer"]');
    if (titleEl) titleEl.textContent = data.confirmed ? 'Why your answer is right' : 'Why it went wrong';
    const order = data.confirmed ? [
      ['verdict', 'Verdict'],
      ['why_it_works', 'Why it works'],
      ['check_yourself', 'Check yourself'],
    ] : [
      ['misconception', 'The idea that tripped you up'],
      ['what_went_wrong', 'What went wrong'],
      ['why_mistake', 'Why this mistake happens'],
      ['correct_thinking', 'How to think about it'],
      ['check_yourself', 'Check yourself'],
    ];
    const present = order.filter(([key]) => s[key]);
    if (present.length < 2) body.appendChild(markdown(data.text));
    else present.forEach(([key, label]) => body.appendChild(labelled(label, s[key])));
    setChip('explainer', 'Done', 'done');
  }

  // The answer gate: the server keeps the solution until the learner types the right answer.
  function renderGate(data) {
    const body = freshBody('solver');
    body.appendChild(el('p', 't-muted',
      'Read the explanation first. Then type what you think the answer is. The full working opens when you get it right.'));
    const form = el('form', 't-gate');
    const input = el('input', 't-gate-input');
    input.type = 'text';
    input.autocomplete = 'off';
    input.placeholder = 'Type your answer, like 5/12';
    input.setAttribute('aria-label', 'Your answer');
    const button = el('button', 't-gate-btn', 'Check my answer');
    button.type = 'submit';
    form.appendChild(input);
    form.appendChild(button);
    const note = el('p', 't-gate-note');
    note.setAttribute('role', 'status');
    body.appendChild(form);
    body.appendChild(note);
    setChip('solver', 'Your turn', 'warn');
    form.addEventListener('submit', async (e) => {
      e.preventDefault();
      const answer = input.value.trim();
      if (!answer) { note.textContent = 'Type your answer first.'; return; }
      button.disabled = true;
      try {
        const res = await apiFetch('/api/tutor/attempt', {
          method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ gate_id: data.gate_id, answer }),
        });
        const out = await res.json();
        if (!res.ok) { note.textContent = out.error || 'Something went wrong. Try again.'; return; }
        if (out.correct && out.solution) { renderSolution(out.solution); return; }
        note.textContent = out.message || 'Not quite. Try again.';
        input.select();
      } catch (err) {
        note.textContent = 'Could not reach the tutor. Try again.';
      } finally {
        button.disabled = false;
      }
    });
  }

  function renderSolution(data) {
    if (data && data.gated) { renderGate(data); return; }
    const body = freshBody('solver');
    if (data.kind === 'code') {
      if (data.code) body.appendChild(codeBlock(data.code));
      if (data.what_changed) body.appendChild(labelled('What changed', data.what_changed));
      if (data.run) {
        const ok = data.run.success;
        const out = el('div', 't-run' + (ok ? '' : ' is-bad'));
        out.appendChild(el('div', 't-label', ok ? 'Output when this code was actually run' : 'Running this code failed'));
        out.appendChild(el('pre', 't-run-out',
          ok ? ((data.run.stdout || '').trim() || '(no output)') : `${data.run.error_type}: ${data.run.error_message}`));
        body.appendChild(out);
      }
      if (!data.code) body.appendChild(markdown(data.text));
    } else {
      if (data.final_answer) {
        const box = el('div', 't-final');
        box.appendChild(el('div', 't-label', 'Final answer'));
        box.appendChild(el('div', 't-final-value', data.final_answer));
        body.appendChild(box);
      }
      body.appendChild(markdown(data.steps || data.text));
    }
    setChip('solver', 'Done', 'done');
  }

  function renderReview(review) {
    const body = freshBody('reviewer');
    const verdict = review.approved
      ? (review.verified ? 'Checked - the answer and the code match exact computation.' : 'Approved, but some parts could not be machine-verified.')
      : 'Not fully verified - treat the answer with caution.';
    body.appendChild(el('p', 't-verdict', verdict));
    const icons = { pass: '✓', fail: '✕', warn: '!', skip: '–' };
    const list = el('ul', 't-checks');
    (review.checks || []).forEach((check) => {
      const li = el('li');
      li.appendChild(el('span', 't-check-icon is-' + (check.status || 'skip'), icons[check.status] || '•'));
      li.appendChild(el('span', '', check.detail));
      list.appendChild(li);
    });
    body.appendChild(list);
    if (review.model_notes) body.appendChild(labelled('Reviewer model notes', review.model_notes));
    if (review.revisions) body.appendChild(el('p', 't-muted', `${review.revisions} automatic revision(s) were needed.`));
    setChip('reviewer', review.approved ? 'Done' : 'Needs care', review.approved ? 'done' : 'warn');
  }

  // ---- practice ------------------------------------------------------------------------
  function renderPractice(set) {
    const body = freshBody('practice');
    const questions = (set && set.questions) || [];
    if (!questions.length) {
      body.appendChild(el('p', 't-muted', 'The model did not produce usable practice problems this time. Ask again to retry.'));
      setChip('practice', 'None', 'warn');
      return;
    }
    body.appendChild(el('p', 't-muted',
      `Problems built from your question and your mistake (${set.misconception}). Get ${Math.round((set.mastery_threshold || 0.8) * 100)}% of a round right to finish; otherwise you get a new round of different problems.`));
    const rounds = el('div', 't-rounds');
    body.appendChild(rounds);
    renderRound(set, rounds);
    setChip('practice', 'Done', 'done');
  }

  const LEVEL_LABEL = { start: 'Starting level', easier: 'Easier', same: 'Same level, new problems', harder: 'Harder' };

  function renderRound(set, rounds) {
    const section = el('div', 't-round');
    const head = el('div', 't-round-head');
    head.appendChild(el('span', '', `Round ${set.round || 1} · ${LEVEL_LABEL[set.level] || 'Practice'}`));
    const score = el('span', 't-muted', `0 / ${set.questions.length} answered`);
    head.appendChild(score);
    section.appendChild(head);
    if (set.previous) {
      section.appendChild(el('p', 't-muted',
        `Last round: ${set.previous.correct}/${set.previous.total} correct (${Math.round(set.previous.accuracy * 100)}%). These are new problems for the same mistake.`));
    }
    const list = el('div', 't-practice-list');
    set.questions.forEach((q, index) => list.appendChild(practiceCard(q, index, (info) => onGraded(info, section, score, rounds))));
    section.appendChild(list);
    rounds.appendChild(section);
  }

  function onGraded(info, section, score, rounds) {
    if (!info) return;
    score.textContent = `${info.correct} correct, ${info.answered} / ${info.total} answered`;
    if (!info.complete || section.dataset.done) return;
    section.dataset.done = '1';
    const pct = Math.round(info.accuracy * 100);
    if (info.mastered) {
      section.appendChild(el('div', 't-note is-good',
        `Mastered: ${info.correct}/${info.total} correct (${pct}%). You have fixed this misconception - no more practice needed.`));
      setChip('practice', 'Mastered', 'done');
      return;
    }
    const note = el('div', 't-note',
      `${info.correct}/${info.total} correct (${pct}%), below ${Math.round(info.threshold * 100)}%. Making new problems (${(LEVEL_LABEL[info.next_level] || info.next_level).toLowerCase()})...`);
    section.appendChild(note);
    setChip('practice', 'New round...', 'work');
    nextRound(info.set_id, note, rounds);
  }

  async function nextRound(setId, note, rounds) {
    try {
      const res = await apiFetch('/api/practice/next', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ set_id: setId }),
      });
      const payload = await res.json();
      if (!res.ok) throw new Error(payload.error || 'Could not create new problems');
      if (!payload.questions || !payload.questions.length) throw new Error('The model did not produce usable problems');
      note.textContent += ' ready below.';
      renderRound(payload, rounds);
      setChip('practice', `Round ${payload.round}`, 'done');
    } catch (error) {
      note.textContent = `Could not make a new round: ${error.message}. `;
      const retry = el('button', 't-btn', 'Try again');
      retry.type = 'button';
      retry.addEventListener('click', () => {
        retry.remove();
        note.textContent = 'Making new problems...';
        nextRound(setId, note, rounds);
      });
      note.appendChild(retry);
      setChip('practice', 'Retry', 'warn');
    }
  }

  function practiceCard(q, index, onRound) {
    const isCode = q.type === 'code';
    const card = el('div', 't-practice');
    const top = el('div', 't-practice-head');
    top.appendChild(el('span', 't-label', `Practice ${index + 1}`));
    top.appendChild(el('span', q.verified ? 't-verified' : 't-muted',
      q.verified ? '✓ answer machine-verified' : 'answer not machine-verified'));
    card.appendChild(top);
    card.appendChild(el('p', 't-prompt', q.prompt));
    if (isCode && q.code) card.appendChild(codeBlock(q.code));

    const input = el(isCode ? 'textarea' : 'input', 't-input');
    input.placeholder = isCode ? 'Paste your corrected Python code here...' : 'Type your answer, for example 5/12';
    input.setAttribute('aria-label', `Answer for practice ${index + 1}`);
    if (isCode) {
      input.rows = 4;
      input.spellcheck = false;
    } else {
      input.type = 'text';
    }
    card.appendChild(input);

    const row = el('div', 't-practice-row');
    const submit = el('button', 't-btn', 'Check answer');
    submit.type = 'button';
    const verdict = el('span', 't-muted');
    row.appendChild(submit);
    row.appendChild(verdict);
    card.appendChild(row);

    submit.addEventListener('click', async () => {
      if (!input.value.trim()) return;
      submit.disabled = true;
      const old = card.querySelector('[data-solution]');
      if (old) old.remove();
      try {
        const res = await apiFetch('/api/practice/submit', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            session_id: currentSessionId,
            practice_id: q.id,
            subject: q.subject,
            misconception: q.target_misconception,
            answer: input.value,
          }),
        });
        const payload = await res.json();
        if (!res.ok) throw new Error(payload.error || 'Unable to grade this answer');
        verdict.textContent = payload.correct ? 'Correct - this misconception is getting weaker.' : 'Not yet - compare with the solution below.';
        verdict.className = payload.correct ? 't-good' : 't-bad';
        const box = el('div', 't-solution');
        box.setAttribute('data-solution', '1');
        box.appendChild(el('div', 't-label', isCode ? 'Correct code' : 'Correct answer'));
        if (isCode) {
          box.appendChild(codeBlock(payload.correct_code || 'No reference solution available.'));
          if (payload.error) box.appendChild(el('p', 't-bad', `Your code failed: ${payload.error}`));
          else if (payload.your_output !== undefined && !payload.correct) {
            box.appendChild(el('p', 't-muted', `Your output: ${payload.your_output || '(nothing)'}  |  expected: ${payload.expected_output || '(nothing)'}`));
          }
        } else {
          box.appendChild(el('p', 't-final-inline', payload.correct_answer || ''));
        }
        if (payload.explanation) box.appendChild(el('p', 't-muted', payload.explanation));
        card.appendChild(box);
        if (onRound && payload.round) onRound(payload.round);
        if (payload.xp && payload.xp.xp_earned) {
          showXpToast(payload.xp.xp_earned, 'Practice correct ⭐');
        }
        loadGamificationProfile();
      } catch (error) {
        verdict.textContent = `Could not grade: ${error.message}`;
        verdict.className = 't-bad';
      } finally {
        submit.disabled = false;
      }
    });
    return card;
  }

  // ---------------------------------------------------------------- stream handling
  function handleEvent(event, state) {
    switch (event.event) {
      case 'waking':
        showBanner('Waking up your tutor model on AWS. It sleeps when nobody is using it, so the first question takes about 2-3 minutes. Your question will run as soon as it is ready.', 'info');
        setChip('explainer', 'Waking model...', 'work');
        if (panels.explainer) panels.explainer.body.textContent = 'Starting the GPU server...';
        setHint('Waking the model · about 2-3 minutes');
        setPill('starting');
        break;
      case 'awake': {
        const banner = document.getElementById('result-banner');
        if (banner) banner.hidden = true;
        setHint('Your tutor is working through it…');
        setPill('ready');
        break;
      }
      case 'agent_start':
        setChip(event.agent, 'Working...', 'work');
        if (panels[event.agent]) panels[event.agent].body.textContent = 'The model is writing this part...';
        break;
      case 'revision':
        setChip(event.agent, 'Re-checking...', 'work');
        break;
      case 'agent_result':
        if (event.agent === 'explainer') renderExplanation(event.data);
        else if (event.agent === 'solver') renderSolution(event.data);
        else if (event.agent === 'practice') renderPractice(event.data);
        else if (event.agent === 'reviewer') renderReview(event.data);
        break;
      case 'complete':
        state.result = event.result;
        addFeedback(event.result);
        break;
      case 'error':
        state.error = event;
        break;
      default:
        break;
    }
  }

  function addFeedback(result) {
    if (!result || (!result.sample_id && !result.training_example_id)) return;
    const wrap = el('div', 't-feedback');
    wrap.appendChild(document.createTextNode('Was this helpful?'));
    ['helpful', 'unhelpful'].forEach((value) => {
      const b = el('button', 't-btn is-ghost', value === 'helpful' ? '👍' : '👎');
      b.type = 'button';
      b.setAttribute('aria-label', value === 'helpful' ? 'Helpful' : 'Not helpful');
      b.addEventListener('click', async () => {
        b.disabled = true;
        try {
          await apiFetch('/api/llm/feedback', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ sample_id: result.sample_id, training_example_id: result.training_example_id, feedback: value }),
          });
          if (auth) auth.saveFeedback(currentSessionId, value);
          wrap.textContent = 'Thanks for the feedback.';
        } catch (e) { b.disabled = false; }
      });
      wrap.appendChild(b);
    });
    results.appendChild(wrap);
  }

  async function readStream(response, state) {
    if (!response.body || !response.body.getReader) {
      (await response.text()).split('\n').filter(Boolean).forEach((line) => handleEvent(JSON.parse(line), state));
      return;
    }
    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let buffer = '';
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      let newline;
      while ((newline = buffer.indexOf('\n')) >= 0) {
        const line = buffer.slice(0, newline).trim();
        buffer = buffer.slice(newline + 1);
        if (line) handleEvent(JSON.parse(line), state);
      }
    }
    if (buffer.trim()) handleEvent(JSON.parse(buffer.trim()), state);
  }

  function stopPanels() {
    AGENTS.forEach((a) => {
      const chip = panels[a.key] && panels[a.key].chip;
      if (chip && (chip.textContent === 'Working...' || chip.textContent === 'Waiting')) {
        setChip(a.key, 'Stopped', 'warn');
        panels[a.key].body.textContent = 'Not generated because the tutor stopped.';
      }
    });
  }

  async function ask() {
    const question = textarea.value.trim().slice(0, MAX_CHARS);
    if (!question) { textarea.focus(); return; }
    if (busy) return;
    const subject = detectSubject(question);
    currentSessionId = null;
    textarea.value = '';
    textarea.dispatchEvent(new Event('input')); // index.html resizes the box and greys out Send
    setBusy(true);
    buildPanels(question);
    results.scrollIntoView({ behavior: 'smooth', block: 'start' });
    setHint('Your tutor is working through it…');
    currentController = new AbortController();
    const state = { result: null, error: null };
    try {
      let finalQuestion = question;
      if (attachedContext && attachedContext.content) {
        finalQuestion = `[Context File: ${attachedContext.filename}]\n${attachedContext.content}\n\n[Learner Question]:\n${question}`;
      }
      const response = await apiFetch('/api/tutor/stream', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          question: finalQuestion,
          subject,
          mode: 'diagnostic',
          learner_id: learnerId(),
          language: getTeachingLanguage(),
        }),
        signal: currentController.signal,
      });
      if (!response.ok) {
        let payload = {};
        try { payload = await response.json(); } catch (e) { /* not JSON */ }
        const err = new Error(payload.error || payload.answer || `The server answered with an error (${response.status}).`);
        err.fromServer = response.status < 500; // e.g. an empty or refused question: show the message as is
        throw err;
      }
      await readStream(response, state);
      if (state.error) {
        const offline = state.error.status === 'model_unavailable';
        showBanner(offline
          ? `Your tutor model is offline, so nothing was generated. ${state.error.message || ''}`
          : (state.error.message || 'Something went wrong.'));
        stopPanels();
        setHint('The tutor stopped · Try again in a minute');
      } else if (state.result) {
        history.unshift({ question, subject, created_at: new Date().toISOString() });
        renderHistory();
        const r = state.result;

        // The server saved this session once, under r.session_id; saving it again here would duplicate it.
        currentSessionId = r.session_id || null;
        if (r.requested_language && r.localized === false) {
          showToast('The tutor could not translate this answer right now, so it is shown in English.');
        }
        setHint('Done · Ask a follow-up or try the practice problems');
        loadProgress(true);
        loadGamificationProfile();
        renderExplainBackCard(r.misconception || 'Diagnosed concept', subject, currentSessionId,
          Boolean(r.agents && r.agents.explanation && r.agents.explanation.confirmed));
      }
    } catch (error) {
      if (error.name !== 'AbortError') {
        showBanner(error.fromServer ? error.message : `Service unavailable: ${error.message}`);
        stopPanels();
        setHint(error.fromServer ? 'Edit your question and send it again' : 'Could not reach the tutor');
      }
    } finally {
      setBusy(false);
      refreshBackendStatus();
    }
  }

  function setBusy(value) {
    busy = value;
    sendButton.disabled = value;
    sendButton.classList.toggle('is-busy', value);
  }

  // ---------------------------------------------------------------- sidebar + status
  function renderHistory() {
    const box = document.querySelector('.recent');
    const rightList = document.getElementById('recent-questions-list');
    if (!history.length) return;
    const restage = (item) => {
      window.switchView('overview');
      textarea.value = item.question;
      textarea.dispatchEvent(new Event('input'));
      textarea.focus();
    };
    if (box) {
      box.replaceChildren();
      history.slice(0, 8).forEach((item) => {
        const b = el('button', '', item.question.split('\n')[0]);
        b.type = 'button';
        b.title = item.question;
        b.addEventListener('click', () => restage(item));
        box.appendChild(b);
      });
    }
    if (rightList) {
      rightList.replaceChildren();
      history.slice(0, 3).forEach((item) => {
        const row = el('button', 'session');
        row.type = 'button';
        const text = el('span');
        text.appendChild(el('strong', '', item.question.split('\n')[0].slice(0, 60)));
        const when = item.created_at ? new Date(item.created_at) : null;
        text.appendChild(el('small', '', [item.subject, when && !isNaN(when) ? when.toLocaleDateString() : ''].filter(Boolean).join(' · ')));
        row.appendChild(text);
        row.addEventListener('click', () => restage(item));
        rightList.appendChild(row);
      });
    }
  }

  async function loadRecentSessions() {
    try {
      const res = await apiFetch(`/api/learner/sessions?learner_id=${encodeURIComponent(learnerId())}&limit=8`);
      const data = await res.json();
      if (data && data.sessions && data.sessions.length) {
        history.length = 0;
        data.sessions.forEach((s) => history.push({ question: s.question, subject: s.subject, created_at: s.created_at }));
        renderHistory();
      }
    } catch (e) {}
  }

  let lastModelState = null;
  const PILL_TEXT = {
    ready: 'Sikora ready',
    sleeping: 'Sleeping · wakes on your question',
    starting: 'Waking up…',
    offline: 'Tutor offline',
  };

  function setPill(state, title) {
    if (!modelStatus) return;
    modelStatus.textContent = PILL_TEXT[state] || PILL_TEXT.offline;
    if (modelPill) {
      modelPill.classList.toggle('is-offline', state === 'offline');
      modelPill.classList.toggle('is-waking', state === 'sleeping' || state === 'starting');
      if (title !== undefined) modelPill.title = title;
    }
  }

  /** Opening the tutor starts a sleeping model, so it is often ready by the time a question is typed. */
  async function wakeModelEarly() {
    if (lastModelState !== 'sleeping' && lastModelState !== 'starting') return;
    try {
      const res = await apiFetch('/api/model/wake', { method: 'POST' });
      const body = await res.json();
      if (body.status === 'starting' || body.status === 'pending') setPill('starting');
    } catch (e) { /* the question itself will wake it */ }
  }

  async function refreshBackendStatus() {
    if (!modelStatus) return;
    try {
      const res = await fetch('/api/backend-status', { cache: 'no-store' });
      const s = await res.json();
      const agents = s.agents || {};
      const isOnline = s.status === 'online';
      const state = (isOnline && (s.llmLoaded || s.modelState === 'ready' || s.liveAiEnabled)) ? 'ready' : (s.modelState || 'offline');
      setPill(state, state === 'ready' ? String(s.model || 'Sikora Cognitive Math Engine').split(' - ')[0] : (agents.error || s.llmError || ''));
      // Model server reports where it runs: say "GPU" (or warn about CPU) and keep the details in the tooltip.
      const rt = agents.runtime || {};
      if (state === 'ready' && rt.device) {
        const onGpu = String(rt.device).startsWith('cuda');
        modelStatus.textContent = `${PILL_TEXT.ready} · ${onGpu ? 'GPU' : 'CPU (slow)'}`;
        if (modelPill) {
          modelPill.title = [s.model, rt.fine_tuned ? `fine-tuned (${rt.adapter || 'LoRA'}, ${rt.lora_layers} LoRA layers)` : 'base model only, no fine-tune',
            rt.gpu ? `${rt.gpu}, ${rt.gpu_memory_gb} GB in use` : rt.device].filter(Boolean).join(' · ');
        }
      }
      lastModelState = state;
    } catch (e) {
      modelStatus.textContent = 'Server unreachable';
      if (modelPill) modelPill.classList.add('is-offline');
    }
  }

  async function loadAccount() {
    const nameEl = document.getElementById('profile-name');
    const avatar = document.getElementById('profile-avatar');

    if (!auth || !user) {
      if (nameEl) {
        nameEl.textContent = 'Learner';
        nameEl.title = `Local ID: ${learnerId()}`;
      }
      if (avatar) avatar.textContent = 'AI';
      const box = document.querySelector('.recent');
      if (box && !box.children.length) {
        box.appendChild(el('p', 't-muted t-recent-empty', 'Your questions will appear here.'));
      }
      return;
    }

    const p = await auth.profile(user);
    if (nameEl) {
      nameEl.textContent = p.name || 'Learner';
      nameEl.title = p.email || '';
    }
    if (avatar) {
      const parts = (p.name || 'Learner').trim().split(/\s+/);
      avatar.textContent = ((parts[0] || '?')[0] + (parts.length > 1 ? parts[parts.length - 1][0] : '')).toUpperCase();
    }
    ['sign-out', 'sign-out-top'].forEach((id) => {
      const button = document.getElementById(id);
      if (button) button.addEventListener('click', () => auth.signOut());
    });
    // Recent questions come from loadRecentSessions() (one request for both lists).
  }

  // ==========================================================================
  // New Feature Modules: View Router, Library, Practice Lab, Progress, Context
  // ==========================================================================

  // 1) View Router
  window.switchView = function (viewName) {
    const views = ['overview', 'library', 'practice', 'progress'];
    views.forEach((v) => {
      const elView = document.getElementById('view-' + v);
      if (elView) elView.hidden = (v !== viewName);
    });

    const navBtns = document.querySelectorAll('.nav button');
    navBtns.forEach((b) => {
      const isTarget = b.dataset.view === viewName;
      b.classList.toggle('active', isTarget);
    });

    const crumb = document.querySelector('.crumb b');
    if (crumb) {
      const titles = {
        overview: 'Overview',
        library: 'My library',
        practice: 'Practice',
        progress: 'Progress'
      };
      crumb.textContent = titles[viewName] || 'Workspace';
    }

    if (viewName === 'library') loadLibrary();
    else if (viewName === 'practice') loadPractice();
    else if (viewName === 'progress') loadProgress();
  };

  // 2) Study Library
  let cachedSessions = [];
  let currentLibFilter = 'all';

  async function loadLibrary() {
    const grid = document.getElementById('lib-grid');
    if (!grid) return;
    grid.innerHTML = '<div class="lib-empty">Loading study library…</div>';
    try {
      const res = await apiFetch(`/api/learner/sessions?learner_id=${encodeURIComponent(learnerId())}&limit=50`);
      const data = await res.json();
      cachedSessions = data.sessions || [];
      renderLibraryCards();
    } catch (e) {
      grid.innerHTML = '<div class="lib-empty">Could not load study library.</div>';
    }
  }

  function renderLibraryCards() {
    const grid = document.getElementById('lib-grid');
    const searchInput = document.getElementById('lib-search-input');
    const q = searchInput ? searchInput.value.toLowerCase().trim() : '';
    if (!grid) return;

    let filtered = cachedSessions.filter((s) => {
      if (currentLibFilter === 'math' && s.subject.toLowerCase() !== 'mathematics') return false;
      if (currentLibFilter === 'python' && !s.subject.toLowerCase().includes('python')) return false;
      if (q) {
        const text = (s.question + ' ' + (s.misconception || '')).toLowerCase();
        if (!text.includes(q)) return false;
      }
      return true;
    });

    grid.replaceChildren();
    if (!filtered.length) {
      grid.appendChild(el('div', 'lib-empty', q ? 'No sessions match your search query.' : 'No saved sessions in this category yet.'));
      return;
    }

    filtered.forEach((item) => {
      const card = el('div', 'lib-card');
      const main = el('div', 'lib-card-main');
      const meta = el('div', 'lib-meta');
      const isMath = item.subject.toLowerCase() === 'mathematics';
      meta.appendChild(el('span', 'lib-tag ' + (isMath ? 'math' : 'python'), isMath ? 'Mathematics' : 'Python'));
      meta.appendChild(el('span', 'lib-date', item.created_at ? new Date(item.created_at).toLocaleDateString(undefined, { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' }) : ''));
      main.appendChild(meta);

      const h3 = el('h3', 'lib-question', item.question);
      h3.title = item.question;
      main.appendChild(h3);

      if (item.misconception) {
        main.appendChild(el('p', 'lib-misconception', 'Key slip: ' + item.misconception));
      }
      card.appendChild(main);

      const actions = el('div', 'lib-actions');
      const revisitBtn = el('button', 'lib-btn primary', 'Revisit');
      revisitBtn.type = 'button';
      revisitBtn.addEventListener('click', () => revisitSession(item));
      actions.appendChild(revisitBtn);

      const delBtn = el('button', 'lib-btn danger', 'Delete');
      delBtn.type = 'button';
      delBtn.addEventListener('click', () => deleteSession(item.id));
      actions.appendChild(delBtn);

      card.appendChild(actions);
      grid.appendChild(card);
    });
  }

  async function deleteSession(sessionId) {
    if (!confirm('Are you sure you want to delete this study session from your library?')) return;
    try {
      await apiFetch(`/api/learner/sessions/${encodeURIComponent(sessionId)}?learner_id=${encodeURIComponent(learnerId())}`, {
        method: 'DELETE'
      });
      cachedSessions = cachedSessions.filter(s => s.id !== sessionId);
      renderLibraryCards();
      showToast('Session deleted from library.');
      loadRecentSessions();
    } catch (e) {
      showToast('Failed to delete session.');
    }
  }

  function revisitSession(session) {
    window.switchView('overview');
    textarea.value = session.question;
    textarea.dispatchEvent(new Event('input'));
    buildPanels(session.question);
    results.scrollIntoView({ behavior: 'smooth', block: 'start' });

    if (session.result) {
      const r = session.result;
      if (r.agents) {
        if (r.agents.explainer) renderExplanation(r.agents.explainer);
        if (r.agents.solver) renderSolution(r.agents.solver);
        if (r.agents.practice) renderPractice(r.agents.practice);
        if (r.agents.reviewer) renderReview(r.agents.reviewer);
      } else if (r.answer) {
        renderExplanation({ sections: { misconception: session.misconception, what_went_wrong: r.answer } });
      }
    }
    setHint('Revisited session loaded · Ask a follow-up or test another approach');
  }

  document.querySelectorAll('.lib-filter-btn').forEach((btn) => {
    btn.addEventListener('click', () => {
      document.querySelectorAll('.lib-filter-btn').forEach(b => b.classList.remove('active'));
      btn.classList.add('active');
      currentLibFilter = btn.dataset.subject || 'all';
      renderLibraryCards();
    });
  });
  const libSearch = document.getElementById('lib-search-input');
  if (libSearch) libSearch.addEventListener('input', renderLibraryCards);

  const seeAllBtn = document.getElementById('see-all-sessions-btn');
  if (seeAllBtn) {
    seeAllBtn.addEventListener('click', () => {
      window.switchView('library');
    });
  }

  // 3) Interactive Practice Lab
  let practiceCatalog = [];
  let currentPracticeTopic = null;
  let currentPracticeProblem = null;

  async function loadPractice() {
    const topicsEl = document.getElementById('practice-topics');
    if (!topicsEl) return;
    try {
      const res = await apiFetch('/api/practice/catalog');
      if (!res.ok) throw new Error('catalog');
      const data = await res.json();
      practiceCatalog = data.categories || [];
      topicsEl.replaceChildren();
      practiceCatalog.forEach((cat) => {
        cat.topics.forEach((topic) => {
          const pill = el('button', 'practice-pill' + (currentPracticeTopic && currentPracticeTopic.id === topic.id ? ' active' : ''), topic.name);
          pill.type = 'button';
          pill.title = topic.description || '';
          pill.addEventListener('click', () => {
            document.querySelectorAll('.practice-pill').forEach(p => p.classList.remove('active'));
            pill.classList.add('active');
            currentPracticeTopic = topic;
            generatePracticeProblem(topic.id);
          });
          topicsEl.appendChild(pill);
        });
      });
      if (!currentPracticeTopic && practiceCatalog[0] && practiceCatalog[0].topics[0]) {
        currentPracticeTopic = practiceCatalog[0].topics[0];
        const firstPill = topicsEl.querySelector('.practice-pill');
        if (firstPill) firstPill.classList.add('active');
        generatePracticeProblem(currentPracticeTopic.id);
      }
    } catch (e) {
      topicsEl.textContent = 'Could not load the practice topics. Check your connection and open this tab again.';
    }
  }

  async function generatePracticeProblem(topicId) {
    const titleEl = document.getElementById('practice-title');
    const promptEl = document.getElementById('practice-prompt');
    const starterWrap = document.getElementById('practice-starter-wrap');
    const starterCode = document.querySelector('#practice-starter code');
    const diffEl = document.getElementById('practice-diff');
    const subtagEl = document.getElementById('practice-subtag');
    const feedbackWrap = document.getElementById('practice-feedback-wrap');
    const solutionInput = document.getElementById('practice-solution-input');

    if (feedbackWrap) feedbackWrap.hidden = true;
    currentPracticeProblem = null;
    try {
      if (promptEl) promptEl.textContent = 'Making a new problem…';
      const res = await apiFetch('/api/practice/generate', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ topic_id: topicId })
      });
      const data = await res.json();
      if (!res.ok || !data.problem) throw new Error(data.error || 'generate');
      const problem = data.problem;
      currentPracticeProblem = problem;
      if (titleEl) titleEl.textContent = problem.title || (currentPracticeTopic ? currentPracticeTopic.name : 'Practice');
      if (subtagEl) subtagEl.textContent = problem.subject || '';
      if (diffEl) diffEl.textContent = problem.difficulty || '';
      if (promptEl) promptEl.textContent = problem.prompt || '';
      if (solutionInput) {
        solutionInput.value = problem.starter_code || '';
        solutionInput.placeholder = problem.subject === 'Python' ? 'Fix the code here…' : 'Type your answer, for example 5/12';
      }
      if (starterWrap && starterCode) {
        starterCode.textContent = problem.starter_code || '';
        starterWrap.hidden = !problem.starter_code;
      }
    } catch (e) {
      if (promptEl) promptEl.textContent = 'Could not make a problem. Please try again.';
    }
  }

  async function verifyPracticeSolution() {
    const solutionInput = document.getElementById('practice-solution-input');
    const feedbackWrap = document.getElementById('practice-feedback-wrap');
    const submitBtn = document.getElementById('practice-submit-btn');
    if (!solutionInput || !currentPracticeProblem) return;
    const answer = solutionInput.value.trim();
    if (!answer) {
      showToast('Please type your solution before checking it.');
      solutionInput.focus();
      return;
    }
    try {
      submitBtn.disabled = true;
      submitBtn.textContent = 'Checking…';
      const res = await apiFetch('/api/practice/verify', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ problem_id: currentPracticeProblem.id, answer })
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.error || 'verify');
      if (feedbackWrap) {
        feedbackWrap.className = 'practice-feedback ' + (data.correct ? 'is-pass' : 'is-fail');
        feedbackWrap.replaceChildren();
        feedbackWrap.appendChild(el('h4', '', data.correct ? '✓ Correct' : '✕ Not yet'));
        feedbackWrap.appendChild(el('p', '', data.feedback));
        if (data.details) feedbackWrap.appendChild(el('pre', 't-muted', data.details));
        if (data.solution) {
          feedbackWrap.appendChild(el('div', 't-label', 'Worked solution'));
          feedbackWrap.appendChild(codeBlock(data.solution));
        }
        if (typeof data.updated_mastery === 'number') {
          feedbackWrap.appendChild(el('div', 'tag', `Mastery of this idea: ${Math.round(data.updated_mastery * 100)}%`));
        }
        feedbackWrap.hidden = false;
      }
      if (data.xp && data.xp.xp_earned) showXpToast(data.xp.xp_earned, 'Practice solved ⭐');
      loadProgress(true);
      loadGamificationProfile();
    } catch (e) {
      showToast(e.message && e.message !== 'verify' ? e.message : 'Could not check your answer right now.');
    } finally {
      submitBtn.disabled = false;
      submitBtn.textContent = 'Verify Solution';
    }
  }

  const practiceSubmitBtn = document.getElementById('practice-submit-btn');
  if (practiceSubmitBtn) practiceSubmitBtn.addEventListener('click', verifyPracticeSolution);

  const practiceNewBtn = document.getElementById('practice-new-btn');
  if (practiceNewBtn) {
    practiceNewBtn.addEventListener('click', () => {
      if (currentPracticeTopic) generatePracticeProblem(currentPracticeTopic.id);
    });
  }

  // 4) Learning Analytics & Progress Dashboard
  const graph = document.getElementById('progress-graph');
  const graphTabs = document.querySelectorAll('[data-progress-graph]');
  let graphData;
  let graphMode = 'mastery';
  let graphStatus = 'Loading progress…';

  function renderProgressGraph() {
    if (!graph) return;
    graph.textContent = graphStatus;
    if (!graphData) return;

    const mastery = graphMode === 'mastery';
    const bySubject = graphData.bkt_concept_mastery || {};
    const rows = mastery
      ? Object.entries(bySubject).flatMap(([subject, concepts]) =>
          (Array.isArray(concepts) ? concepts : []).map(({ concept, mastery: score }) => ({
            name: (subject === 'python' ? 'Python' : 'Math') + ' · ' + concept,
            value: Math.round(score * 100)
          })))
      : (graphData.top_misconceptions || []).map(({ title, occurrences }) => ({
          name: title, value: Number(occurrences)
        }));
    const valid = rows.filter(({ name, value }) =>
      name && Number.isFinite(value) && value >= 0 && (!mastery || value <= 100)
    ).sort((a, b) => b.value - a.value);

    if (!valid.length) {
      graph.textContent = mastery ? 'No concept mastery recorded yet.' : 'No recurring mistakes recorded yet.';
      return;
    }

    const max = mastery ? 100 : Math.max(1, valid[0].value);
    const list = el('ul', 'progress-chart');
    list.dataset.mode = graphMode;
    valid.forEach(({ name, value }) => {
      const item = el('li');
      const caption = el('div', 'progress-chart-caption');
      caption.append(el('strong', '', name), el('span', '', mastery ? value + '%' : String(value)));
      const track = el('div', 'progress-chart-track');
      track.setAttribute('aria-hidden', 'true');
      const fill = el('span', 'progress-chart-fill');
      fill.style.width = (value / max * 100) + '%';
      track.append(fill);
      item.append(caption, track);
      list.append(item);
    });
    graph.replaceChildren(list);
  }

  graphTabs.forEach(button => button.addEventListener('click', () => {
    graphMode = button.dataset.progressGraph;
    graphTabs.forEach(tab => tab.setAttribute('aria-pressed', String(tab === button)));
    renderProgressGraph();
  }));

  // One dashboard request feeds the Progress view, the XP / streak header and the daily challenge.
  // Calls made while a request is in flight share it instead of sending another.
  let progressInFlight = null;
  function loadProgress(background = false) {
    if (!progressInFlight) {
      progressInFlight = loadProgressOnce(background).finally(() => { progressInFlight = null; });
    }
    return progressInFlight;
  }

  async function loadProgressOnce(background) {
    try {
      const res = await apiFetch('/api/learner/dashboard');
      if (!res.ok) throw new Error('Progress request failed');
      const data = await res.json();
      if (!data) throw new Error('Progress response was empty');
      graphData = data;
      renderProgressGraph();
      renderNudge(data.recommended_practice);
      renderRhythm(data.streak && data.streak.week_days);
      renderGamification({
        xp: data.xp,
        streak: { current_streak: data.streak && data.streak.current_streak_days,
                  freezes_available: data.streak && data.streak.freezes_available },
        daily_challenge: data.daily_challenge,
      });

      const gGoal = document.getElementById('stat-weekly-goal');
      const gNote = document.getElementById('stat-weekly-note');
      const gStreak = document.getElementById('stat-streak');
      const gAcc = document.getElementById('stat-accuracy');
      const gSlips = document.getElementById('stat-slips');

      const weekly = data.weekly_goal || {};
      const current = Number(weekly.current) || 0;
      const target = Number(weekly.target) || 6;
      if (gGoal) gGoal.textContent = `${current} / ${target}`;
      if (gNote) gNote.textContent = `${Math.min(100, Math.round((current / target) * 100))}% to weekly goal`;
      if (gStreak) gStreak.textContent = `${Number(data.streak_days) || 0} Days`;
      if (gAcc) gAcc.textContent = typeof data.overall_accuracy === 'number' ? `${Math.round(data.overall_accuracy * 100)}%` : '–';
      if (gSlips) gSlips.textContent = String(Number(data.slips_diagnosed) || 0);

      const railGoalRatio = document.getElementById('rail-goal-ratio');
      const railGoalMeter = document.getElementById('rail-goal-meter');
      const railGoalNote = document.getElementById('rail-goal-note');
      if (railGoalRatio) railGoalRatio.textContent = `${current} / ${target}`;
      if (railGoalMeter) railGoalMeter.style.width = `${Math.min(100, Math.round((current / target) * 100))}%`;
      if (railGoalNote) {
        const left = Math.max(0, target - current);
        railGoalNote.textContent = left === 0 ? 'Goal achieved! Fantastic consistency.' : `${left} more session${left > 1 ? 's' : ''} to hit your goal.`;
      }

      const concepts = data.bkt_concept_mastery || {};
      const fillMastery = (listEl, rows, emptyText) => {
        if (!listEl) return;
        listEl.replaceChildren();
        if (!rows.length) { listEl.appendChild(el('p', 't-muted', emptyText)); return; }
        rows.forEach(c => {
          const row = el('div', 'mastery-row');
          const meta = el('div', 'mastery-meta');
          meta.appendChild(el('strong', '', c.concept));
          meta.appendChild(el('span', '', Math.round(c.mastery * 100) + '%'));
          row.appendChild(meta);
          const meter = el('div', 'mastery-meter');
          const fill = el('div', 'mastery-meter-fill');
          fill.style.width = Math.round(c.mastery * 100) + '%';
          meter.appendChild(fill);
          row.appendChild(meter);
          listEl.appendChild(row);
        });
      };
      fillMastery(document.getElementById('mastery-math-list'), concepts.mathematics || [],
        'Answer a maths practice problem to start tracking this.');
      fillMastery(document.getElementById('mastery-python-list'), concepts.python || [],
        'Fix a Python practice problem to start tracking this.');

      const reviewCard = document.getElementById('review-card');
      const reviewList = document.getElementById('review-list');
      if (reviewCard && reviewList) {
        const due = Array.isArray(data.review_queue) ? data.review_queue : [];
        reviewList.replaceChildren();
        reviewCard.hidden = !due.length;
        due.forEach(c => {
          const item = el('div', 'slip-item');
          item.appendChild(el('strong', '', c.name));
          item.appendChild(el('span', 'slip-badge',
            `${Math.round(c.mastery_percent)}% → ${Math.round(c.retention_percent)}% now`));
          reviewList.appendChild(item);
        });
      }

      const slipsList = document.getElementById('slips-list');
      if (slipsList) {
        slipsList.replaceChildren();
        const topSlips = data.top_misconceptions || [];
        if (!topSlips.length) slipsList.appendChild(el('p', 't-muted', 'No mistakes recorded yet.'));
        topSlips.forEach(s => {
          const item = el('div', 'slip-item');
          const info = el('div');
          info.appendChild(el('strong', '', s.title));
          info.appendChild(el('p', 'lib-misconception', s.rec));
          item.appendChild(info);
          item.appendChild(el('span', 'slip-badge', `${s.occurrences}x slip`));
          slipsList.appendChild(item);
        });
      }
    } catch (e) {
      if (!graphData && graph) {
        graphStatus = 'Progress data is unavailable right now.';
        renderProgressGraph();
      }
    }
  }

  // 5) Notifications Popover
  const notifBtn = document.getElementById('notif-btn');
  const notifPopover = document.getElementById('notif-popover');
  const notifBadge = document.getElementById('notif-badge');
  const notifList = document.getElementById('notif-list');
  const notifClearBtn = document.getElementById('notif-clear-btn');

  async function loadNotifications() {
    try {
      const res = await apiFetch(`/api/notifications?learner_id=${encodeURIComponent(learnerId())}`);
      const data = await res.json();
      if (!data || !data.notifications) return;
      if (notifBadge) {
        notifBadge.hidden = !data.unread_count;
      }
      if (notifList) {
        notifList.replaceChildren();
        if (!data.notifications.length) {
          notifList.appendChild(el('div', 't-muted', 'No notifications right now.'));
          return;
        }
        data.notifications.forEach((item) => {
          const row = el('div', 'notif-item' + (!item.read ? ' unread' : ''));
          const top = el('div', 'notif-item-top');
          top.appendChild(el('span', '', item.type ? item.type.toUpperCase() : 'UPDATE'));
          top.appendChild(el('span', '', item.created_at ? new Date(item.created_at).toLocaleDateString(undefined, { month: 'short', day: 'numeric' }) : ''));
          row.appendChild(top);
          row.appendChild(el('h4', 'notif-item-title', item.title));
          row.appendChild(el('p', 'notif-item-desc', item.message));
          notifList.appendChild(row);
        });
      }
    } catch (e) { /* ignore */ }
  }

  if (notifBtn && notifPopover) {
    notifBtn.addEventListener('click', (e) => {
      e.stopPropagation();
      notifPopover.hidden = !notifPopover.hidden;
      if (!notifPopover.hidden) loadNotifications();
    });
    document.addEventListener('click', (e) => {
      if (!notifPopover.contains(e.target) && !notifBtn.contains(e.target)) {
        notifPopover.hidden = true;
      }
    });
  }

  if (notifClearBtn) {
    notifClearBtn.addEventListener('click', async () => {
      try {
        await apiFetch('/api/notifications/read', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ learner_id: learnerId() })
        });
        if (notifBadge) notifBadge.hidden = true;
        loadNotifications();
        showToast('All notifications marked as read');
      } catch (e) {}
    });
  }

  // 6) Context File Attachment
  let attachedContext = null;
  const attachBtn = document.getElementById('attach-context-btn');
  const fileInput = document.getElementById('context-file-input');
  const attachWrap = document.getElementById('composer-attachments');
  const attachName = document.getElementById('attached-name');
  const attachRemove = document.getElementById('attached-remove');

  if (attachBtn && fileInput) {
    attachBtn.addEventListener('click', () => fileInput.click());
    fileInput.addEventListener('change', async () => {
      const file = fileInput.files[0];
      if (!file) return;
      if (file.size > 512 * 1024) {
        showToast('File too large (max 512 KB)');
        fileInput.value = '';
        return;
      }
      try {
        const formData = new FormData();
        formData.append('file', file);
        formData.append('learner_id', learnerId());
        const res = await apiFetch('/api/context/upload', {
          method: 'POST',
          body: formData,
        });
        const data = await res.json();
        if (data.status === 'ok') {
          attachedContext = {
            filename: data.filename || file.name,
            content: data.content,
            size: data.size,
          };
          if (attachName) attachName.textContent = `${attachedContext.filename} (${Math.round((attachedContext.size || file.size)/1024 * 10)/10} KB)`;
          if (attachWrap) attachWrap.hidden = false;
          showToast(`Attached context: ${attachedContext.filename}`);
        } else {
          showToast(data.error || 'Failed to attach file');
        }
      } catch (err) {
        const reader = new FileReader();
        reader.onload = (e) => {
          attachedContext = {
            filename: file.name,
            content: e.target.result,
            size: file.size,
          };
          if (attachName) attachName.textContent = `${file.name} (${Math.round(file.size/1024*10)/10} KB)`;
          if (attachWrap) attachWrap.hidden = false;
          showToast(`Attached context: ${file.name}`);
        };
        reader.readAsText(file);
      }
      fileInput.value = '';
    });
  }
  if (attachRemove) {
    attachRemove.addEventListener('click', () => {
      attachedContext = null;
      if (attachWrap) attachWrap.hidden = true;
      showToast('Attachment removed');
    });
  }

  // 7) Math Formula Palette
  const mathBtn = document.getElementById('math-palette-btn');
  const mathPalette = document.getElementById('math-palette');
  if (mathBtn && mathPalette) {
    mathBtn.addEventListener('click', (e) => {
      e.stopPropagation();
      mathPalette.hidden = !mathPalette.hidden;
    });
    document.querySelectorAll('.math-sym').forEach((btn) => {
      btn.addEventListener('click', (e) => {
        e.stopPropagation();
        const sym = btn.dataset.sym || btn.textContent;
        if (window.insertAtCursor) window.insertAtCursor(sym);
      });
    });
    document.addEventListener('click', (e) => {
      if (!mathPalette.contains(e.target) && !mathBtn.contains(e.target)) {
        mathPalette.hidden = true;
      }
    });
  }

  // 8) Gamification Engine: XP, Levels, Streaks, Daily Challenge, Explain-It-Back
  let currentDailyProblem = null;

  function showXpToast(amount, message) {
    const toast = el('div', 'xp-toast', `⚡ +${amount} XP · ${message}`);
    document.body.appendChild(toast);
    setTimeout(() => {
      toast.style.transition = 'opacity 0.4s ease, transform 0.4s ease';
      toast.style.opacity = '0';
      toast.style.transform = 'translateY(12px)';
      setTimeout(() => toast.remove(), 400);
    }, 3200);
  }

  /** This week's real study days (from the server's streak calendar). */
  function renderRhythm(days) {
    const week = document.getElementById('rhythm-week');
    const foot = document.getElementById('rhythm-foot');
    if (!week || !Array.isArray(days)) return;
    week.replaceChildren();
    days.forEach((d) => {
      const cell = el('div');
      const mark = el('i', d.active ? 'done' : '', d.active ? '✓' : (d.today ? '•' : '·'));
      cell.append(mark, el('label', '', d.day));
      week.appendChild(cell);
    });
    const n = days.filter((d) => d.active).length;
    if (foot) foot.textContent = n ? `${n} study day${n > 1 ? 's' : ''} this week.` : 'No study days yet this week.';
  }

  /** The adaptive recommendation: weakest concept, or one due for review. */
  function renderNudge(rec) {
    const title = document.getElementById('nudge-title');
    const text = document.getElementById('nudge-text');
    const action = document.getElementById('nudge-action');
    if (!rec || !title || !text || !action) return;
    title.textContent = rec.reason === 'review' ? `Time to review: ${rec.name}` : `Practise: ${rec.name}`;
    text.textContent = rec.reason === 'review'
      ? `You mastered this a while ago (${rec.mastery_percent}%). A quick problem keeps it fresh.`
      : `Your mastery here is ${rec.mastery_percent}%. A few targeted problems will raise it.`;
    action.firstChild.textContent = 'Practise now ';
    action.onclick = () => {
      window.switchView('practice');
      const topic = practiceCatalog.flatMap((c) => c.topics).find((t) => t.id === rec.topic_id);
      if (topic) { currentPracticeTopic = topic; generatePracticeProblem(topic.id); }
    };
  }

  /** XP, streak and the daily challenge are part of the dashboard response, so this shares that request. */
  function loadGamificationProfile() {
    return loadProgress(true);
  }

  function renderGamification(data) {
    try {
      if (!data) return;

      // 1. Streak & Flame
      const streak = data.streak || {};
      const streakCountEl = document.getElementById('top-streak-count');
      const freezeCountEl = document.getElementById('top-freeze-count');
      if (streakCountEl) streakCountEl.textContent = streak.current_streak || 0;
      if (freezeCountEl) freezeCountEl.textContent = `❄️ ${Number(streak.freezes_available) || 0} Freeze`;

      // 2. XP & Level
      const xp = data.xp || {};
      const lvlBadge = document.getElementById('top-level-badge');
      const lvlTitle = document.getElementById('top-level-title');
      const xpMeter = document.getElementById('top-xp-meter');
      const xpNum = document.getElementById('top-xp-num');
      if (lvlBadge) lvlBadge.textContent = `Lv ${xp.level || 1}`;
      if (lvlTitle) lvlTitle.textContent = xp.title || 'Curious Beginner';
      if (xpMeter) xpMeter.style.width = `${Number(xp.progress_percent) || 0}%`;
      if (xpNum) xpNum.textContent = `${xp.total_xp || 0} XP`;

      // 3. Daily Challenge
      const daily = data.daily_challenge || {};
      currentDailyProblem = daily.problem || null;
      const dailyPromptEl = document.getElementById('daily-challenge-prompt');
      const dailyForm = document.getElementById('daily-challenge-form');
      const dailyDone = document.getElementById('daily-challenge-done');

      if (daily.completed) {
        if (dailyForm) dailyForm.hidden = true;
        if (dailyDone) dailyDone.hidden = false;
        if (dailyPromptEl && currentDailyProblem) {
          dailyPromptEl.textContent = `${currentDailyProblem.text || 'Daily problem solved!'} (Solved)`;
        }
      } else {
        if (dailyForm) dailyForm.hidden = false;
        if (dailyDone) dailyDone.hidden = true;
        if (dailyPromptEl) {
          dailyPromptEl.textContent = (currentDailyProblem && currentDailyProblem.text) ? currentDailyProblem.text : 'No challenge available right now.';
        }
      }
    } catch (e) {
      console.warn('Could not show XP and streak:', e);
    }
  }

  // Daily Challenge submission
  const dailySubmitBtn = document.getElementById('daily-challenge-submit-btn');
  if (dailySubmitBtn) {
    dailySubmitBtn.addEventListener('click', async () => {
      const input = document.getElementById('daily-challenge-input');
      const answer = input ? input.value.trim() : '';
      if (!answer) return;

      try {
        dailySubmitBtn.disabled = true;
        dailySubmitBtn.textContent = 'Checking…';
        const res = await apiFetch('/api/daily-challenge/submit', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ answer })
        });
        const data = await res.json();
        if (!res.ok) {
          showToast(data.error || 'Could not submit the daily challenge.');
        } else if (data.correct) {
          if (data.xp_earned) showXpToast(data.xp_earned, 'Daily Challenge Complete! 🔥');
        } else {
          const why = data.explanation && data.explanation.title ? ` It looks like: ${data.explanation.title}.` : '';
          showToast(`Not quite: the answer was ${data.expected_answer}.${why}`);
        }
        loadGamificationProfile();
        loadProgress(true);
      } catch (err) {
        showToast('Could not submit daily challenge.');
      } finally {
        dailySubmitBtn.disabled = false;
        dailySubmitBtn.textContent = 'Submit';
      }
    });
  }

  // Explain It Back Active Recall Card
  function renderExplainBackCard(misconception, subject, sessionId, confirmed = false) {
    let existing = document.getElementById('explain-back-card');
    if (existing) existing.remove();

    const card = el('div', 'explain-back-card');
    card.id = 'explain-back-card';

    const head = el('div', 'explain-back-head');
    const title = el('div', 'explain-back-title', '🎯 Explain It Back · Active Recall');
    const xpPill = el('span', 'explain-xp-pill', 'Earn up to +70 XP & ⭐⭐⭐');
    head.appendChild(title);
    head.appendChild(xpPill);

    // A learner who was right gets asked why their method works, not about a slip they never made.
    const prompt = el('p', 'explain-back-prompt', confirmed
      ? 'Your answer was right. In your own words, why does your method work, and when would it stop working?'
      : `In your own words, why does the slip in "${misconception || 'this concept'}" occur, and what is the exact rule to solve it correctly?`
    );

    const textarea = el('textarea', 'explain-back-textarea');
    textarea.placeholder = 'Explain like you are teaching a friend… (e.g. why denominators must match, or what the base case stops)';

    const actions = el('div', 'explain-back-actions');
    const btn = el('button', 'explain-submit-btn', 'Submit My Explanation');
    actions.appendChild(btn);

    const feedbackBox = el('div', 'explain-feedback-box');
    feedbackBox.hidden = true;

    btn.addEventListener('click', async () => {
      const text = textarea.value.trim();
      if (!text || text.length < 5) {
        showToast('Please write a bit more to explain the concept.');
        return;
      }
      try {
        btn.disabled = true;
        btn.textContent = 'Grading explanation…';
        const res = await apiFetch('/api/explain-back', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            misconception,
            explanation: text,
            subject,
            session_id: sessionId,
            language: getTeachingLanguage(),
          })
        });
        const data = await res.json();
        feedbackBox.replaceChildren();

        // Stars row
        const starsRow = el('div', 'stars-row');
        if (!res.ok) throw new Error(data.error || 'grade');
        const numStars = Number(data.stars) || 0;
        for (let i = 1; i <= 3; i++) {
          const star = el('span', i <= numStars ? 'star-filled' : 'star-empty', '★');
          starsRow.appendChild(star);
        }
        const earned = Number(data.xp_earned) || 0;
        const scoreLabel = el('strong', '', ` ${numStars} of 3 stars` + (earned ? ` · +${earned} XP` : ''));
        starsRow.appendChild(scoreLabel);
        feedbackBox.appendChild(starsRow);

        feedbackBox.appendChild(el('p', 'explain-feedback-text', data.feedback || ''));
        if (data.graded_by === 'rules') {
          feedbackBox.appendChild(el('p', 't-muted', 'Graded with a simple checklist because the tutor model is offline.'));
        }

        feedbackBox.hidden = false;
        btn.hidden = true;
        textarea.disabled = true;

        if (earned) showXpToast(earned, `${numStars}-star explanation ⭐`);
        loadGamificationProfile();
      } catch (err) {
        showToast('Could not grade explanation.');
        btn.disabled = false;
        btn.textContent = 'Submit My Explanation';
      }
    });

    card.appendChild(head);
    card.appendChild(prompt);
    card.appendChild(textarea);
    card.appendChild(actions);
    card.appendChild(feedbackBox);

    results.appendChild(card);
  }

  // 9) Indic Multilingual Language Selector
  function getTeachingLanguage() {
    const sel = document.getElementById('teaching-lang-select');
    return (sel && sel.value) ? sel.value : 'en';
  }

  const langSel = document.getElementById('teaching-lang-select');
  if (langSel) {
    const saved = localStorage.getItem('sikora_teaching_lang');
    if (saved) langSel.value = saved;
    langSel.addEventListener('change', () => {
      localStorage.setItem('sikora_teaching_lang', langSel.value);
      const label = langSel.options[langSel.selectedIndex] ? langSel.options[langSel.selectedIndex].text : langSel.value;
      showToast(`🌐 Teaching language: ${label}`);
    });
  }

  // ---------------------------------------------------------------- wiring
  window.sendPrompt = ask;
  textarea.maxLength = MAX_CHARS;

  loadAccount();
  loadRecentSessions();
  loadNotifications();
  loadProgress(true);
  refreshBackendStatus().then(wakeModelEarly);
  setInterval(() => { if (!document.hidden) refreshBackendStatus(); }, 30000);
})();
