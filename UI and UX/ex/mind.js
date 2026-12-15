/* The mind: a human head made of particles, in the open right side of the first screen.
   Home positions come from mind-data.js. Each particle's displacement from home is simulated on the GPU
   (a spring, plus whatever the pointer does to it), so it always finds its way back. */
import { calm, loadThree } from './three-kit.js';
// The particle data (1.1 MB compressed) is fetched only when the head is actually drawn, and not at all for
// visitors who asked the browser to save data or are on a 2G connection.
let count, head, data;
const net = navigator.connection, lowData = !!(net && (net.saveData || /(^|-)2g$/.test(net.effectiveType || '')));

const story = document.getElementById('story'), box = story?.querySelector('.story-view');
const first = box?.querySelector('.chapter');
if (box && first && !lowData) start().catch(e => console.warn('The particle head is not shown.', e));

function decode() {
  const raw = Uint8Array.from(atob(data), c => c.charCodeAt(0)), n = count;
  const p16 = new Int16Array(raw.buffer, 0, n * 3), nrm = new Int8Array(raw.buffer, n * 6, n * 3);
  const home = new Float32Array(n * 3), normal = new Float32Array(n * 3), tone = new Float32Array(n), kind = new Float32Array(n);
  for (let i = 0; i < n * 3; i++) { home[i] = p16[i] / 16000; normal[i] = nrm[i] / 127; }
  for (let i = 0; i < n; i++) { tone[i] = raw[n * 9 + i] / 255; kind[i] = raw[n * 10 + i]; }
  return { home, normal, tone, kind };
}

// shared by the simulation and the drawing, so both agree on where a particle sits on screen
const PLACE = `
  uniform float uTime, uDissolve, uScale, uDark; uniform mat3 uTurn; uniform vec2 uCentre, uView;
  vec3 rest(vec3 h, vec3 n, float seed, float kind){
    vec3 p=h;
    p*=1.+.007*sin(uTime*1.15);                                                    // breathing
    p+=n*(.011*sin(h.y*9.-uTime*1.7+h.z*4.))*step(kind,.5);                         // waves across the face
    float brain=step(4.5,kind);
    float chest=step(2.5,kind)*step(kind,3.5)*smoothstep(-1.0,-1.9,h.y);              // the upper chest breathes, the shoulders rise a little
    p+=n*.03*chest*sin(uTime*1.3); p.y+=.02*chest*sin(uTime*1.3-.6);
    p+=vec3(sin(uTime*.9+seed*60.),cos(uTime*.7+seed*90.),sin(uTime*.8+seed*40.))*mix(.004+step(3.5,kind)*.05+step(2.5,kind)*.012,.0014,brain);
    vec3 bc=vec3(.025,.47,-.15); float beat=pow(.5+.5*sin(uTime*2.1),10.);
    p=mix(p,bc+(p-bc)*(1.+.02*beat+.008*sin(uTime*.9)),brain);
    p+=(n+vec3(sin(seed*91.),cos(seed*57.),sin(seed*23.)))*uDissolve*uDissolve*(.5+seed*1.4);
    return p;
  }
  vec3 onScreen(vec3 p){                    // pixels from the middle of the canvas, y up; z is depth
    vec3 pv=vec3(0.,-1.1,0.); vec3 q=uTurn*(p-pv)+pv; float k=6./(6.-q.z);
    return vec3(uCentre+q.xy*uScale*k, q.z);
  }`;

