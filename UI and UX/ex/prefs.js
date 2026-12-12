/* Viewer preferences, read before anything animates. Stored only in this browser. */
(() => {
  const get = (k, d) => { try { return localStorage.getItem('sikora-' + k) ?? d; } catch (e) { return d; } };
  const set = (k, v) => { try { localStorage.setItem('sikora-' + k, v); } catch (e) { /* private mode */ } };
  const calm = get('motion', 'full') === 'calm' || matchMedia('(prefers-reduced-motion: reduce)').matches;
  window.sikoraPrefs = { get, set, calm, fine: matchMedia('(hover: hover) and (pointer: fine)').matches };
  document.documentElement.classList.toggle('calm', calm);
  // theme: the saved choice, otherwise the system's
  const root = document.documentElement, dq = matchMedia('(prefers-color-scheme: dark)');
  const theme = () => root.dataset.theme;
  const apply = (t, animate) => {
    if (animate && !calm) { root.classList.add('theme-fade'); setTimeout(() => root.classList.remove('theme-fade'), 450); }
    root.dataset.theme = t; document.querySelector('meta[name=theme-color]')?.setAttribute('content', t === 'dark' ? '#0f1a16' : '#f3f2ee');
    dispatchEvent(new CustomEvent('sikora:theme', { detail: t }));
  };
  const saved = get('theme', '');
  root.dataset.theme = saved === 'dark' || saved === 'light' ? saved : dq.matches ? 'dark' : 'light';
  window.sikoraPrefs.theme = theme;
  window.sikoraPrefs.setTheme = t => { set('theme', t); apply(t, true); };
  window.sikoraPrefs.toggleTheme = () => window.sikoraPrefs.setTheme(theme() === 'dark' ? 'light' : 'dark');
  dq.addEventListener?.('change', e => { if (!get('theme', '')) apply(e.matches ? 'dark' : 'light', true); });
  addEventListener('DOMContentLoaded', () => apply(theme(), false));
})();
