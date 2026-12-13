const el = id => document.getElementById(id);
const messages = el('messages');
const field = el('message');
const Recognition = window.SpeechRecognition || window.webkitSpeechRecognition;
const viewer = document.querySelector('model-viewer');
let listening = null;
let pending = false;
let puzzle = false;
const history = [];   // {role:'user'|'assistant', content} turns sent back so Humo remembers the problem

viewer.addEventListener('load', () => viewer.parentElement.classList.add('loaded'));
viewer.addEventListener('error', () => viewer.parentElement.classList.remove('loaded'));

// humexVoice (ex/voice.js) owns the status line, the voice on/off button and everything about speaking.
function update() {
  humexVoice.busy(pending, Boolean(listening));
  el('mic').textContent = listening ? '■ Finish recording' : '◉ Microphone';
  el('mic').disabled = pending || !Recognition;
  el('send').disabled = pending;
  for (const button of document.querySelectorAll('[data-start]')) button.disabled = pending;
}

// The model carries two looping ActorCore mocap clips: "Idle" (5.7 s) and "Talk" ("Stand Talk", 28 s, plus lip shapes).
// The arm and finger tracks of "Talk" are presenter gestures (open palms, framing hands, steeple, clasp).
// Don't jump with viewer.currentTime when switching: it rewinds the animation mixer's clock and holds the
// crossfade at "Idle". Each reply instead carries on from where the last one stopped.
function talk(on) {
  if (!viewer.availableAnimations?.includes('Talk')) return;
  const name = on ? 'Talk' : 'Idle';
  if (viewer.animationName === name) return;
  viewer.animationCrossfadeDuration = on ? 300 : 350;
  viewer.animationName = name;
  viewer.play();
}

// Speech: ex/voice.js speaks Humo's reply (studio voice when the server has it, otherwise the browser voice) and
// reports its state. The talking animation follows that state: it plays only while Humo is actually speaking.
// Plain function declarations on purpose: the preview's gestures-demo.js wraps speak() to keep Humo gesturing.
function silence() { humexVoice.stop(); }
function speak(text) { humexVoice.speak(text); }
function warmUp() { humexVoice.unlock(); }
humexVoice.on('state', state => talk(state === 'speaking'));

function add(who, text, note, exampleId) {
  const entry = document.createElement('article');
  const label = document.createElement('b');
  const body = document.createElement('p');
  entry.classList.toggle('user', who === 'You');
  label.textContent = who;
  body.textContent = text;
  entry.append(label, body);
  if (note) {
    const tag = document.createElement('small');
    tag.className = 'reviewed';
    tag.textContent = note;
    entry.append(tag);
  }
  if (exampleId) entry.append(feedbackButtons(exampleId));
  messages.append(entry);
  messages.scrollTop = messages.scrollHeight;
  history.push({role: who === 'You' ? 'user' : 'assistant', content: text});
}

// Thumbs up/down on a reply. Humo learns from real conversations in later training rounds; a thumbs-down keeps
// that turn out of the training data.
function feedbackButtons(exampleId) {
  const row = document.createElement('span');
  row.className = 'feedback';
  for (const [rating, label, title] of [['helpful', '👍', 'This hint helped'], ['unhelpful', '👎', 'This hint did not help']]) {
    const button = document.createElement('button');
    button.type = 'button';
    button.textContent = label;
    button.title = title;
    button.setAttribute('aria-label', title);
    button.onclick = async () => {
      for (const b of row.querySelectorAll('button')) b.disabled = true;
      button.classList.add('chosen');
      try {
        const request = window.tutorAuth?.apiFetch || window.fetch.bind(window);
        await request('/api/humex/feedback', {method: 'POST', headers: {'Content-Type': 'application/json'},
          body: JSON.stringify({example_id: exampleId, rating})});
      } catch { /* feedback is optional; never interrupt the conversation */ }
    };
    row.append(button);
  }
  return row;
}

