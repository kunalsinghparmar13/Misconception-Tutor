// First-visit boot animation (was inline in index.html; moved out so script-src needs no 'unsafe-inline').
(()=>{try{if(sessionStorage.sikoraSeen||window.sikoraPrefs?.calm||matchMedia('(prefers-reduced-motion: reduce)').matches)return;sessionStorage.sikoraSeen=1}catch(e){return}
const d=document.createElement('div');d.className='boot';d.setAttribute('aria-hidden','true');
d.innerHTML='<svg viewBox="0 0 340 120"><path class="a" pathLength="1" d="M6 40C60 40 80 62 150 60"/><path class="w" pathLength="1" d="M150 60C185 62 190 108 232 112"/><path class="r" pathLength="1" d="M150 60C215 56 240 12 334 14"/></svg><b>Find the wrong turn.</b>';
document.body.append(d);const go=()=>d.remove();d.addEventListener('click',go);d.addEventListener('animationend',e=>{if(e.animationName==='boot-out')go()});setTimeout(go,2400)})()
