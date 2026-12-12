/* The learning universe. Real mastery from /api/learner/dashboard lights the planets; the course outline (which topic follows which)
   is a suggested order, and a topic with no tracked concept shows as an unlit outline, never as invented progress.
   Two views of the same nodes: an orbiting universe, and a flat constellation you can read like a graph. */
import { calm, loadThree, makeStage } from './three-kit.js';
const view = document.getElementById('view-progress'), box = document.getElementById('sky-stage');
const layer = document.getElementById('sky-labels'), empty = document.getElementById('sky-empty');
const section = document.querySelector('.sky');
const apiFetch = window.tutorAuth?.apiFetch || fetch.bind(window);
const topicFor = (subject, name) => subject === 'mathematics'
  ? (/fraction/i.test(name) ? 'math_fractions' : /integration/i.test(name) ? 'math_calculus' : 'math_quadratic')
  : (/recurs/i.test(name) ? 'py_recursion' : /grid|boundary|matrix/i.test(name) ? 'py_indexing' : 'py_mutable');
const tone = p => p == null ? '#7f958b' : p < 60 ? '#ff7424' : p < 80 ? '#ffd166' : '#8fe0b0';
const statusOf = p => p == null ? 'Not started: no tracked concept yet' : p < 60 ? 'Needs review' : p < 80 ? 'Practising' : 'Strong';
function practise(id) {
  document.querySelector('.nav [data-view=practice]').click();
  let tries = 0; const wait = setInterval(() => { const pill = document.querySelector(`.practice-pill[data-topic="${id}"]`);
    if (pill || ++tries > 30) { clearInterval(wait); pill?.click(); } }, 100);
}
// the suggested order of topics. `topic` is the practice set that exists for it (none for some).
const OUTLINE = [
  { id: 'algebra', subject: 'mathematics', name: 'Algebra', match: /algebra|sign|fraction/i, topic: 'math_quadratic', after: [] },
  { id: 'geometry', subject: 'mathematics', name: 'Geometry', match: /geometr/i, topic: null, after: ['algebra'] },
  { id: 'trig', subject: 'mathematics', name: 'Trigonometry', match: /trig|sine|cosine/i, topic: null, after: ['geometry'] },
  { id: 'calculus', subject: 'mathematics', name: 'Calculus', match: /integra|deriv|limit|calcul/i, topic: 'math_calculus', after: ['algebra', 'trig'] },
  { id: 'variables', subject: 'python', name: 'Variables', match: /variable/i, topic: null, after: [] },
  { id: 'loops', subject: 'python', name: 'Loops', match: /loop|iterat/i, topic: null, after: ['variables'] },
  { id: 'functions', subject: 'python', name: 'Functions', match: /mutable|function|default|parameter/i, topic: 'py_mutable', after: ['loops'] },
  { id: 'recursion', subject: 'python', name: 'Recursion', match: /recurs/i, topic: 'py_recursion', after: ['functions'] },
  { id: 'structures', subject: 'python', name: 'Data structures', match: /grid|matrix|boundary|list|array|dict|tuple/i, topic: 'py_indexing', after: ['loops'] },
];
const SUBJECT = { mathematics: { label: 'Mathematics', hub: [-3.1, 0, 0], color: '#ff9a5c' }, python: { label: 'Python', hub: [3.1, 0, 0], color: '#8fe0b0' } };

let build = null, started = false, mode = 'universe', filter = 'all', query = '';
const ctl = {};

function makeNodes(list) {
  const nodes = OUTLINE.map(o => ({ ...o, concepts: [] }));
  const extra = {};
  for (const c of list) {
    const home = nodes.find(n => n.subject === c.subject && n.match.test(c.concept));
    if (home) home.concepts.push(c); else (extra[c.subject] ||= []).push(c);
  }
  for (const [subject, concepts] of Object.entries(extra)) nodes.push({ id: 'other-' + subject, subject: SUBJECT[subject] ? subject : 'python', name: 'Other concepts', topic: null, after: [], concepts, other: true });
  for (const n of nodes) n.percent = n.concepts.length ? Math.round(n.concepts.reduce((s, c) => s + c.percent, 0) / n.concepts.length) : null;
  return nodes;
}

