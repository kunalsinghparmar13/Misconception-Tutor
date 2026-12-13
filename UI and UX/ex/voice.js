/* Humex voice: states, waveform, controls and language for Humo's speech.
 *
 * Two voices, one interface:
 *   studio  Humo's ElevenLabs voice, played from /api/humex/tts (the key stays on the server). Used only when
 *           /api/humex/voice-health says it is set up. The waveform reads the real audio signal.
 *   browser the browser's own speech engine. Used when the studio voice is not set up or fails. Browsers expose
 *           no audio signal for it, so its waveform follows speech timing and is labelled that way.
 * code.js calls window.humexVoice; everything about speaking lives here.
 */
(() => {
  'use strict';
  const $ = id => document.getElementById(id);
  const store = {
    get(k, d) { try { const v = localStorage.getItem(k); return v == null ? d : v; } catch { return d; } },
    set(k, v) { try { localStorage.setItem(k, v); } catch { /* private mode: the choice just isn't remembered */ } },
  };
  const KEY = { lang: 'humex-lang', vol: 'humex-volume', mute: 'humex-muted', on: 'humex-voice-on' };
  const STATUS = { idle: 'Ready to chat', listening: 'Listening…', thinking: 'Thinking and checking…', speaking: 'Humo is speaking',
                   paused: 'Paused', error: 'Voice unavailable' };
  const calm = () => window.sikoraPrefs?.calm === true || matchMedia('(prefers-reduced-motion: reduce)').matches;

  // ---------------------------------------------------------------- language
  const ROMAN_HINDI = /\b(hai|hain|nahi|nahin|kya|kyun|kaise|aap|tum|tumhe|mujhe|main|mera|meri|hum|karo|kar|karna|samajh|samjhaunga|samajhte|matlab|achha|accha|theek|bahut|aur|lekin|agar|toh|bhi|pehli|baar|mein|ke|ka|ki|ko|se|wala|wale|zarurat|padne|sakte|chahiye)\b/gi;
  function detect(text) {
    if (/[ऀ-ॿ]/.test(text)) return 'hi';
    return (text.match(ROMAN_HINDI) || []).length >= 3 ? 'hinglish' : 'en';
  }
  const pref = () => $('lang')?.value || store.get(KEY.lang, 'auto');   // the Humex page has the menu; other pages use the saved choice
  const lang = {
    pref,
    // What the tutor is asked to answer in. The chat API takes "en" or "hi"; Hinglish is sent as "en" and the
    // tutor follows how the learner writes.
    apiLanguage(text = '') {
      const p = pref();
      if (p === 'hi-IN') return 'hi';
      if (p === 'en-IN' || p === 'hinglish') return 'en';
      return detect(text) === 'hi' ? 'hi' : 'en';
    },
    // Fixed once per reply: one language setting for every part of it.
    plan(reply) {
      const p = pref(), d = p === 'auto' ? detect(reply) : p;
      if (d === 'hi' || d === 'hi-IN') return { tts: 'hi', browser: 'hi-IN' };
      if (d === 'hinglish') return { tts: 'auto', browser: 'en-IN' };
      return { tts: 'en', browser: 'en-IN' };
    },
    micLang() { return pref() === 'hi-IN' ? 'hi-IN' : 'en-IN'; },
  };

  // ---------------------------------------------------------------- state
  const listeners = new Set();
  const ui = { pending: false, listening: false };
  let audio = 'idle';      // idle | speaking | paused
  let failed = false;      // nothing could speak
  let state = '';
  function render() {
    const next = failed ? 'error' : audio !== 'idle' ? audio : ui.pending ? 'thinking' : ui.listening ? 'listening' : 'idle';
    if (next === state) return;
    state = next;
    const studio = document.querySelector('.studio'), deck = $('voice-deck'), text = $('state');
    if (studio) studio.dataset.voice = next;
    if (deck) deck.dataset.state = next;
    if (text) text.textContent = STATUS[next];
    syncControls();
    listeners.forEach(fn => fn(next));
    kick();
  }
  const setAudio = (v) => { audio = v; render(); };
  // Voice messages get their own line on the deck. #notice belongs to the tutor ("Guided demo", offline) and the tutor-state pill reads it.
  function note(message) { const n = $('vd-note'); if (n) n.textContent = message || ''; }

  // ---------------------------------------------------------------- settings
  let voiceOn = store.get(KEY.on, '1') !== '0';
  let muted = store.get(KEY.mute, '0') === '1';
  let volume = Math.min(1, Math.max(0, Number(store.get(KEY.vol, '0.9'))));
  if (Number.isNaN(volume)) volume = 0.9;

  // ---------------------------------------------------------------- sentences
  const sentences = text => (text.match(/[^.!?।]+[.!?।]*/g) || [text]).map(s => s.trim()).filter(Boolean);
  function pieces(text) {   // first sentence alone (fast start), the rest in groups of about 220 characters
    const parts = [];
    for (const s of sentences(text)) {
      if (s.length <= 400) { parts.push(s); continue; }
      for (let i = 0; i < s.length; i += 400) parts.push(s.slice(i, i + 400));
    }
    if (!parts.length) return [];
    const out = [parts[0]]; let cur = '';
    for (const p of parts.slice(1)) {
      if (cur && (cur + ' ' + p).length > 220) { out.push(cur); cur = p; } else cur = cur ? cur + ' ' + p : p;
    }
    if (cur) out.push(cur);
    return out;
  }

  // ---------------------------------------------------------------- studio voice (ElevenLabs through the server)
  let studioReady = null;           // null = unknown, true/false after the health probe
  let studioBlockedUntil = 0;       // after an error: skip the studio voice for a minute instead of hammering it
  let ctx = null, gainNode = null, analyser = null, bins = null;
  function audioContext() {
    if (!ctx) {
      const AC = window.AudioContext || window.webkitAudioContext;
      if (!AC) return null;
      ctx = new AC();
      gainNode = ctx.createGain(); analyser = ctx.createAnalyser();
      analyser.fftSize = 512; analyser.smoothingTimeConstant = 0.7;
      bins = new Uint8Array(analyser.frequencyBinCount);
      gainNode.connect(analyser); analyser.connect(ctx.destination);
      applyGain();
    }
    return ctx;
  }
  const applyGain = () => gainNode && ctx && gainNode.gain.setTargetAtTime(muted ? 0 : volume, ctx.currentTime, 0.02);
  const studioUsable = () => studioReady === true && Date.now() > studioBlockedUntil && Boolean(window.AudioContext || window.webkitAudioContext);
  const request = (...args) => (window.tutorAuth?.apiFetch || window.fetch.bind(window))(...args);

  async function fetchChunk(t, i) {
    const body = { text: t.parts[i], language: t.plan.tts, tier: t.tier,
                   previous_text: t.parts[i - 1]?.slice(-300), next_text: t.parts[i + 1]?.slice(0, 300) };
    t.requests++;
    const res = await request('/api/humex/tts', { method: 'POST', headers: { 'Content-Type': 'application/json' },
                                                  signal: t.ctrl.signal, body: JSON.stringify(body) });
    if (!res.ok) {
      const info = await res.json().catch(() => ({}));
      throw Object.assign(new Error(info.status || 'http ' + res.status), { status: res.status, code: info.status });
    }
    const bytes = await res.arrayBuffer();
    const buffer = await ctx.decodeAudioData(bytes);
    t.buffers[i] = buffer;
    return buffer;
  }

  function schedule(t, buffer) {
    const src = ctx.createBufferSource();
    src.buffer = buffer; src.connect(gainNode);
    const at = Math.max(ctx.currentTime + 0.03, t.nextAt);
    t.nextAt = at + buffer.duration;
    t.sources.push(src); t.scheduled++;
    src.onended = () => { t.ended++; if (!t.dead) drained(t); };
    src.start(at);
  }
  function drained(t) {
    if (t.ended < t.scheduled) return;
    if (t.onDrain) { const fn = t.onDrain; t.onDrain = null; fn(); return; }
    if (t.allScheduled) finish(t);
  }

  async function studioSpeak(t, from = 0) {
    t.provider = 'studio'; chip(t);
    const c = audioContext();
    try { await c.resume(); } catch { /* handled below */ }
    if (t.dead) return;
    if (c.state !== 'running') { note('Your browser blocked sound until you press Play.'); setAudio('paused'); }
    const need = i => {
      if (t.buffers[i]) return Promise.resolve(t.buffers[i]);
      if (!t.pending[i]) { const req = fetchChunk(t, i); req.catch(() => {}); t.pending[i] = req; }  // a prefetch that fails or is cancelled before anyone awaits it is not an unhandled error
      return t.pending[i];
    };
    need(from); if (t.parts[from + 1]) need(from + 1);
    for (let i = from; i < t.parts.length; i++) {
      let buffer;
      try { buffer = await need(i); } catch (error) {
        if (t.dead || error.name === 'AbortError') return;
        return studioFailed(t, i, error);
      }
      if (t.dead) return;
      if (t.parts[i + 2]) need(i + 2);
      schedule(t, buffer);
    }
    t.allScheduled = true; drained(t);
  }
  function studioFailed(t, i, error) {
    const why = error.code === 'voice_unavailable' || error.status === 503 ? 'is not set up on this server'
      : error.status === 401 ? 'needs you to sign in' : error.status === 429 || error.code === 'voice_rate_limited' ? 'is busy right now'
      : 'is unavailable right now';
    if (error.status === 503 || error.status === 401) studioReady = false; else studioBlockedUntil = Date.now() + 60000;
    note(`Studio voice ${why}. Using the browser voice.`);
    t.ctrl.abort();
    const rest = t.parts.slice(i);
    t.onDrain = null;
    const go = () => { if (!t.dead) browserSpeak(t, rest); };
    if (t.ended < t.scheduled) t.onDrain = go; else go();
  }

  // ---------------------------------------------------------------- browser voice
  const synth = window.speechSynthesis;
  let voices = [];
  const loadVoices = () => { voices = synth?.getVoices() || []; };
  if (synth) { loadVoices(); synth.addEventListener?.('voiceschanged', loadVoices); }
  function pickVoice(code) {
    const base = code.split('-')[0].toLowerCase();
    const exact = voices.filter(v => v.lang?.replace('_', '-') === code);
    const pool = exact.length ? exact : voices.filter(v => v.lang?.toLowerCase().startsWith(base));
    return pool.find(v => /male|ravi|hemant|prabhat|rishi|madhur|aarav/i.test(v.name) && !/female/i.test(v.name)) || pool[0] || null;
  }
  function browserSpeak(t, parts) {
    t.provider = 'browser'; chip(t);
    if (!synth) return noSound(t, 'This browser has no speech engine. Open Humex in Chrome, Edge or Safari.');
    if (synth.speaking || synth.pending) synth.cancel();
    const chosen = pickVoice(t.plan.browser);
    let started = false;
    const watchdog = setTimeout(() => { if (!started && !t.dead) noSound(t, 'Your browser did not play any speech. It may have no voice installed or may block sound here.'); }, 4500);
    t.cleanup.push(() => clearTimeout(watchdog));
    parts.forEach((part, i) => {
      const u = new SpeechSynthesisUtterance(part);
      u.lang = t.plan.browser; u.volume = muted ? 0 : volume;
      if (chosen) u.voice = chosen;
      u.onstart = () => { started = true; clearTimeout(watchdog); energy = 1; };
      u.onboundary = () => { energy = 1; };
      if (i === parts.length - 1) u.onend = () => { if (!t.dead) finish(t); };
      u.onerror = e => {
        if (e.error === 'interrupted' || e.error === 'canceled' || t.dead) return;
        noSound(t, e.error === 'not-allowed' ? 'Your browser blocked speech until you interact with the page.' : `The browser voice failed (${e.error}).`);
      };
      synth.speak(u);
    });
  }
  function noSound(t, message) {
    if (t.dead) return;
    note(message); failed = true; audio = 'idle';
    if (current === t) { current = null; last = t; }
    teardown(t); render();
  }

  // ---------------------------------------------------------------- turns
  let current = null, last = null, serial = 0;
  function newTurn(text) {
    const plan = lang.plan(text);
    return { id: ++serial, text, plan, parts: pieces(text), tier: text.length > 280 ? 'quality' : 'fast',
             ctrl: new AbortController(), buffers: [], pending: [], sources: [], scheduled: 0, ended: 0, nextAt: 0,
             requests: 0, allScheduled: false, dead: false, cleanup: [], provider: '', onDrain: null };
  }
  function teardown(t) {
    t.dead = true; t.onDrain = null;
    t.cleanup.forEach(fn => fn());
    try { t.ctrl.abort(); } catch { /* already aborted */ }
    for (const s of t.sources) { s.onended = null; try { s.stop(); } catch { /* not started */ } try { s.disconnect(); } catch { /* ok */ } }
    t.sources = [];
    if (synth && t.provider === 'browser' && (synth.speaking || synth.pending)) synth.cancel();
  }
  function finish(t) {          // the reply played to the end; its decoded audio stays in `last` for replay
    if (current !== t) return;
    current = null; last = t; t.cleanup.forEach(fn => fn()); t.cleanup = []; t.dead = true;
    audio = 'idle'; render();
  }
  function stop() {
    if (current) { const t = current; current = null; teardown(t); if (t.buffers.length || t.parts.length) last = t; }
    if (ctx && ctx.state === 'suspended') ctx.resume().catch(() => {});
    if (synth?.paused) synth.resume();
    audio = 'idle'; render();
  }
  function speak(text, opts = {}) {   // opts.force: the learner asked for this reply by pressing Listen, even if Humex voice is off
    stop(); failed = false; note('');
    text = String(text || '').trim();
    if ((!voiceOn && !opts.force) || !text) { render(); return; }
    const t = newTurn(text);
    if (!t.parts.length) { render(); return; }
    current = t; audio = 'speaking'; render();
    if (studioUsable()) studioSpeak(t); else browserSpeak(t, t.parts);
  }
  function pause() {
    if (!current || audio !== 'speaking') return;
    if (current.provider === 'studio') ctx.suspend(); else synth?.pause();
    setAudio('paused');
  }
  async function resume() {
    if (!current || audio !== 'paused') return;
    if (current.provider === 'studio') { try { await ctx.resume(); } catch { return; } note(''); } else synth?.resume();
    setAudio('speaking');
  }
  function replay() {
    const old = current || last;
    if (!voiceOn || !old) return;
    const { text, provider } = old, buffers = old.buffers.slice();
    stop(); failed = false; note('');
    const n = newTurn(text);
    n.buffers = buffers;          // the decoded audio of that reply: replaying it makes no new studio requests
    current = n; audio = 'speaking'; render();
    if (provider === 'studio' && ctx) studioSpeak(n); else browserSpeak(n, n.parts);
  }

  // ---------------------------------------------------------------- controls
  function chip(t) {
    const c = $('vd-provider'); if (!c) return;
    c.textContent = t.provider === 'studio' ? 'Studio voice' : 'Browser voice';
    c.dataset.provider = t.provider;
    c.title = t.provider === 'studio' ? 'Humo’s ElevenLabs voice. The waveform shows the real audio.'
      : 'Your browser’s own voice. The waveform follows speech timing; volume changes apply from the next sentence.';
    const w = $('vd-wave-note'); if (w) w.textContent = t.provider === 'studio' ? 'live audio' : 'speech timing';
  }
  function syncControls() {
    const sound = $('sound');
    if (sound) { sound.textContent = voiceOn ? 'Voice on' : 'Voice off'; sound.setAttribute('aria-pressed', String(voiceOn)); }
    const pp = $('vd-pause'); if (pp) {
      const paused = state === 'paused';
      pp.textContent = paused ? '▶ Play' : '⏸ Pause'; pp.setAttribute('aria-label', paused ? 'Resume speech' : 'Pause speech');
      pp.disabled = !(state === 'speaking' || state === 'paused');
    }
    const st = $('vd-stop'); if (st) st.disabled = !(state === 'speaking' || state === 'paused');
    const rp = $('vd-replay'); if (rp) rp.disabled = !voiceOn || !(last || current);
    const mu = $('vd-mute'); if (mu) { mu.setAttribute('aria-pressed', String(muted)); mu.textContent = muted ? '🔇 Muted' : '🔊 Mute'; }
    const vol = $('vd-vol'); if (vol) vol.value = String(Math.round(volume * 100));
  }
  function buildDeck() {
    if ($('voice-deck')) return;
    const footer = document.querySelector('.studio-footer'); if (!footer) return;
    const deck = document.createElement('div');
    deck.id = 'voice-deck'; deck.className = 'voice-deck'; deck.setAttribute('role', 'group'); deck.setAttribute('aria-label', 'Humo voice controls');
    deck.innerHTML = `
      <span class="vd-orb" aria-hidden="true"></span>
      <canvas id="vd-wave" width="240" height="40" aria-hidden="true"></canvas>
      <span class="vd-meta"><b id="vd-provider">Browser voice</b><small>Waveform: <span id="vd-wave-note">speech timing</span></small></span>
      <button type="button" id="vd-pause" disabled>⏸ Pause</button>
      <button type="button" id="vd-replay" aria-label="Replay the last reply" disabled>↻ Replay</button>
      <button type="button" id="vd-stop" aria-label="Stop speaking" disabled>■ Stop</button>
      <button type="button" id="vd-mute" aria-pressed="false">🔊 Mute</button>
      <label class="vd-vol">Volume <input id="vd-vol" type="range" min="0" max="100" step="5" aria-label="Volume"></label>
      <span id="vd-note" class="vd-note" role="status" aria-live="polite"></span>`;
    footer.parentElement.insertBefore(deck, footer);
    $('vd-pause').onclick = () => (state === 'paused' ? resume() : pause());
    $('vd-replay').onclick = () => { unlock(); replay(); };
    $('vd-stop').onclick = stop;
    $('vd-mute').onclick = () => { muted = !muted; store.set(KEY.mute, muted ? '1' : '0'); applyGain(); syncControls(); };
    $('vd-vol').oninput = e => { volume = Number(e.target.value) / 100; store.set(KEY.vol, String(volume)); if (volume > 0 && muted) { muted = false; store.set(KEY.mute, '0'); } applyGain(); syncControls(); };
    if (calm()) deck.classList.add('calm');
    // the caption sits above the deck, wherever the deck wraps to
    const studio = document.querySelector('.studio');
    const foot = document.querySelector('.studio-footer');
    const fit = () => studio?.style.setProperty('--cap-bottom', (deck.offsetHeight + (foot?.offsetHeight || 60) + 22) + 'px');
    fit(); if (window.ResizeObserver) { const ro = new ResizeObserver(fit); ro.observe(deck); if (foot) ro.observe(foot); }
  }

  // ---------------------------------------------------------------- waveform
  const BARS = 48;
  let raf = 0, energy = 0, phase = 0;
  const smooth = new Float32Array(BARS);
  function levels() {
    const out = new Float32Array(BARS);
    if (state === 'speaking' && current?.provider === 'studio' && analyser) {
      analyser.getByteFrequencyData(bins);
      // 48 bars on a log scale from about 170 Hz to 6 kHz, where a voice has its energy
      for (let i = 0; i < BARS; i++) {
        const lo = Math.round(2 * Math.pow(36, i / BARS)), hi = Math.max(lo + 1, Math.round(2 * Math.pow(36, (i + 1) / BARS)));
        let peak = 0;
        for (let k = lo; k < hi && k < bins.length; k++) peak = Math.max(peak, bins[k]);
        out[i] = Math.min(1, (peak / 255) * 1.2);
      }
    } else if (state === 'speaking' && current?.provider === 'browser') {
      energy *= 0.93; phase += 0.18;
      for (let i = 0; i < BARS; i++) out[i] = energy * (0.35 + 0.55 * Math.abs(Math.sin(phase + i * 0.55))) * (1 - Math.abs(i - BARS / 2) / BARS);
    }
    return out;
  }
  function draw() {
    raf = 0;
    const canvas = $('vd-wave'); if (!canvas) return;
    const g = canvas.getContext('2d'), w = canvas.width, h = canvas.height;
    const target = levels(), still = calm();
    g.clearRect(0, 0, w, h);
    g.fillStyle = getComputedStyle(canvas).color || '#ffe9a8';
    let moving = false;
    for (let i = 0; i < BARS; i++) {
      const want = still ? (state === 'speaking' ? 0.35 : 0.08) : Math.max(0.06, target[i]);
      smooth[i] += (want - smooth[i]) * 0.35;
      if (Math.abs(want - smooth[i]) > 0.01) moving = true;
      const bar = Math.max(2, smooth[i] * (h - 4)), x = (i + 0.5) * (w / BARS);
      g.globalAlpha = state === 'paused' ? 0.45 : 1;
      g.fillRect(x - 1.6, (h - bar) / 2, 3.2, bar);
    }
    if (!still && (state === 'speaking' || moving)) raf = requestAnimationFrame(draw);
  }
  function kick() { if (!raf && $('vd-wave')) raf = requestAnimationFrame(draw); }

  // ---------------------------------------------------------------- public API
  function unlock() {          // call from a click/tap: browsers only allow sound after a user gesture
    if (studioReady !== false) { const c = audioContext(); if (c && c.state === 'suspended' && audio !== 'paused') c.resume().catch(() => {}); }
    if (synth && !unlock.done) { unlock.done = true; const wake = new SpeechSynthesisUtterance(' '); wake.volume = 0; synth.speak(wake); }
  }
  function setVoiceOn(on) { voiceOn = Boolean(on); store.set(KEY.on, voiceOn ? '1' : '0'); if (!voiceOn) stop(); syncControls(); }
  window.humexVoice = {
    speak, stop, pause, resume, replay, unlock, setVoiceOn,
    toggleVoice() { setVoiceOn(!voiceOn); },
    busy(pending, listening) { ui.pending = Boolean(pending); ui.listening = Boolean(listening); if (pending) failed = false; render(); },
    on(event, fn) { if (event === 'state') { listeners.add(fn); fn(state || 'idle'); } },
    state: () => state, voiceOn: () => voiceOn,
    lang,
    debug: () => ({ state, provider: current?.provider || last?.provider || '', studioReady, ctx: ctx?.state || 'none',
                    gain: gainNode ? Number(gainNode.gain.value.toFixed(3)) : null, muted, volume,
                    sources: current ? current.sources.length : 0, requests: (current || last)?.requests || 0,
                    buffers: (current || last)?.buffers.filter(Boolean).length || 0, wave: analyser ? Array.from(bins).slice(0, 12) : [] }),
  };

  // ---------------------------------------------------------------- start up
  function init() {
    const select = $('lang');
    if (select) {
      const saved = store.get(KEY.lang, 'auto');
      if ([...select.options].some(o => o.value === saved)) select.value = saved; else select.value = 'auto';
      select.addEventListener('change', () => store.set(KEY.lang, select.value));
    }
    const sound = $('sound');
    if (sound) sound.onclick = () => setVoiceOn(!voiceOn);
    buildDeck(); syncControls(); render();
    document.addEventListener('keydown', e => { if (e.key === 'Escape' && (state === 'speaking' || state === 'paused')) stop(); });
    window.addEventListener('pagehide', stop);
    fetch('/api/humex/voice-health', { signal: AbortSignal.timeout(8000) }).then(r => r.json())
      .then(h => { studioReady = Boolean(h.ready); }).catch(() => { studioReady = false; });
    if (synth && !voices.length) setTimeout(() => { loadVoices(); }, 1000);
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init); else init();
})();
