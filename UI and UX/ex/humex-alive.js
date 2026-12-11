/* Humex: the camera leans toward your cursor and the transcript moves as it is spoken. */
(() => {
  const calm = window.sikoraPrefs?.calm, studio = document.querySelector('.studio'), viewer = document.querySelector('model-viewer');
  const g = window.gsap;
  if (!calm && viewer && window.sikoraPrefs?.fine) {
    studio.addEventListener('pointermove', e => { const r = studio.getBoundingClientRect(), x = (e.clientX - r.left) / r.width - .5, y = (e.clientY - r.top) / r.height - .5;
      viewer.cameraOrbit = `${(-x * 22).toFixed(1)}deg ${(86 - y * 5).toFixed(1)}deg 1.92m`; }, { passive: true });
    studio.addEventListener('pointerleave', () => { viewer.cameraOrbit = '0deg 86deg 1.92m'; });
  }
  if (g && !calm) {
    g.from('.intro h1 i', { yPercent: 45, autoAlpha: 0, duration: 1, ease: 'power4.out', clearProps: 'all' });
    g.from('.portrait', { y: 40, duration: 1, ease: 'power3.out', clearProps: 'all' });
    g.from('.conversation', { x: 36, autoAlpha: 0, duration: .6, ease: 'power3.out', clearProps: 'all' });
    new MutationObserver(list => list.forEach(m => m.addedNodes.forEach(n => n.tagName === 'ARTICLE' && g.from(n, { y: 18, scale: .96, autoAlpha: 0, duration: .35, ease: 'power3.out', clearProps: 'all' }))))
      .observe(document.getElementById('messages'), { childList: true });
  }
})();