// What the reviewer did with Humo's draft, shown under the reply.
function reviewNote(review) {
  if (!review) return '';
  if (review.verdict === 'PASS') return '✓ Checked by reviewer';
  if (review.verdict === 'REVISED') return '✓ Improved by reviewer';
  if (review.verdict === 'FALLBACK') return '✓ Reviewer kept the answer hidden';
  return '';
}
function guided(text) {
  const hi = humexVoice.lang.apiLanguage(text) === 'hi';
  if (/puzzle|पहेली/i.test(text)) {
    puzzle = true;
    return hi ? 'तीन डिब्बों में चार-चार पेंसिल हैं। कुल कितनी पेंसिल हैं?' : 'Three boxes each hold four pencils. How many pencils are there altogether?';
  }
  if (puzzle) {
    if (/\b12\b|twelve|बारह|१२/i.test(text)) {
      puzzle = false;
      return hi ? 'सही! तीन बार चार जोड़ने पर बारह होते हैं।' : 'Exactly! Four plus four plus four makes twelve.';
    }
    return hi ? 'चार से शुरू करो। फिर चार दो बार और जोड़ो। कितना हुआ?' : 'Start with four. Add another four for each of the other two boxes. What do you get?';
  }
  if (/study|पढ़/i.test(text)) return hi ? 'कोई सवाल और अपनी पहली कोशिश बताओ। किस कदम पर अटके?' : 'Tell me your study question and the first step you tried. Where did you get stuck?';
  if (/^(hi|hey|hello|नमस्ते)\b/i.test(text)) return hi ? 'नमस्ते! एक छोटी पहेली आज़माएँ?' : 'Hey! Want to try a quick puzzle with me?';
  return hi ? 'अभी मेरा लाइव ट्यूटर उपलब्ध नहीं है। हम एक छोटी पहेली खेल सकते हैं।' : 'My live tutor is unavailable right now. We can still work through the quick puzzle together.';
}

async function send(text) {
  text = text.trim();
  if (!text || pending) return;
  listening?.abort();
  silence();
  const past = history.slice(-10);
  add('You', text);
  field.value = '';
  pending = true;
  el('notice').textContent = '';
  update();
  let reply, note = '', exampleId = null;
  try {
    const request = window.tutorAuth?.apiFetch || window.fetch.bind(window);
    // Humo only gives hints and guiding questions; the server's reviewer checks every reply before it is spoken.
    const response = await request('/api/humex/chat', {
      method:'POST', headers:{'Content-Type':'application/json'},
      signal:AbortSignal.timeout(60000),
      body:JSON.stringify({message:text, history:past, language:humexVoice.lang.apiLanguage(text),
        subject:/python|code|error|def |print\(/i.test(text) ? 'Python' : ''})
    });
    const data = await response.json();
    if (!response.ok || typeof data.reply !== 'string' || !data.reply.trim()) throw new Error();
    reply = data.reply;
    note = reviewNote(data.review);
    exampleId = data.example_id || null;
    puzzle = false;
  } catch {
    reply = guided(text);
    el('notice').textContent = 'Guided demo · Live tutor unavailable';
  }
  pending = false;
  update();
  add('Humo', reply, note, exampleId);
  speak(reply);
}
document.querySelector('form').onsubmit = event => { event.preventDefault(); warmUp(); send(field.value); };
// Enter sends, Shift+Enter adds a new line (same as the main tutor).
field.addEventListener('keydown', event => {
  if (event.key === 'Enter' && !event.shiftKey && !event.isComposing) {
    event.preventDefault();
    document.querySelector('form').requestSubmit();
  }
});
document.querySelectorAll('[data-start]').forEach(button => button.onclick = () => { warmUp(); send(button.dataset.start); });
el('mic').onclick = () => {
  warmUp();
  if (listening) { listening.stop(); return; }
  silence();
  const session = new Recognition();
  session.lang = humexVoice.lang.micLang();
  session.onresult = event => {
    const text = event.results[0][0].transcript;
    listening = null;
    send(text);
  };
  session.onerror = event => {
    if (event.error !== 'aborted') el('notice').textContent = 'Microphone unavailable. Type your message or check browser microphone access.';
  };
  session.onend = () => { if (listening === session) listening = null; update(); };
  try { session.start(); listening = session; } catch { el('notice').textContent = 'Could not start the microphone. You can type below.'; }
  update();
};
if (!Recognition) el('notice').textContent = 'Voice input is unavailable in this browser. You can type a message.';

// Ask the Humex backend whether Humo's model is connected, so learners know if they get the live tutor or the demo.
fetch('/api/humex/health', {signal: AbortSignal.timeout(10000)})
  .then(response => response.json())
  .then(health => {
    if (!health.ready && !el('notice').textContent) el('notice').textContent = 'Guided demo · Humo’s model is offline right now';
  })
  .catch(() => {});
window.addEventListener('pagehide', () => { listening?.abort(); silence(); });
update();
