/* The opening story: one cloud of points that rearranges itself as you scroll.
   working path -> four-agent network -> maths surface -> recursion tree -> Humo's voice. */
import { calm, loadThree } from './three-kit.js';

const story = document.getElementById('story'), stageBox = story.querySelector('.story-view');
const canvas = document.getElementById('story-canvas'), chapters = [...story.querySelectorAll('.chapter')];
const dots = [...story.querySelectorAll('.story-dots button')], overview = document.getElementById('view-overview');

const showStory = () => { story.hidden = overview.hidden; if (!story.hidden) window.ScrollTrigger?.refresh(); };
new MutationObserver(showStory).observe(overview, { attributes: true, attributeFilter: ['hidden'] });
// the composer stays out of the way while the story fills the screen
const inStory = () => { const r = story.getBoundingClientRect(); document.body.classList.toggle('in-story', !story.hidden && !story.classList.contains('flat') && r.bottom > innerHeight * .75); };
addEventListener('scroll', inStory, { passive: true }); addEventListener('resize', inStory); inStory();
const skip = () => document.querySelector('.main').scrollIntoView({ behavior: calm ? 'auto' : 'smooth' });
story.querySelector('.story-skip').addEventListener('click', skip);
document.getElementById('story-ask').addEventListener('click', () => { document.body.classList.remove('in-story'); document.getElementById('composer-input').focus({ preventScroll: true }); });

const flat = () => { story.classList.add('flat'); document.body.classList.remove('in-story'); };