async function start() {
  const [THREE, mind] = await Promise.all([loadThree(), import('./mind-data.js')]);
  ({ count, head, data } = mind);
  const d = decode(), phone = innerWidth < 700;
  const canvas = document.createElement('canvas'); canvas.id = 'mind-canvas'; canvas.setAttribute('role', 'img');
  canvas.setAttribute('aria-label', 'A human bust, head to collarbones, made of thousands of drifting points of light');

  let renderer;
  try { renderer = new THREE.WebGLRenderer({ canvas, alpha: true, antialias: false, premultipliedAlpha: true, powerPreference: 'high-performance' }); }
  catch { return flatPicture(canvas, d); }
  const canSimulate = renderer.capabilities.isWebGL2 && (renderer.extensions.has('EXT_color_buffer_float') || renderer.extensions.has('EXT_color_buffer_half_float'));
  box.insertBefore(canvas, box.firstChild);

  // adaptive density: the data is shuffled, so drawing the first N points is the same head, thinner
  let drawn = Math.min(head, phone ? 42000 : (navigator.hardwareConcurrency || 4) <= 4 ? 60000 : head);
  const side = Math.ceil(Math.sqrt(count)), rows = Math.ceil(count / side);

  const seeds = new Float32Array(count), ref = new Float32Array(count * 2);
  let s = 7; for (let i = 0; i < count; i++) { s = (s * 16807) % 2147483647; seeds[i] = s / 2147483647; ref[i * 2] = (i % side + .5) / side; ref[i * 2 + 1] = (Math.floor(i / side) + .5) / rows; }

  const shared = { uDark: { value: window.sikoraPrefs?.theme?.() === 'dark' ? 1 : 0 }, uTime: { value: 0 }, uDissolve: { value: 0 }, uScale: { value: 200 }, uTurn: { value: new THREE.Matrix3() },
    uCentre: { value: new THREE.Vector2() }, uView: { value: new THREE.Vector2(1, 1) } };

  // ---------- simulation: rg = offset in pixels, ba = velocity ----------
  const camera = new THREE.OrthographicCamera(-1, 1, 1, -1, 0, 1);
  let targets = null, flip = 0, sim = null, simScene = null;
  const pointer = { x: 1e5, y: 1e5, vx: 0, vy: 0, wave: 9, wx: 0, wy: 0, on: 0 };
  if (canSimulate) {
    const tex = (arr, size, other) => { const a = new Float32Array(side * rows * 4);
      for (let i = 0; i < count; i++) { for (let k = 0; k < size; k++) a[i * 4 + k] = arr[i * size + k]; a[i * 4 + 3] = other[i]; }
      const t = new THREE.DataTexture(a, side, rows, THREE.RGBAFormat, THREE.FloatType); t.needsUpdate = true; return t; };
    const make = () => new THREE.WebGLRenderTarget(side, rows, { type: THREE.HalfFloatType, minFilter: THREE.NearestFilter, magFilter: THREE.NearestFilter, depthBuffer: false });
    targets = [make(), make()];
    sim = new THREE.ShaderMaterial({
      uniforms: { ...shared, uState: { value: null }, uHome: { value: tex(d.home, 3, seeds) }, uNormal: { value: tex(d.normal, 3, d.kind) },
        uPointer: { value: new THREE.Vector2() }, uMove: { value: new THREE.Vector2() }, uWave: { value: new THREE.Vector3(0, 0, 9) }, uDt: { value: .016 }, uOn: { value: 0 } },
      vertexShader: 'void main(){gl_Position=vec4(position.xy,0.,1.);}',
      fragmentShader: PLACE + `
        uniform sampler2D uState,uHome,uNormal; uniform vec2 uPointer,uMove; uniform vec3 uWave; uniform float uDt,uOn;
        void main(){
          vec2 uv=gl_FragCoord.xy/vec2(${side}.,${rows}.);
          vec4 st=texture2D(uState,uv), h=texture2D(uHome,uv), n=texture2D(uNormal,uv);
          vec2 off=st.rg, vel=st.ba; float seed=h.a;
          vec2 pos=onScreen(rest(h.rgb,n.rgb,seed,n.a)).xy+off;
          float R=uScale*.62;
          vec2 away=pos-uPointer; float dist=length(away)+.001; vec2 dir=away/dist;
          float near=exp(-dist*dist/(R*R*.42))*uOn;
          float br=step(4.5,n.a), soft=1.-br*.7; vec2 force=-off*(26.+seed*26.)*(1.+br*1.4)-vel*(5.2+seed*2.);
          force+=dir*near*R*(34.+seed*20.)*soft;                                    // push apart
          force+=vec2(-dir.y,dir.x)*near*R*(16.*(step(.5,seed)*2.-1.))*soft;         // stream around the pointer
          force+=uMove*exp(-dist*dist/(R*R*.7))*uOn*(9.+seed*14.);              // dragged along: the trail
          if(seed>.86){ float ring=exp(-pow((dist-R*.75)/(R*.45),2.))*uOn; force-=dir*ring*R*(9.+seed*8.); }   // a few follow
          vec2 w=pos-uWave.xy; float wd=length(w)+.001;
          force+=w/wd*exp(-pow((wd-uWave.z*uScale*2.6)/(uScale*.12),2.))*max(0.,1.-uWave.z)*uScale*26.;
          vel+=force*uDt; off+=vel*uDt;
          gl_FragColor=vec4(off,vel);
        }`,
    });
    simScene = new THREE.Scene(); const quad = new THREE.Mesh(new THREE.PlaneGeometry(2, 2), sim); quad.frustumCulled = false; simScene.add(quad);
  }

  // ---------- the particles ----------
  const geo = new THREE.BufferGeometry();
  geo.setAttribute('position', new THREE.BufferAttribute(d.home, 3)); geo.setAttribute('aNormal', new THREE.BufferAttribute(d.normal, 3));
  geo.setAttribute('aTone', new THREE.BufferAttribute(d.tone, 1)); geo.setAttribute('aKind', new THREE.BufferAttribute(d.kind, 1));
  geo.setAttribute('aSeed', new THREE.BufferAttribute(seeds, 1)); geo.setAttribute('aRef', new THREE.BufferAttribute(ref, 2));
  const material = new THREE.ShaderMaterial({
    uniforms: { ...shared, uState: { value: null }, uPixel: { value: 1 }, uIntro: { value: calm ? 1 : 0 }, uPointer: { value: new THREE.Vector2(1e5, 1e5) }, uOn: { value: 0 } },
    transparent: true, depthTest: false, depthWrite: false, premultipliedAlpha: true,
    vertexShader: PLACE + `
      attribute vec3 aNormal; attribute float aTone,aKind,aSeed; attribute vec2 aRef;
      uniform sampler2D uState; uniform float uPixel,uIntro,uOn; uniform vec2 uPointer;
      varying vec4 vColor; varying float vSoft;
      void main(){
        float seed=aSeed, kind=aKind;
        float brain=step(4.5,kind), arc=step(5.5,kind)*step(kind,6.5), spark=step(6.5,kind);
        vec3 p0=position;
        float life=fract(uTime*.28+seed*3.), burstId=floor(seed*7.), burst=smoothstep(0.,.05,fract(uTime/8.5+burstId/7.))*(1.-smoothstep(.12,.3,fract(uTime/8.5+burstId/7.)));
        p0+=aNormal*spark*(.02+life*.34)*(.5+seed);
        vec3 p=rest(p0,aNormal,seed,kind);
        vec3 sc=onScreen(p);
        vec2 off=texture2D(uState,aRef).rg;
        // arriving: the points gather from a wide cloud
        float in_=smoothstep(0.,1.,clamp(uIntro*1.7-seed*.7,0.,1.));
        sc.xy+=off+(vec2(cos(seed*700.),sin(seed*400.))*uScale*(1.2+seed*2.))*(1.-in_);
        gl_Position=vec4(sc.xy/(uView*.5),0.,1.);
        vec3 n=normalize(uTurn*aNormal);
        float facing=kind<.5||(kind>2.5&&kind<3.5)? smoothstep(-.12,.28,n.z) : 1.;
        float light=clamp(dot(n,normalize(vec3(-.3,.45,.84))),0.,1.);
        float rim=pow(1.-clamp(abs(n.z),0.,1.),2.2);
        float ink=clamp(aTone+(kind<.5?(1.-light)*.44+rim*.5-.08:0.),0.,1.);
        vec3 silver=mix(vec3(.60,.65,.63),vec3(.96,.98,.96),uDark), steel=mix(vec3(.25,.34,.32),vec3(.58,.68,.63),uDark), graphite=mix(vec3(.045,.11,.09),vec3(.20,.31,.26),uDark);
        vec3 col=ink<.5? mix(silver,steel,ink*2.) : mix(steel,graphite,(ink-.5)*2.);
        float warm=step(.93,fract(seed*17.31));
        col=mix(col,vec3(1.,.455,.14),warm*.92);
        if(kind>1.5&&kind<2.5) col=mix(vec3(1.,.455,.14),vec3(.85,.32,.02),seed);
        // a pulse of thought spreads out from the middle of the head
        float ph=fract(uTime/7.5);
        float pulse=exp(-pow((length(position-vec3(0.,.35,0.))-ph*3.2)*11.,2.))*(1.-ph)*step(.05,ph);
        col=mix(col,vec3(1.,.55,.18),clamp(pulse*.45,0.,1.));
        float shimmer=.82+.18*sin(uTime*(1.2+seed*2.)+seed*80.);
        float dk=uDark;
        // ---- the brain: amber in the folds, orange and gold on the crests, light that runs through it ----
        float fold=smoothstep(.3,.7,aTone), topGlow=smoothstep(.35,.8,position.y);
        float sweep=pow(.5+.5*sin(position.z*8.5-uTime*2.0+position.y*3.),7.);
        float beat=pow(.5+.5*sin(uTime*2.1),10.);
        float nearP=exp(-pow(length(sc.xy-uPointer)/(uScale*.55),2.))*uOn;
        vec3 bn=normalize(uTurn*aNormal); float bl=clamp(dot(bn,normalize(vec3(-.3,.55,.8)))*.5+.5,0.,1.);
        vec3 deep=vec3(.45,.07,.01), orange=vec3(1.,.40,.05), gold=vec3(1.,.78,.3);
        vec3 bcol=mix(deep,orange,smoothstep(.1,.75,fold)); bcol=mix(bcol,gold,pow(bl,3.)*fold*.8+topGlow*.28+sweep*.38+beat*.25+nearP*.4);
        bcol*=.5+.7*bl;
        float imp=0.; {
          float head_=fract(uTime*.45+aNormal.x*.5+.5); float dd=abs(aTone-head_); dd=min(dd,1.-dd); imp=exp(-dd*dd*900.);
        }
        vec3 arcCol=mix(vec3(1.,.5,.12),vec3(1.,.9,.6),imp);
        vec3 sparkCol=vec3(1.,.8,.4);
        if(brain>.5){ col=arc>.5?arcCol:spark>.5?sparkCol:bcol; }
        float far=smoothstep(-.9,.7,sc.z);
        float alpha=facing*shimmer*mix(.55,1.,far)*.93*(kind<.5?.55+ink*.45:kind<1.5?.3:kind<2.5?.95:kind<3.5?.55:.42);
        alpha=max(alpha,(1.-facing)*.05);
        if(brain>.5){ float ba=.38+.42*fold; ba=arc>.5?.45+.55*imp+nearP*.3:ba; ba=spark>.5?burst*(1.-life)*.95:ba; alpha=ba*(.85+.15*far)*(.88+.12*shimmer); if(arc<.5&&spark<.5) alpha*=mix(.18,1.,smoothstep(-.35,.25,bn.z)); alpha*=1.+beat*.1; }
        { float isB=step(2.5,kind)*step(kind,3.5)*step(position.y,-1.0);                  // chest and shoulders thin out toward their edges
          float lowF=1.-smoothstep(-2.0,-3.0,position.y), sideF=1.-.55*smoothstep(1.05,1.6,abs(position.x));
          alpha*=mix(1.,lowF*sideF,isB); alpha*=1.+isB*.35; }
        alpha*=1.+dk*.28*(1.-brain);                                                      // light points need a little more weight on dark
        alpha=alpha*(1.-uDissolve)*in_;
        // a few points are larger, soft glows
        float glow=step(.985,seed)*step(.5,warm+step(2.5,kind)*(1.-brain)+brain*(1.-arc)*(1.-spark));
        vSoft=glow;
        float size=uScale*.0092*(.5+seed*.85+step(.97,fract(seed*7.7))*1.1)*(.78+far*.4)*(1.+pulse*.9);
        if(kind>1.5&&kind<2.5) size*=1.25;
        if(brain>.5){ size=uScale*(arc>.5?.0062:spark>.5?.008:.0078)*(.7+seed*.7)*(.8+far*.4)*(1.+imp*(arc>.5?2.2:0.)+sweep*.25+nearP*.4+beat*.2)*(spark>.5?(1.-life*.5):1.); }
        size*=1.+glow*5.;
        gl_PointSize=max(1.,size*uPixel);
        vColor=vec4(glow>.5?vec3(1.,.5,.12):col, glow>.5?alpha*(brain>.5?.16:.2):alpha);
      }`,
    fragmentShader: `
      varying vec4 vColor; varying float vSoft;
      void main(){
        float r=length(gl_PointCoord*2.-1.); if(r>1.) discard;
        float a=vColor.a*(vSoft>.5? pow(1.-r,2.) : smoothstep(1.,.45,r));
        if(a<.01) discard;
        gl_FragColor=vec4(vColor.rgb*a,a);
      }`,
  });
  const scene = new THREE.Scene(), points = new THREE.Points(geo, material); points.frustumCulled = false; scene.add(points);
  const geo2 = new THREE.BufferGeometry(); for (const k in geo.attributes) geo2.setAttribute(k, geo.attributes[k]);
  const brainPts = new THREE.Points(geo2, material); brainPts.frustumCulled = false; brainPts.renderOrder = 1; scene.add(brainPts);   // drawn after the skin, so it shows through it
  const brainShare = phone ? .6 : 1, setRange = () => { geo.setDrawRange(0, Math.min(drawn, head)); geo2.setDrawRange(head, Math.round((count - head) * brainShare * Math.min(1, drawn / 60000 + .3))); };
  setRange();

  // ---------- placing it in the free space ----------
  let w = 1, h = 1, ratio = Math.min(devicePixelRatio, phone ? 2 : 1.75);
  const place = () => {
    const b = box.getBoundingClientRect(), t = first.getBoundingClientRect(), wide = innerWidth > 900, flat = story.classList.contains('flat');
    // without the scroll story the chapters simply stack, so the head sits beside the first one only
    canvas.style.display = flat && !wide ? 'none' : '';
    if (flat) { canvas.style.top = Math.max(0, t.top - b.top - 60) + 'px'; canvas.style.height = Math.max(560, t.height + 80) + 'px'; canvas.style.bottom = 'auto'; }
    else { canvas.style.top = canvas.style.height = canvas.style.bottom = ''; }
    w = box.clientWidth; h = flat ? Math.max(560, Math.round(t.height + 80)) : box.clientHeight;
    renderer.setPixelRatio(ratio); renderer.setSize(w, h, false);
    const header = document.querySelector('.dock')?.getBoundingClientRect().bottom || 80;
    // the room left over: beside the words on wide screens, above them on narrow ones
    let left = 0, right = w, top = Math.max(8, header - Math.max(0, b.top) + 8), bottom = h - 12;
    if (wide) { left = t.right - b.left + 24; right = w - 40; if (flat) { top = 10; bottom = h - 10; } }
    else { bottom = Math.max(top + 150, t.top - b.top - 8); right = w - 20; }
    const rw = right - left, rh = bottom - top;
    // wide screens: the figure fills the free right side and bleeds off the right and bottom edges; narrow ones keep the whole bust in view
    const unit = wide ? Math.min(rh / 3.2, rw / 3.3) : Math.min(rh / 3.55, rw / 3.15);
    const cx = (left + right) / 2 - w / 2 + (wide ? unit * .1 : 0);
    const cy = wide ? h / 2 - top - .98 * unit : h / 2 - (top + bottom) / 2 + unit * .75;
    shared.uScale.value = base.s = unit; shared.uView.value.set(w, h);
    base.x = cx; base.y = cy; shared.uCentre.value.set(cx, cy);
    material.uniforms.uPixel.value = ratio;
    canvas.dataset.box = [left, top, right, bottom].map(Math.round).join(',');
    if (targets) for (const rt of targets) { renderer.setRenderTarget(rt); renderer.setClearColor(0, 0); renderer.clear(); renderer.setRenderTarget(null); }
    kick();
  };

  const yaw = -.6, pitch = .03, look = { x: 0, y: 0 }, spin = { x: 0, y: 0, vx: 0, vy: 0, down: false, px: 0, py: 0, idle: 0 };
  const turn = new THREE.Matrix4(), euler = new THREE.Euler();
  const amp = calm ? .55 : 1, base = { x: 0, y: 0, s: 200 }, unitPx = () => base.s;
  let frames2 = 0, raf = 0, last = 0, visible = true, goal = 0, slow = 0, frames = 0, clock = 0;
  const frame = ms => {
    raf = 0; const dt = Math.min(.033, last ? (ms - last) / 1000 : .016); last = ms; clock += dt;
    const dis = shared.uDissolve.value += (goal - shared.uDissolve.value) * Math.min(1, dt * 7);
    canvas.style.visibility = dis > .985 ? 'hidden' : 'visible';
    if (dis > .985 && goal >= 1) return;                       // scrolled past: stop until it is needed again
    shared.uTime.value = clock * (calm ? .6 : 1);
    material.uniforms.uIntro.value = Math.min(1, material.uniforms.uIntro.value + dt * .55);
    const px = pointer.on ? pointer.x / (w / 2) : 0, py = pointer.on ? pointer.y / (h / 2) : 0;
    look.x += (px - look.x) * Math.min(1, dt * 2.5); look.y += (py - look.y) * Math.min(1, dt * 2.5);
    if (!spin.down) { spin.x += spin.vx * dt; spin.y += spin.vy * dt; spin.vx *= Math.exp(-dt * 2.5); spin.vy *= Math.exp(-dt * 2.5);
      if ((spin.idle += dt) > 2.5) { const k = Math.min(1, dt * .8); spin.x -= spin.x * k; spin.y -= spin.y * k; } }
    spin.x = Math.max(-1.5, Math.min(1.5, spin.x)); spin.y = Math.max(-.55, Math.min(.55, spin.y));
    euler.set(pitch + Math.sin(clock * .62) * .06 * amp - look.y * .22 + spin.y, yaw + look.x * .45 + spin.x + Math.sin(clock * .45) * .3 * amp, Math.sin(clock * .33 + 1) * .05 * amp - look.x * .06, 'YXZ');
    // the whole head floats and drifts in space, and leans a little toward the pointer (parallax)
    shared.uCentre.value.set(base.x + Math.sin(clock * .5) * unitPx() * .035 * amp + look.x * unitPx() * .06,
                             base.y + Math.sin(clock * .8) * unitPx() * .03 * amp - look.y * unitPx() * .04);
    shared.uScale.value = base.s * (1 + Math.sin(clock * 1.15) * .012 * amp);
    shared.uTurn.value.setFromMatrix4(turn.makeRotationFromEuler(euler));
    if (sim) {
      const u = sim.uniforms;
      material.uniforms.uPointer.value.set(pointer.x, pointer.y); material.uniforms.uOn.value = pointer.on; u.uPointer.value.set(pointer.x, pointer.y); u.uMove.value.set(pointer.vx, pointer.vy); u.uOn.value = pointer.on;
      pointer.wave = Math.min(9, pointer.wave + dt * 1.1); u.uWave.value.set(pointer.wx, pointer.wy, pointer.wave);
      pointer.vx *= Math.exp(-dt * 9); pointer.vy *= Math.exp(-dt * 9);
      const step = dt / 2; u.uDt.value = step;
      for (let k = 0; k < 2; k++) {                             // two small steps keep the springs stable
        u.uState.value = targets[flip].texture; renderer.setRenderTarget(targets[1 - flip]); renderer.render(simScene, camera); flip = 1 - flip;
      }
      renderer.setRenderTarget(null); material.uniforms.uState.value = targets[flip].texture;
    }
    renderer.render(scene, camera); frames2++;
    // slow device: thin the cloud once, then lower the resolution
    if (frames < 120 && material.uniforms.uIntro.value >= 1) { frames++; slow += dt;
      if (frames === 120 && slow / 120 > .026) { drawn = Math.max(36000, Math.round(drawn * .75)); setRange(); ratio = 1; place(); } }
    if (visible && !document.hidden) raf = requestAnimationFrame(frame);
  };
  const kick = () => { if (!raf && visible) { last = 0; raf = requestAnimationFrame(frame); } };

  // ---------- pointer and finger ----------
  const move = (x, y) => {
    const r = canvas.getBoundingClientRect(), nx = x - r.left - w / 2, ny = h / 2 - (y - r.top);
    if (spin.down) { const dx = x - spin.px, dy = y - spin.py; spin.x += dx * .009; spin.y += dy * .006; spin.vx = dx * .009 * 50; spin.vy = dy * .006 * 50; spin.idle = 0; }
    spin.px = x; spin.py = y;
    if (pointer.on) { pointer.vx += (nx - pointer.x) * 14; pointer.vy += (ny - pointer.y) * 14; }
    pointer.x = nx; pointer.y = ny; pointer.on = 1; kick();
  };
  const press = (x, y) => { move(x, y); pointer.wx = pointer.x; pointer.wy = pointer.y; pointer.wave = 0; };
  const leave = () => { pointer.on = 0; pointer.vx = pointer.vy = 0; };
  {
    box.addEventListener('pointermove', e => { if (e.pointerType !== 'touch') move(e.clientX, e.clientY); }, { passive: true });
    box.addEventListener('pointerdown', e => { if (e.pointerType !== 'touch' && !e.target.closest('button,a')) { press(e.clientX, e.clientY); spin.down = true; spin.px = e.clientX; spin.py = e.clientY; box.classList.add('mind-drag'); } });
    addEventListener('pointerup', () => { spin.down = false; spin.idle = 0; box.classList.remove('mind-drag'); });
    box.addEventListener('pointerleave', leave);
    // touch events keep arriving while the page scrolls, so a finger can stir the cloud without trapping the scroll
    box.addEventListener('touchstart', e => { if (!e.target.closest('button,a')) press(e.touches[0].clientX, e.touches[0].clientY); }, { passive: true });
    box.addEventListener('touchmove', e => move(e.touches[0].clientX, e.touches[0].clientY), { passive: true });
    box.addEventListener('touchend', leave); box.addEventListener('touchcancel', leave);
  }

  addEventListener('sikora:stage', e => { goal = Math.min(1, Math.max(0, (e.detail - .08) / .6)); kick(); });
  new ResizeObserver(place).observe(box); new ResizeObserver(place).observe(first);
  new MutationObserver(place).observe(story, { attributes: true, attributeFilter: ['class'] });
  new IntersectionObserver(([e]) => { visible = e.isIntersecting; if (visible) kick(); }).observe(box);
  document.addEventListener('visibilitychange', () => { if (!document.hidden) kick(); });
  document.fonts?.ready.then(place);
  addEventListener('sikora:theme', e => { shared.uDark.value = e.detail === 'dark' ? 1 : 0; kick(); });
  place(); story.dataset.mind = 'on';
  window.__mind = { frames: () => frames2, renderer, simulating: !!sim, drawn: () => drawn, dissolve: () => shared.uDissolve.value };
}