async function refresh() {
  let data;
  try {
    const id = window.tutorAuth?.userId || localStorage.getItem('learner_id') || 'student_demo';
    const res = await apiFetch('/api/learner/dashboard?learner_id=' + encodeURIComponent(id));
    if (!res.ok) throw new Error(res.status);
    data = await res.json();
  } catch (e) { empty.textContent = 'Your concepts could not be loaded. Open Progress again to retry.'; empty.hidden = false; return; }
  window.sikoraDashboard = data; dispatchEvent(new CustomEvent('sikora:dashboard', { detail: data }));
  const list = Object.entries(data.bkt_concept_mastery || {}).flatMap(([subject, items]) => (items || []).map(c => ({ ...c, subject })));
  empty.hidden = list.length > 0; empty.textContent = 'No concepts tracked yet. Finish a practice problem to light one up.';
  if (!started) { started = true; chrome(); await start(); }
  build?.(makeNodes(list), list.length);
}

// ---------- the controls and the detail card (plain DOM: keyboard and screen-reader friendly) ----------
function chrome() {
  section.classList.add('uni');
  section.querySelector('#sky-title').textContent = 'Your learning universe';
  section.querySelector('.sky-head p').textContent = 'Planets are topics. A lit planet is a topic you have practised; its glow is your mastery. Lines show a suggested order to learn them in.';
  const bar = document.createElement('div'); bar.className = 'uni-bar';
  bar.innerHTML = '<div class="uni-seg" role="group" aria-label="View"><button type="button" aria-pressed="true" data-mode="universe">Universe</button><button type="button" aria-pressed="false" data-mode="constellation">Constellation</button></div>' +
    '<div class="uni-seg" role="group" aria-label="Subject"><button type="button" aria-pressed="true" data-filter="all">All</button><button type="button" aria-pressed="false" data-filter="mathematics">Mathematics</button><button type="button" aria-pressed="false" data-filter="python">Python</button></div>' +
    '<label class="uni-search"><span class="sr-only">Search topics and concepts</span><input type="search" placeholder="Search topics" autocomplete="off"></label>';
  section.querySelector('.sky-head').append(bar);
  bar.addEventListener('click', e => {
    const b = e.target.closest('button'); if (!b) return;
    const key = b.dataset.mode ? 'mode' : 'filter', val = b.dataset.mode || b.dataset.filter;
    if (key === 'mode') mode = val; else filter = val;
    bar.querySelectorAll(`[data-${key}]`).forEach(x => x.setAttribute('aria-pressed', String(x === b)));
    ctl.apply?.();
  });
  bar.querySelector('input').addEventListener('input', e => { query = e.target.value.trim().toLowerCase(); ctl.apply?.(); });
  const card = document.createElement('aside'); card.className = 'uni-card'; card.hidden = true; card.setAttribute('aria-live', 'polite'); box.append(card); ctl.card = card;
  section.querySelector('.sky-key').innerHTML = '<span class="k-low">Needs review</span><span class="k-mid">Practising</span><span class="k-high">Strong</span><span class="k-none">Not started</span><span class="uni-note">The order of topics is a suggested path. Progress comes only from your tracked concepts.</span>';
}
function showCard(n) {
  const card = ctl.card; if (!n) { card.hidden = true; return; }
  card.replaceChildren();
  const h = document.createElement('h4'); h.textContent = n.name; card.append(h);
  const st = document.createElement('p'); st.className = 'uni-status'; st.style.setProperty('--c', tone(n.percent));
  st.textContent = n.percent == null ? statusOf(null) : `${statusOf(n.percent)} · ${n.percent}% average mastery`; card.append(st);
  if (n.concepts.length) { const ul = document.createElement('ul'); for (const c of n.concepts) { const li = document.createElement('li'); li.textContent = c.concept; const b = document.createElement('b'); b.textContent = c.percent + '%'; b.style.color = tone(c.percent); li.append(b); ul.append(li); } card.append(ul); }
  const pre = n.after.map(id => OUTLINE.find(o => o.id === id)?.name).filter(Boolean);
  if (pre.length) { const p = document.createElement('p'); p.className = 'uni-pre'; p.textContent = 'Builds on ' + pre.join(' and '); card.append(p); }
  const target = n.concepts.length ? topicFor(n.subject, [...n.concepts].sort((a, b) => a.percent - b.percent)[0].concept) : n.topic;
  const go = document.createElement('button'); go.type = 'button'; go.className = 'uni-go';
  if (target) { go.textContent = 'Practise ' + n.name; go.addEventListener('click', () => practise(target)); }
  else { go.textContent = 'No practice set for this topic yet'; go.disabled = true; }
  card.append(go); card.hidden = false;
}