async function start() {
  const THREE = await loadThree();
  const phone = innerWidth < 700, N = phone ? 6500 : 15000;
  let seed = 7; const rnd = () => (seed = (seed * 16807) % 2147483647) / 2147483647;
  const gauss = () => (rnd() + rnd() + rnd() - 1.5) / 1.5;
  const V = (x, y, z) => new THREE.Vector3(x, y, z);
  const C = Object.fromEntries(Object.entries({ pine: '#1b4237', deep: '#0f2c24', orange: '#ff7424', mint: '#3f9a72', sage: '#9cbfae', butter: '#ffdf85', cream: '#fff3cf', leaf: '#8fe0b0' })
    .map(([k, v]) => [k, new THREE.Color(v)]));

  // Each formation writes N positions and colours.
  const shapes = [], flows = [];
  let along = -1;                                       // set by a formation: 0..1 along its structure
  const shape = fn => { const p = new Float32Array(N * 3), c = new Float32Array(N * 3), f = new Float32Array(N); flows.push(f);
    for (let i = 0; i < N; i++) { along = -1; const [v, col] = fn(i, i / N); f[i] = along; p.set([v.x, v.y, v.z], i * 3); c.set([col.r, col.g, col.b], i * 3); }
    shapes.push({ p, c }); };

  // 0 · a line of working that bends the wrong way, plus the way it should have gone
  const main = new THREE.CatmullRomCurve3([V(-4.2, 1.5, 0), V(-2.7, 1.2, .9), V(-1.2, .2, .2), V(.1, .5, -.7)]);
  const wrong = new THREE.CatmullRomCurve3([V(.1, .5, -.7), V(.7, -.8, .4), V(1.6, -1.9, 1.2)]);
  const right = new THREE.CatmullRomCurve3([V(.1, .5, -.7), V(1.4, 1.35, -.2), V(2.7, .8, .5), V(4.2, 1.3, 0)]);
  const around = (center, r) => center.clone().add(V(gauss() * r, gauss() * r, gauss() * r));
  shape(i => {
    const k = rnd();
    if (k < .34) { const t = rnd(); along = t * .5; return [around(main.getPoint(t), .2), C.pine]; }
    if (k < .58) { const t = rnd(); along = .5 + t * .45; return [around(wrong.getPoint(t), .2), C.orange]; }
    if (k < .68) { const a = rnd() * 6.283, b = Math.acos(2 * rnd() - 1), r = .42 + gauss() * .04; return [V(1.6 + Math.sin(b) * Math.cos(a) * r, -1.9 + Math.cos(b) * r, 1.2 + Math.sin(b) * Math.sin(a) * r), C.orange]; }
    if (k < .86) { const t = rnd(); return [around(right.getPoint(t), .13), C.sage]; }
    return [V(gauss() * 8, gauss() * 5, gauss() * 5 - 2), C.sage];
  });
  // 1 · four layers for the four agents
  const layers = [4, 6, 6, 3], nodes = [];
  layers.forEach((n, l) => { for (let j = 0; j < n; j++) nodes.push({ l, p: V(-3 + l * 2, (j - (n - 1) / 2) * .86, Math.sin(j * 2.3 + l) * .8) }); });
  const edges = []; nodes.forEach(a => nodes.forEach(b => { if (b.l === a.l + 1) edges.push([a.p, b.p]); }));
  const layerColour = [C.orange, C.pine, C.mint, C.deep];
  shape(i => {
    if (rnd() < .6) { const n = nodes[Math.floor(rnd() * nodes.length)]; along = n.l / 3; const a = rnd() * 6.283, b = Math.acos(2 * rnd() - 1), r = .23 * Math.cbrt(rnd());
      return [n.p.clone().add(V(Math.sin(b) * Math.cos(a) * r, Math.cos(b) * r, Math.sin(b) * Math.sin(a) * r)), layerColour[n.l]]; }
    const [a, b] = edges[Math.floor(rnd() * edges.length)], t = rnd(), q = a.clone().lerp(b, t); along = (q.x + 3) / 6; return [around(q, .018), C.sage];
  });
  // 2 · a saddle surface with its contour lines picked out
  const side = Math.ceil(Math.sqrt(N));
  shape(i => {
    const u = (i % side) / (side - 1) * 2 - 1, w = Math.floor(i / side) / (side - 1) * 2 - 1;
    const h = (u * u - w * w) * 1.25 + Math.sin(u * 3.1) * Math.cos(w * 3.1) * .28;
    const band = Math.abs(((h * 2.6) % 1 + 1) % 1 - .5) < .09;
    along = (u + 1) / 2;
    return [V(u * 2.8, h, w * 2.3), band ? C.orange : h > 0 ? C.pine : C.mint];
  });
  // 3 · the call tree of a recursive function
  const calls = [], links = [];
  (function grow(x, y, depth, span, z) { const p = V(x, y, z); calls.push({ p, depth });
    if (depth < 4) [-1, 1].forEach(s => { const q = grow(x + s * span, y - 1.02, depth + 1, span * .5, z + s * .35 * (depth % 2 ? 1 : -1)); links.push([p, q]); });
    return p; })(0, 2.1, 0, 2.1, 0);
  shape(i => {
    if (rnd() < .55) { const n = calls[Math.floor(Math.pow(rnd(), 1.5) * calls.length)]; along = n.depth / 4;
      return [around(n.p, .13 - n.depth * .015), n.depth === 4 ? C.orange : n.depth ? C.pine : C.mint]; }
    const [a, b] = links[Math.floor(rnd() * links.length)], q = a.clone().lerp(b, rnd()); along = (2.1 - q.y) / 4.1; return [around(q, .022), C.sage];
  });
  // 4 · a voice: rings that ripple, on the dusk background
  shape((i, f) => {
    if (i % 5 === 0) return [V(gauss() * 8, gauss() * 4.6, gauss() * 4 - 2), C.leaf];
    const ring = i % 7; along = ring / 7; const a = rnd() * 6.283, r = .75 + ring * .4 + Math.sin(a * (3 + ring)) * .08 + gauss() * .025;
    return [V(Math.cos(a) * r, Math.sin(a) * r, Math.sin(a * 2 + ring) * .3 - ring * .12), ring < 2 ? C.cream : ring < 5 ? C.butter : C.leaf];
  });

  const geo = new THREE.BufferGeometry();
  geo.setAttribute('position', new THREE.BufferAttribute(shapes[0].p, 3));
  shapes.forEach((s, k) => { geo.setAttribute('p' + k, new THREE.BufferAttribute(s.p, 3)); geo.setAttribute('c' + k, new THREE.BufferAttribute(s.c, 3)); });
  const fa = new Float32Array(N * 4); for (let i = 0; i < N; i++) for (let k = 0; k < 4; k++) fa[i * 4 + k] = flows[k][i];
  geo.setAttribute('fa', new THREE.BufferAttribute(fa, 4)); geo.setAttribute('fb', new THREE.BufferAttribute(flows[4], 1));
  geo.setAttribute('seed', new THREE.BufferAttribute(Float32Array.from({ length: N }, rnd), 1));
  const uniforms = { uStage: { value: 0 }, uTime: { value: 0 }, uPointer: { value: new THREE.Vector2(9, 9) }, uAspect: { value: 1 }, uSize: { value: 1 }, uRipple: { value: 9 }, uIntro: { value: calm ? 1 : 0 }, uDusk: { value: 0 } };
  const material = new THREE.ShaderMaterial({
    uniforms, transparent: true, depthWrite: true,
    vertexShader: `
      attribute vec3 p0,p1,p2,p3,p4,c0,c1,c2,c3,c4; attribute vec4 fa; attribute float fb,seed;
      uniform float uStage,uTime,uAspect,uSize,uRipple,uIntro; uniform vec2 uPointer;
      varying vec3 vColor; varying float vBlur, vFade, vPulse, vFog;
      float w(float k){ float t=clamp(uStage-k,0.,1.); float d=seed*.45; return smoothstep(0.,1.,clamp((t-d)/.55,0.,1.)); }
      void main(){
        float a=w(0.),b=w(1.),c=w(2.),d=w(3.);
        vec3 pos=mix(mix(mix(mix(p0,p1,a),p2,b),p3,c),p4,d);
        vColor=mix(mix(mix(mix(c0,c1,a),c2,b),c3,c),c4,d);
        float travel=sin(3.14159*fract(min(uStage,3.999)));
        // between formations the cloud swirls like something stirred, then settles
        vec3 swirl=vec3(sin(pos.y*1.7+uTime*.9)+cos(pos.z*2.1),sin(pos.z*1.9+uTime*1.1)+cos(pos.x*1.5),sin(pos.x*1.6+uTime*.8)+cos(pos.y*2.3));
        pos+=swirl*travel*(.18+.3*seed)+vec3(sin(seed*91.+uTime*.7),cos(seed*57.+uTime*.6),sin(seed*23.+uTime*.5))*.025;
        float f=mix(mix(mix(mix(fa.x,fa.y,a),fa.z,b),fa.w,c),fb,d);
        float head=fract(uTime*.22);
        vPulse=step(0.,f)*exp(-pow((fract(f-head+.5)-.5)*13.,2.))*(1.-travel);
        float voice=smoothstep(3.3,4.,uStage);
        pos.z+=sin(length(pos.xy)*5.-uTime*3.)*.14*voice;
        pos=mix(vec3(sin(seed*400.),cos(seed*300.),sin(seed*200.))*9.,pos,smoothstep(0.,1.,uIntro*1.4-seed*.4));
        vec4 mv=modelViewMatrix*vec4(pos,1.);
        vec4 clip=projectionMatrix*mv;
        vec2 off=clip.xy/clip.w-uPointer; off.x*=uAspect;
        float near=exp(-dot(off,off)*22.);
        float ring=exp(-pow((length(off)-uRipple*1.4)*9.,2.))*max(0.,1.-uRipple);
        clip.xy+=normalize(off+.0001)*(near*.085+ring*.07)*clip.w*vec2(1./uAspect,1.);
        gl_Position=clip;
        vBlur=clamp(abs(-mv.z-10.5)/6.,0.,1.);
        vFog=smoothstep(9.8,15.,-mv.z);
        vColor+=near*.35;
        vFade=mix(1.,.45,vBlur)*(1.+near*.3);
        gl_PointSize=uSize*(.55+seed*.9+step(.985,seed)*1.6)*(1.+vBlur*1.1+near+vPulse*.75)*(10./-mv.z);
      }`,
    fragmentShader: `
      varying vec3 vColor; varying float vBlur, vFade, vPulse, vFog; uniform float uDusk;
      void main(){
        vec2 q=gl_PointCoord*2.-1.; float r=dot(q,q); if(r>1.) discard;
        vec3 n=vec3(q.x,-q.y,sqrt(1.-r));
        float diff=max(dot(n,normalize(vec3(-.45,.7,.55))),0.);
        float spec=pow(max(dot(reflect(-normalize(vec3(-.45,.7,.55)),n),vec3(0.,0.,1.)),0.),18.);
        float rim=pow(1.-n.z,2.5)*max(n.x*.6-n.y*.8,0.);
        vec3 col=vColor*(.55+.66*diff)+spec*.55+rim*mix(vec3(1.,.55,.25),vec3(.55,.9,.7),uDusk)*.8;
        col=mix(col,mix(vec3(1.,.5,.12),vec3(1.,.93,.7),uDusk),vPulse*.8);
        col=mix(col,mix(vec3(.9,.89,.85),vec3(.015,.05,.04),uDusk),vFog*.65);
        float alpha=smoothstep(1.,1.-(.18+vBlur*.8),r)*vFade;
        if(alpha<.04) discard;
        gl_FragColor=vec4(col,alpha);
        #include <colorspace_fragment>
      }`,
  });

  const renderer = new THREE.WebGLRenderer({ canvas, antialias: false, alpha: true, powerPreference: 'high-performance' });
  let ratio = Math.min(devicePixelRatio, phone ? 1.5 : 1.75);
  const scene = new THREE.Scene(), camera = new THREE.PerspectiveCamera(38, 1, .1, 60);
  const group = new THREE.Group(); scene.add(group);
  const points = new THREE.Points(geo, material); points.frustumCulled = false; group.add(points);
  const lineSet = (pairs, colour) => { const l = new THREE.LineSegments(new THREE.BufferGeometry().setFromPoints(pairs.flat()), new THREE.LineBasicMaterial({ color: colour, transparent: true, opacity: 0, depthWrite: false })); group.add(l); return l; };
  const shadow = new THREE.Mesh(new THREE.PlaneGeometry(10, 5), new THREE.ShaderMaterial({ transparent: true, depthWrite: false, uniforms: { uA: { value: .2 } },
    vertexShader: 'varying vec2 vUv;void main(){vUv=uv;gl_Position=projectionMatrix*modelViewMatrix*vec4(position,1.);}',
    fragmentShader: 'varying vec2 vUv;uniform float uA;void main(){vec2 q=vUv*2.-1.;gl_FragColor=vec4(.04,.12,.09,uA*pow(max(0.,1.-dot(q,q)),2.));}' }));
  shadow.rotation.x = -Math.PI / 2; shadow.position.y = -2.75; group.add(shadow);
  const net = lineSet(edges, 0x1b4237), tree = lineSet(links, 0x1b4237);

  // camera for each chapter: [azimuth, elevation, distance]
  const views = [[0, .05, 11], [-.34, .12, 10.4], [.55, .46, 10.2], [-.12, .02, 10.8], [0, 0, 10]];
  let target = 0, stage = 0, w = 1, h = 1, visible = true, raf = 0, last = 0, slow = 0, frames = 0, drag = null, spin = 0;
  const pointer = { x: 9, y: 9, sx: 0, sy: 0 };
  const size = () => {
    w = stageBox.clientWidth; h = stageBox.clientHeight;
    renderer.setPixelRatio(ratio); renderer.setSize(w, h, false); camera.aspect = uniforms.uAspect.value = w / h;
    uniforms.uSize.value = (phone ? 4.4 : 5) * ratio * Math.min(1.15, h / 820);
    const wide = w > 900;
    camera.setViewOffset(w, h, wide ? -w * .21 : 0, wide ? 0 : h * .17, w, h);
    group.scale.setScalar(wide ? .86 : 1);
    camera.updateProjectionMatrix(); kick();
  };
  const frame = ms => {
    raf = 0; const t = ms / 1000, dt = Math.min(.05, t - last || .016); last = t;
    stage = calm ? target : stage + (target - stage) * Math.min(1, dt * 5);
    uniforms.uStage.value = stage; uniforms.uTime.value = calm ? 0 : t;
    uniforms.uIntro.value = Math.min(1, uniforms.uIntro.value + dt * .6);
    uniforms.uRipple.value = Math.min(9, uniforms.uRipple.value + dt * 1.1);
    const i = Math.min(3, Math.floor(stage)), f = Math.min(1, stage - i), e = f * f * (3 - 2 * f);
    const [az, el, dist] = views[i].map((v, k) => v + (views[i + 1][k] - v) * e);
    pointer.sx += ((pointer.x > 5 ? 0 : pointer.x) - pointer.sx) * Math.min(1, dt * 3);
    pointer.sy += ((pointer.y > 5 ? 0 : pointer.y) - pointer.sy) * Math.min(1, dt * 3);
    const a = az + pointer.sx * .22 + spin + (calm ? 0 : Math.sin(t * .17) * .08), b = el + pointer.sy * .14;
    const d = dist * Math.max(1, 1.05 / Math.min(1.05, camera.aspect));   // step back on narrow screens
    camera.position.set(Math.sin(a) * Math.cos(b) * d, Math.sin(b) * d, Math.cos(a) * Math.cos(b) * d); camera.lookAt(0, 0, 0);
    uniforms.uPointer.value.set(pointer.x, pointer.y);
    uniforms.uDusk.value = Math.min(1, Math.max(0, (stage - 3.2) / .6));
    shadow.material.uniforms.uA.value = .17 * (1 - uniforms.uDusk.value);
    net.material.opacity = Math.max(0, 1 - Math.abs(stage - 1) * 2.4) * .16;
    tree.material.opacity = Math.max(0, 1 - Math.abs(stage - 3) * 2.4) * .22;
    // on the first screen the particle head stands where this cloud would; it takes over as you scroll
    const shown = story.dataset.mind ? Math.min(1, Math.max(0, (stage - .12) / .55)) : 1;
    canvas.style.opacity = story.dataset.mind ? shown : '';
    if (shown > 0) renderer.render(scene, camera);
    // if the device cannot keep up, draw fewer, smaller points
    if (!calm && uniforms.uIntro.value >= 1 && frames < 90) { frames++; slow += dt; if (frames === 90 && slow / 90 > .024) { ratio = 1; geo.setDrawRange(0, Math.floor(N * .55)); size(); } }
    if (visible && !document.hidden && !calm) raf = requestAnimationFrame(frame);
  };
  const kick = () => { if (!raf) raf = requestAnimationFrame(frame); };
  new ResizeObserver(size).observe(stageBox);
  new IntersectionObserver(([x]) => { visible = x.isIntersecting; if (visible) kick(); }).observe(stageBox);
  document.addEventListener('visibilitychange', () => { if (!document.hidden && visible) kick(); });
  const where = e => { const r = canvas.getBoundingClientRect(); pointer.x = (e.clientX - r.left) / r.width * 2 - 1; pointer.y = 1 - (e.clientY - r.top) / r.height * 2; };
  stageBox.addEventListener('pointermove', e => { where(e); if (drag !== null) { spin -= (e.clientX - drag) * .004; drag = e.clientX; } if (calm) kick(); }, { passive: true });
  stageBox.addEventListener('pointerdown', e => { if (e.target.closest('button,a')) return; where(e); uniforms.uRipple.value = 0; drag = e.clientX; });
  addEventListener('pointerup', () => { drag = null; }); stageBox.addEventListener('pointerleave', () => { pointer.x = pointer.y = 9; });

  const setStage = value => {
    target = value; dispatchEvent(new CustomEvent('sikora:stage', { detail: value }));
    const current = Math.round(value);
    stageBox.classList.toggle('dusk', value > 3.45);
    dots.forEach((d, k) => d.setAttribute('aria-current', k === current ? 'step' : 'false'));
    kick();
  };
  // how much of the first screen the header already uses
  const dock = () => story.style.setProperty('--dock', innerWidth <= 900 ? Math.max(0, Math.round(story.getBoundingClientRect().top)) + 'px' : '0px');
  dock(); addEventListener('scroll', dock, { passive: true }); addEventListener('resize', dock); addEventListener('load', dock); setTimeout(dock, 1500);
  story.classList.add('live'); size(); inStory();
  window.__story = { renderer, setStage };      // used by the frame-rate readout and tests

  if (calm || !window.gsap || !window.ScrollTrigger) { flat(); return; }
  gsap.registerPlugin(ScrollTrigger);
  const trigger = ScrollTrigger.create({ trigger: story, start: 'top top', end: 'bottom bottom', onUpdate: s => setStage(s.progress * 4) });
  // chapter copy rises in and out as its formation arrives
  chapters.forEach((chapter, k) => {
    const tl = gsap.timeline({ scrollTrigger: { trigger: story, scrub: .4,
      start: () => 'top+=' + Math.max(0, (k - .55) / 4 * (story.offsetHeight - innerHeight)) + ' top',
      end: () => 'top+=' + (k + .55) / 4 * (story.offsetHeight - innerHeight) + ' top', invalidateOnRefresh: true } });
    const parts = chapter.children;
    if (k) tl.fromTo(chapter, { autoAlpha: 0 }, { autoAlpha: 1, duration: .35 }).fromTo(parts, { y: 60 }, { y: 0, stagger: .05, duration: .4 }, 0);
    else tl.set(chapter, { autoAlpha: 1 }).to({}, { duration: .35 });
    tl.to({}, { duration: .3 });
    if (k < 4) tl.to(chapter, { autoAlpha: 0, duration: .35 }).to(parts, { y: -50, stagger: .04, duration: .35 }, '<');
  });
  dots.forEach((d, k) => d.addEventListener('click', () => scrollTo({ top: trigger.start + (trigger.end - trigger.start) * k / 4, behavior: 'smooth' })));
  setStage(trigger.progress * 4);
}

start().catch(error => { console.warn('Opening story shown without 3D.', error); flat(); });
