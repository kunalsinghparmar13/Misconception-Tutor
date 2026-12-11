/* Viewer preferences, read before anything animates. Stored only in this browser. */
(() => {
  const get = (k, d) => { try { return localStorage.getItem('sikora-' + k) ?? d; } catch (e) { return d; } };
  const set = (k, v) => { try { localStorage.setItem('sikora-' + k, v); } catch (e) { /* private mode */ } };
  const calm = get('motion', 'full') === 'calm' || matchMedia('(prefers-reduced-motion: reduce)').matches;
  window.sikoraPrefs = { get, set, calm, fine: matchMedia('(hover: hover) and (pointer: fine)').matches };
  document.documentElement.classList.toggle('calm', calm);
})();