async function start() {
  try {
    const THREE = await loadThree();
    const scene = new THREE.Scene(), group = new THREE.Group(); scene.add(group);
    scene.add(new THREE.AmbientLight(0xbfe0cf, .55));
    const dustGeo = new THREE.BufferGeometry(), pts = new Float32Array(1100 * 3);
    for (let i = 0; i < 1100; i++) { const a = i * 2.39996, y = 1 - (i / 1099) * 2, r = Math.sqrt(1 - y * y), s = 5 + (i % 9) * .34; pts.set([Math.cos(a) * r * s, y * s * .55, Math.sin(a) * r * s], i * 3); }
    dustGeo.setAttribute('position', new THREE.BufferAttribute(pts, 3));
    group.add(new THREE.Points(dustGeo, new THREE.PointsMaterial({ color: 0x9fc9b5, size: .026, transparent: true, opacity: .5 })));
    const glowCv = document.createElement('canvas'); glowCv.width = glowCv.height = 128; const g = glowCv.getContext('2d'), grad = g.createRadialGradient(64, 64, 0, 64, 64, 64);
    grad.addColorStop(0, '#fff'); grad.addColorStop(.25, 'rgba(255,255,255,.5)'); grad.addColorStop(1, 'rgba(255,255,255,0)'); g.fillStyle = grad; g.fillRect(0, 0, 128, 128);
    const glowTex = new THREE.CanvasTexture(glowCv);
    const world = new THREE.Group(); group.add(world);
    let items = [], edges = [], hubs = [], hover = null, selected = null, morph = 0;

    build = (nodes) => {
      world.clear(); layer.replaceChildren(); items = []; edges = []; hubs = [];
      for (const [key, s] of Object.entries(SUBJECT)) {
        const hub = new THREE.Vector3(...s.hub);
        const sun = new THREE.Sprite(new THREE.SpriteMaterial({ map: glowTex, color: s.color, blending: THREE.AdditiveBlending, depthWrite: false, transparent: true, opacity: .8 })); sun.scale.setScalar(1.3); sun.position.copy(hub); world.add(sun);
        const light = new THREE.PointLight(new THREE.Color(s.color), 14, 9, 1.6); light.position.copy(hub); world.add(light);
        const ring = new THREE.LineLoop(new THREE.BufferGeometry().setFromPoints(Array.from({ length: 96 }, (_, i) => { const a = i / 96 * 6.2832; return new THREE.Vector3(Math.cos(a) * 2.2, 0, Math.sin(a) * 2); })), new THREE.LineBasicMaterial({ color: 0xbfe0cf, transparent: true, opacity: .16 }));
        ring.position.copy(hub); world.add(ring); hubs.push({ key, hub, sun, ring });
      }
      const bySubject = {};
      nodes.forEach(n => {
        const i = bySubject[n.subject] = (bySubject[n.subject] ?? -1) + 1, total = nodes.filter(x => x.subject === n.subject).length;
        const lit = n.percent != null, r = .22 + (lit ? n.percent / 100 * .3 : 0);
        const mat = lit ? new THREE.MeshStandardMaterial({ color: tone(n.percent), emissive: tone(n.percent), emissiveIntensity: .12 + n.percent / 100 * .55, roughness: .6, metalness: .05 })
          : new THREE.MeshBasicMaterial({ color: 0x8fa79b, wireframe: true, transparent: true, opacity: .32 });
        const mesh = new THREE.Mesh(new THREE.SphereGeometry(r, 28, 18), mat);
        const halo = new THREE.Sprite(new THREE.SpriteMaterial({ map: glowTex, color: tone(n.percent), blending: THREE.AdditiveBlending, depthWrite: false, transparent: true, opacity: lit ? .35 + n.percent / 250 : 0 }));
        halo.scale.setScalar(r * (lit ? 4 + n.percent / 40 : 1)); mesh.add(halo);
        world.add(mesh);
        const label = document.createElement('button'); label.type = 'button'; label.append(n.name);
        const b = document.createElement('b'); b.textContent = lit ? n.percent + '%' : 'not started'; b.style.color = tone(n.percent); label.append(b);
        label.setAttribute('aria-label', lit ? `${n.name}: ${n.percent}% average mastery across ${n.concepts.length} tracked concept${n.concepts.length > 1 ? 's' : ''}. Show details.` : `${n.name}: not started, no tracked concept yet. Show details.`);
        layer.append(label);
        const it = { n, mesh, halo, label, i, total, speed: .035 + (i % 3) * .008, phase: i / total * 6.2832, dim: 1, pos: new THREE.Vector3(), cons: new THREE.Vector3() };
        const hub = new THREE.Vector3(...SUBJECT[n.subject].hub);
        it.cons.set(hub.x + (n.subject === 'python' ? 1 : -1) * Math.sin(i * 1.9) * 1.3, 1.9 - i * (3.8 / Math.max(1, total - 1)), (i % 2 ? .35 : -.35));
        label.addEventListener('focus', () => { selected = it; showCard(n); stage.kick(); });
        label.addEventListener('click', () => { selected = it; showCard(n); });
        items.push(it);
      });
      for (const it of items) for (const id of it.n.after) { const from = items.find(x => x.n.id === id); if (!from) continue;
        const line = new THREE.Line(new THREE.BufferGeometry().setFromPoints([new THREE.Vector3(), new THREE.Vector3()]), new THREE.LineBasicMaterial({ color: 0xbfe0cf, transparent: true, opacity: .2 }));
        const pulse = new THREE.Sprite(new THREE.SpriteMaterial({ map: glowTex, color: 0xffd9bd, blending: THREE.AdditiveBlending, depthWrite: false, transparent: true, opacity: 0 })); pulse.scale.setScalar(.34);
        world.add(line, pulse); edges.push({ from, to: it, line, pulse, lit: from.n.percent != null && it.n.percent != null, open: from.n.percent != null && from.n.percent >= 60 }); }
      ctl.apply(); stage.kick();
    };
    ctl.apply = () => {
      for (const it of items) { const sub = filter === 'all' || it.n.subject === filter;
        const q = !query || (it.n.name + ' ' + it.n.concepts.map(c => c.concept).join(' ')).toLowerCase().includes(query);
        it.goal = sub && q ? 1 : .12; it.label.hidden = !(sub && q); }
      stage.kick();
    };

    // hover and click on a planet itself (labels cover keyboard and screen readers)
    const pick = (x, y) => { let best = null, bd = 1e9; for (const it of items) { if (it.dim < .5) continue; const p = stage.project(it.pos, group); const d = Math.hypot(p.x - x, p.y - y), r = Math.max(22, it.mesh.geometry.parameters.radius * 105); if (d < r && d < bd) { best = it; bd = d; } } return best; };
    box.addEventListener('pointermove', e => { if (e.pointerType === 'touch') return; const r = box.getBoundingClientRect(); const h = pick(e.clientX - r.left, e.clientY - r.top); if (h !== hover) { hover = h; box.style.cursor = h ? 'pointer' : ''; if (h) showCard(h.n); else if (selected) showCard(selected.n); else showCard(null); stage.kick(); } });
    let down = null; box.addEventListener('pointerdown', e => { down = [e.clientX, e.clientY]; });
    box.addEventListener('pointerup', e => { if (!down || e.target.closest('button,.uni-card')) return; const moved = Math.hypot(e.clientX - down[0], e.clientY - down[1]) > 6; down = null; if (moved) return; const r = box.getBoundingClientRect(); const h = pick(e.clientX - r.left, e.clientY - r.top); selected = h; showCard(h ? h.n : null); stage.kick(); });

    const v = new THREE.Vector3(), tmp = new THREE.Vector3();
    const stage = makeStage(THREE, document.getElementById('sky-canvas'), box, (t, dt, { renderer, camera, pointer, width, height }) => {
      const narrow = width < 620;
      camera.position.set(0, 1.4 - pointer.y * 1.6, narrow ? 15.5 : 9.2); camera.lookAt(0, 0, 0);
      morph += ((mode === 'constellation' ? 1 : 0) - morph) * Math.min(1, dt * 4); const m = morph * morph * (3 - 2 * morph);
      group.rotation.y = (Math.sin(t * .16) * .5 + pointer.spin) * (1 - m * .9);
      for (const h of hubs) { h.sun.scale.setScalar(1.3 + Math.sin(t * 1.3) * .08); h.sun.material.opacity = .8 * (1 - m * .5); h.ring.material.opacity = .16 * (1 - m); h.ring.rotation.y = t * .05; }
      let moving = Math.abs(morph - (mode === 'constellation' ? 1 : 0)) > .002;
      for (const it of items) {
        const hub = new THREE.Vector3(...SUBJECT[it.n.subject].hub), a = it.phase + t * it.speed;
        it.pos.set(hub.x + Math.cos(a) * 2.2, Math.sin(a * 1.3 + it.i) * .5, hub.z + Math.sin(a) * 2).lerp(it.cons, m);
        it.mesh.position.copy(it.pos);
        const goal = it.goal ?? 1; it.dim += (goal - it.dim) * Math.min(1, dt * 6); if (Math.abs(goal - it.dim) > .01) moving = true;
        const hot = it === hover || it === selected, s = (1 + (hot ? .22 : 0) + (it.n.percent != null ? Math.sin(t * 1.4 + it.i) * .04 : 0));
        it.mesh.scale.setScalar(s); it.mesh.material.opacity = it.n.percent == null ? .32 * it.dim + (hot ? .3 : 0) : 1; it.mesh.material.transparent = true;
        it.mesh.visible = it.dim > .04; it.halo.material.opacity = (it.n.percent != null ? .35 + it.n.percent / 250 : 0) * it.dim * (hot ? 1.4 : 1);
        if (it.n.percent != null) it.mesh.material.emissiveIntensity = (.12 + it.n.percent / 100 * .55) * (hot ? 1.5 : 1);
        it.mesh.material.opacity = it.n.percent == null ? it.mesh.material.opacity : it.dim;
      }
      edges.forEach((e, k) => {
        const a = e.from.pos, b = e.to.pos, pos = e.line.geometry.attributes.position; pos.setXYZ(0, a.x, a.y, a.z); pos.setXYZ(1, b.x, b.y, b.z); pos.needsUpdate = true;
        const dm = Math.min(e.from.dim, e.to.dim); e.line.material.opacity = (e.lit ? .5 : .17) * dm;
        const on = e.open && !calm && dm > .5; e.pulse.material.opacity = on ? .85 * dm : 0;
        if (on) { const u = (t * .22 + k * .27) % 1; tmp.copy(a).lerp(b, u); e.pulse.position.copy(tmp); }
      });
      group.updateMatrixWorld(); camera.updateMatrixWorld(); renderer.render(scene, camera);
      for (const it of items) { if (it.label.hidden) continue; it.mesh.getWorldPosition(v); v.project(camera);
        const lw = it.label.offsetWidth, x = Math.min(width - lw - 2, Math.max(2, (v.x * .5 + .5) * width - lw / 2));
        it.label.style.transform = `translate(${x}px, ${(-v.y * .5 + .5) * height + 12 + it.mesh.geometry.parameters.radius * 90}px)`; it.label.style.zIndex = Math.round((1 - v.z) * 1000); it.label.style.opacity = it.dim; }
      if (moving || !calm) { /* the stage keeps drawing while visible */ }
    });
    section.classList.add('live');
  } catch (error) {
    console.warn('Learning universe: 3D unavailable.', error);
    section.hidden = true; // no 3D here: the rest of Progress still shows your mastery
    build = null;
    ctl.apply = () => {};
  }
}
new MutationObserver(() => { if (!view.hidden) refresh(); }).observe(view, { attributes: true, attributeFilter: ['hidden'] });
if (!view.hidden) refresh();
