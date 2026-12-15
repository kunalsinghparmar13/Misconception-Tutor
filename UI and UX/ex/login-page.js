// Sign-in / sign-up form logic (was inline in login.html).
(function () {
  'use strict';
  const auth = window.tutorAuth;
  const form = document.getElementById('auth-form');
  const nameField = document.getElementById('name-field');
  const emailField = document.getElementById('email-field');
  const passwordField = document.getElementById('password-field');
  const password = document.getElementById('password');
  const email = document.getElementById('email');
  const nameInput = document.getElementById('name');
  const submit = document.getElementById('submit');
  const errorBox = document.getElementById('error');
  const infoBox = document.getElementById('info');
  const forgotRow = document.getElementById('forgot-row');
  const tabs = document.getElementById('tabs');
  const foot = document.getElementById('foot');
  const params = new URLSearchParams(location.search);
  const next = (params.get('next') || '/').startsWith('/') ? (params.get('next') || '/') : '/';
  let mode = 'signin';

  // No sign-in client: either local development without sign-in (the server hands out an anonymous
  // learner id, so there is nothing to sign in to) or Supabase is not configured. Don't wire the form.
  if (!auth || !auth.client) {
    const cfg = window.SUPABASE_CONFIG || {};
    if (cfg.authRequired === false) { location.replace(next); return; }
    errorBox.textContent = 'Sign-in is not set up on this server yet. Please try again later.';
    errorBox.hidden = false;
    if (submit) submit.disabled = true;
    return;
  }

  const COPY = {
    signin: { title: 'Welcome back', sub: 'Sign in to continue learning.', button: 'Sign in' },
    signup: { title: 'Create your account', sub: 'It takes a minute. Your work stays private to you.', button: 'Create account' },
    reset: { title: 'Reset your password', sub: 'We will email you a link to choose a new password.', button: 'Send reset link' },
    newpw: { title: 'Choose a new password', sub: 'Enter a new password for your account.', button: 'Save new password' },
  };

  function show(box, text) { box.textContent = text; box.hidden = !text; }
  function clearMessages() { show(errorBox, ''); show(infoBox, ''); }

  function setMode(m) {
    mode = m;
    const c = COPY[m];
    document.getElementById('title').textContent = c.title;
    document.getElementById('subtitle').textContent = c.sub;
    submit.textContent = c.button;
    nameField.hidden = m !== 'signup';
    emailField.hidden = m === 'newpw';
    passwordField.hidden = m === 'reset';
    forgotRow.hidden = m !== 'signin';
    tabs.hidden = m === 'reset' || m === 'newpw';
    password.autocomplete = m === 'signin' ? 'current-password' : 'new-password';
    tabs.querySelectorAll('button').forEach((b) => b.setAttribute('aria-selected', String(b.dataset.mode === m)));
    foot.replaceChildren();
    const link = document.createElement('button');
    link.type = 'button';
    link.className = 'link';
    if (m === 'signin') {
      foot.append('New here? ');
      link.textContent = 'Create an account';
      link.onclick = () => setMode('signup');
    } else {
      foot.append(m === 'signup' ? 'Already have an account? ' : '');
      link.textContent = m === 'signup' ? 'Sign in' : 'Back to sign in';
      link.onclick = () => setMode('signin');
    }
    foot.append(link);
    clearMessages();
  }

  function friendly(error) {
    const msg = (error && error.message) || 'Something went wrong. Please try again.';
    if (/invalid login credentials/i.test(msg)) return 'That email and password do not match. Check them, or reset your password.';
    if (/email not confirmed/i.test(msg)) return 'Please confirm your email first: open the link we sent you, then sign in.';
    if (/already registered|already been registered/i.test(msg)) return 'An account with this email already exists. Sign in instead.';
    if (/rate limit/i.test(msg)) return 'Too many attempts for now. Please wait a few minutes and try again.';
    return msg;
  }

  tabs.addEventListener('click', (e) => {
    const b = e.target.closest('button[data-mode]');
    if (b) setMode(b.dataset.mode);
  });
  document.getElementById('forgot').addEventListener('click', () => setMode('reset'));
  document.getElementById('toggle-pw').addEventListener('click', (e) => {
    const hidden = password.type === 'password';
    password.type = hidden ? 'text' : 'password';
    e.currentTarget.textContent = hidden ? 'HIDE' : 'SHOW';
    e.currentTarget.setAttribute('aria-label', hidden ? 'Hide password' : 'Show password');
  });

  form.addEventListener('submit', async (e) => {
    e.preventDefault();
    clearMessages();
    const addr = email.value.trim();
    const pw = password.value;
    if (mode !== 'newpw' && !/^\S+@\S+\.\S+$/.test(addr)) return show(errorBox, 'Enter a valid email address.');
    if (mode !== 'reset' && pw.length < 8) return show(errorBox, 'Use a password with at least 8 characters.');
    if (mode === 'signup' && !nameInput.value.trim()) return show(errorBox, 'Enter your name.');
    submit.disabled = true;
    try {
      if (mode === 'signin') {
        const { error } = await auth.client.auth.signInWithPassword({ email: addr, password: pw });
        if (error) throw error;
        location.replace(next);
      } else if (mode === 'signup') {
        const { data, error } = await auth.client.auth.signUp({
          email: addr,
          password: pw,
          options: { data: { full_name: nameInput.value.trim() }, emailRedirectTo: location.origin + '/login' },
        });
        if (error) throw error;
        if (data.session) {
          location.replace(next);
        } else {
          setMode('signin');
          email.value = addr;
          show(infoBox, `Almost done: we sent a confirmation link to ${addr}. Open it, then sign in here.`);
        }
      } else if (mode === 'reset') {
        const { error } = await auth.client.auth.resetPasswordForEmail(addr, { redirectTo: location.origin + '/login' });
        if (error) throw error;
        show(infoBox, `If ${addr} has an account, a reset link is on its way. Open it to choose a new password.`);
      } else if (mode === 'newpw') {
        const { error } = await auth.client.auth.updateUser({ password: pw });
        if (error) throw error;
        location.replace('/');
      }
    } catch (err) {
      show(errorBox, friendly(err));
    } finally {
      submit.disabled = false;
    }
  });

  auth.client.auth.onAuthStateChange((event) => {
    if (event === 'PASSWORD_RECOVERY') setMode('newpw');
  });

  (async function start() {
    if (params.get('expired')) show(infoBox, 'Your session ended. Please sign in again.');
    const s = await auth.session();
    if (s && !location.hash.includes('type=recovery')) location.replace(next);
  })();

  setMode('signin');
  if (params.get('expired')) show(infoBox, 'Your session ended. Please sign in again.');
})();
