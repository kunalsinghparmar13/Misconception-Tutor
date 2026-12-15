/* Interface language. The teaching-language menu also switches every label, button and hint on the page.
   Translations live in /ex/i18n/<lang>.js, keyed by the English text, and load only when that language is picked.
   Only exact interface strings are swapped: learners' questions, tutor replies, code and maths are never touched
   (anything inside SKIP is left alone, and text that is not in the dictionary stays as it is). */
(() => {
  const KEY = 'sikora_teaching_lang';
  const LANGS = ['hi', 'hinglish', 'bn', 'te', 'mr', 'ta', 'gu', 'kn', 'ml', 'pa', 'or', 'ur'];
  const HTML_LANG = { hinglish: 'en-IN' };
  const SKIP = 'script,style,code,pre,textarea,svg,math,.katex,[contenteditable],[data-no-i18n]';
  // A text box's own text is the learner's, but its placeholder and label are interface text.
  const SKIP_ATTRS = 'script,style,code,pre,math,.katex,[data-no-i18n]';
  const ATTRS = ['placeholder', 'title', 'aria-label'];
  const texts = new WeakMap();   // text node -> { o: English original, w: what we wrote }
  const attrs = new WeakMap();   // element -> { attr: { o, w } }
  const dicts = (window.SIKORA_I18N = window.SIKORA_I18N || {});
  let lang = 'en', dict = null, observer = null;

  const norm = s => s.replace(/\s+/g, ' ').trim();
  // Keys with {0}, {1}… match text that carries a number or a name ("{0} more sessions to hit your goal.").
  // Each captured part is translated too when the dictionary knows it (a topic name, for example).
  const patterns = new WeakMap();
  const compile = d => {
    if (!patterns.has(d)) {
      const list = Object.keys(d).filter(k => /\{\d\}/.test(k)).map(k => {
        const src = k.replace(/[.*+?^$()|[\]\\]/g, '\\$&').replace(/\\?\{(\d)\\?\}/g, '(.+?)');
        return [new RegExp('^' + src + '$'), d[k], [...k.matchAll(/\{(\d)\}/g)].map(m => +m[1])];
      });
      patterns.set(d, list);
    }
    return patterns.get(d);
  };
  const lookup = s => {
    if (!dict) return null;
    const key = norm(s);
    if (dict[key]) return dict[key];
    for (const [re, out, order] of compile(dict)) {
      const m = key.match(re);
      if (m) return out.replace(/\{(\d)\}/g, (_, i) => { const v = m[order.indexOf(+i) + 1]; return dict[v] || v; });
    }
    return null;
  };
  const skipped = el => !el || !!el.closest(SKIP);

  function doText(n) {
    if (skipped(n.parentElement)) return;
    let rec = texts.get(n);
    if (rec && n.nodeValue !== rec.w) rec = null;            // the page changed the text itself: that is the new original
    const original = rec ? rec.o : n.nodeValue;
    if (!/[A-Za-z]/.test(original)) return;
    const t = lang === 'en' ? null : lookup(original);
    const want = t ? original.match(/^\s*/)[0] + t + original.match(/\s*$/)[0] : original;
    if (n.nodeValue !== want) n.nodeValue = want;
    if (t || rec) texts.set(n, { o: original, w: want });
  }

  function doAttrs(el) {
    if (!el || el.closest(SKIP_ATTRS)) return;
    let map = attrs.get(el);
    for (const a of ATTRS) {
      const cur = el.getAttribute(a);
      if (cur == null) continue;
      let rec = map && map[a];
      if (rec && cur !== rec.w) rec = null;
      const original = rec ? rec.o : cur;
      const t = lang === 'en' ? null : lookup(original);
      const want = t || original;
      if (cur !== want) el.setAttribute(a, want);
      if (t || rec) { map = map || {}; map[a] = { o: original, w: want }; attrs.set(el, map); }
    }
  }

  function walk(root) {
    if (!root) return;
    if (root.nodeType === 3) { doText(root); return; }
    if (root.nodeType !== 1 && root.nodeType !== 9 && root.nodeType !== 11) return;
    if (root.nodeType === 1) { doAttrs(root); if (skipped(root)) return; }
    const it = document.createTreeWalker(root, NodeFilter.SHOW_TEXT | NodeFilter.SHOW_ELEMENT, {
      acceptNode: n => (n.nodeType === 1 && n.matches(SKIP)
        ? (doAttrs(n), NodeFilter.FILTER_REJECT) : NodeFilter.FILTER_ACCEPT),
    });
    for (let n = it.nextNode(); n; n = it.nextNode()) (n.nodeType === 3 ? doText(n) : doAttrs(n));
  }

  function watch() {
    if (observer || !document.body) return;
    observer = new MutationObserver(list => {
      for (const m of list) {
        if (m.type === 'childList') m.addedNodes.forEach(walk);
        else if (m.type === 'characterData') doText(m.target);
        else if (m.type === 'attributes') doAttrs(m.target);
      }
    });
    observer.observe(document.body, { childList: true, subtree: true, characterData: true, attributes: true, attributeFilter: ATTRS });
  }

  function load(l) {
    if (l === 'en' || dicts[l]) return Promise.resolve();
    return new Promise(resolve => {
      const s = document.createElement('script');
      s.src = `/ex/i18n/${l}.js`;
      s.onload = s.onerror = () => resolve();
      document.head.appendChild(s);
    });
  }

  async function setLang(l, save = true) {
    l = LANGS.includes(l) ? l : 'en';
    if (save) { try { localStorage.setItem(KEY, l); } catch (e) { /* private mode */ } }
    await load(l);
    lang = dicts[l] ? l : 'en';
    dict = lang === 'en' ? null : dicts[lang];
    document.documentElement.lang = HTML_LANG[lang] || lang;
    walk(document.body);
    watch();
    dispatchEvent(new CustomEvent('sikora:lang', { detail: lang }));
  }

  const saved = () => { try { return localStorage.getItem(KEY) || 'en'; } catch (e) { return 'en'; } };
  // The Humo page's conversation menu uses other codes; these follow it, "Auto detect" keeps the current language.
  const FROM_HUMO = { 'hi-IN': 'hi', 'en-IN': 'en', hinglish: 'hinglish' };

  window.sikoraI18n = { setLang, lang: () => lang, t: s => (lang === 'en' ? s : lookup(s) || s) };

  addEventListener('DOMContentLoaded', () => {
    const menu = document.getElementById('teaching-lang-select');
    if (menu) {
      if (LANGS.includes(saved())) menu.value = saved();
      menu.addEventListener('change', () => setLang(menu.value));
    }
    const humo = document.getElementById('lang');
    if (humo) humo.addEventListener('change', () => { if (FROM_HUMO[humo.value]) setLang(FROM_HUMO[humo.value]); });
    setLang(saved(), false);
  });
  addEventListener('storage', e => { if (e.key === KEY) setLang(e.newValue || 'en', false); });
})();
