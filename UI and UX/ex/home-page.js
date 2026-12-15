// Home page composer, subject picker and challenge selector (was inline in index.html).
let activeSubject='python', toastTimer;
const input=document.getElementById('composer-input');
function setSubject(subject){activeSubject=subject;document.querySelectorAll('.subject').forEach(card=>{let active=card.dataset.subject===subject;card.classList.toggle('selected',active);card.setAttribute('aria-pressed',active)});input.placeholder=subject==='math'?'Ask about a proof, equation, or step…':'Paste code, a traceback, or describe the bug…';document.getElementById('compose-hint').textContent=subject==='math'?'Mathematics selected · Let’s work through it':'Python & code selected · Let’s trace it';}
function stagePrompt(text){input.value=text;resizeInput();input.focus();document.getElementById('compose-hint').textContent='Starter added · Edit it or send when ready';}
function resizeInput(){input.style.height='auto';input.style.height=Math.min(input.scrollHeight,130)+'px';const sb=document.querySelector('.send');if(sb)sb.classList.toggle('is-empty',!input.value.trim())}
input.addEventListener('input',resizeInput);input.addEventListener('keydown',e=>{if(e.key==='Enter'&&!e.shiftKey&&!e.isComposing){e.preventDefault();sendPrompt()}});
function showToast(message){const t=document.getElementById('toast');t.textContent=message;t.classList.add('show');clearTimeout(toastTimer);toastTimer=setTimeout(()=>t.classList.remove('show'),2600)}
function sendPrompt(){if(!input.value.trim()){input.focus();return}showToast('Your question is ready for Sikora AI.');document.getElementById('compose-hint').textContent='Question prepared · Continue when your tutor is connected';}
const challengeSelector = document.querySelector('.challenge-selector');
const challengePrompts = [...challengeSelector.querySelectorAll('.prompt')];
const challengeCount = challengeSelector.querySelector('.challenge-count');
const challengeControls = challengeSelector.querySelector('.challenge-controls');
let selectedChallenge = 0;

function showChallenge(index) {
  selectedChallenge = (index + challengePrompts.length) % challengePrompts.length;
  challengePrompts.forEach((prompt, position) => {
    prompt.hidden = position !== selectedChallenge;
  });
  const title = challengePrompts[selectedChallenge].querySelector('strong').textContent;
  challengeCount.textContent = `${selectedChallenge + 1} / ${challengePrompts.length} · ${title}`;
}

challengeControls.addEventListener('click', (event) => {
  const control = event.target.closest('[data-challenge-step]');
  if (control) showChallenge(selectedChallenge + Number(control.dataset.challengeStep));
});
challengeSelector.addEventListener('keydown', (event) => {
  if (event.key !== 'ArrowLeft' && event.key !== 'ArrowRight') return;
  event.preventDefault();
  const promptWasFocused = event.target === challengePrompts[selectedChallenge];
  showChallenge(selectedChallenge + (event.key === 'ArrowRight' ? 1 : -1));
  if (promptWasFocused) challengePrompts[selectedChallenge].focus();
});
showChallenge(0);
challengeControls.hidden = false;

resizeInput();
function insertAtCursor(text){input.focus();let a=input.selectionStart,b=input.selectionEnd;input.value=input.value.slice(0,a)+text+input.value.slice(b);input.selectionStart=input.selectionEnd=a+text.length;resizeInput()}

// Buttons on the home page declare what they do with data-* attributes instead of inline onclick
// handlers, so the Content-Security-Policy can forbid inline script. Globals are looked up at click
// time because app.js replaces window.sendPrompt.
document.addEventListener('click', (event) => {
  const el = event.target.closest('[data-go-practice],[data-scroll-to],[data-set-subject],[data-stage],[data-focus],[data-send]');
  if (!el) return;
  if (el.hasAttribute('data-go-practice')) document.querySelector('.nav [data-view=practice]')?.click();
  if (el.dataset.scrollTo) document.querySelector(el.dataset.scrollTo)?.scrollIntoView({ behavior: 'smooth' });
  if (el.dataset.setSubject) window.setSubject(el.dataset.setSubject);
  if (el.dataset.stage) window.stagePrompt(el.dataset.stage);
  if (el.dataset.focus) document.getElementById(el.dataset.focus)?.focus();
  if (el.hasAttribute('data-send')) window.sendPrompt();
});