// no WebGL at all: the same head, drawn once with 2D dots
function flatPicture(canvas, d) {
  const c = document.createElement('canvas'); c.id = canvas.id; c.setAttribute('role', 'img'); c.setAttribute('aria-label', canvas.getAttribute('aria-label'));
  box.insertBefore(c, box.firstChild);
  const draw = () => {
    const b = box.getBoundingClientRect(), t = first.getBoundingClientRect(), wide = innerWidth > 900, flat = story.classList.contains('flat');
    c.style.display = flat && !wide ? 'none' : '';
    if (flat) { c.style.top = Math.max(0, t.top - b.top - 60) + 'px'; c.style.height = Math.max(560, t.height + 80) + 'px'; c.style.bottom = 'auto'; }
    const w = c.width = box.clientWidth, h = c.height = flat ? Math.max(560, Math.round(t.height + 80)) : box.clientHeight, g = c.getContext('2d'); if (!g) return;
    const left = wide ? t.right - b.left + 24 : 0, bottom = wide ? h : t.top - b.top, unit = Math.min(bottom / 3.9, (w - left) / 3.2);
    const cx = (left + w) / 2, cy = bottom / 2 - unit * .8, a = -.8, cos = Math.cos(a), sin = Math.sin(a);
    for (let i = 0; i < Math.min(count, 20000); i++) {
      const x = d.home[i * 3], y = d.home[i * 3 + 1], z = d.home[i * 3 + 2];
      if (d.kind[i] === 0 && -d.normal[i * 3] * sin + d.normal[i * 3 + 2] * cos < 0) continue;
      g.globalAlpha = .25 + d.tone[i] * .6; g.fillStyle = i % 14 === 0 || d.kind[i] === 2 ? '#ff7424' : '#24403a';
      g.fillRect(cx + (x * cos + z * sin) * unit, cy - y * unit, 1.6, 1.6);
    }
  };
  new ResizeObserver(draw).observe(box); story.dataset.mind = 'on';
}
