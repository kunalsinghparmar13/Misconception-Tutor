/* Signature: the knowledge map. Concepts from /api/learner/dashboard as a slowly turning constellation. */
import { calm, loadThree, makeStage } from './three-kit.js';
const view = document.getElementById('view-progress'), box = document.getElementById('sky-stage');
const layer = document.getElementById('sky-labels'), empty = document.getElementById('sky-empty');
const apiFetch = window.tutorAuth?.apiFetch || fetch.bind(window);
const topicFor = (subject, name) => subject === 'mathematics'
  ? (/fraction/i.test(name) ? 'math_fractions' : /integration/i.test(name) ? 'math_calculus' : 'math_quadratic')
  : (/recurs/i.test(name) ? 'py_recursion' : /grid|boundary|matrix/i.test(name) ? 'py_indexing' : 'py_mutable');
const tone = p => p < 60 ? '#ff7424' : p < 80 ? '#ffd166' : '#8fe0b0';
function practise(id) {
  document.querySelector('.nav [data-view=practice]').click();
  let tries = 0; const wait = setInterval(() => { const pill = document.querySelector(`.practice-pill[data-topic="${id}"]`);
    if (pill || ++tries > 30) { clearInterval(wait); pill?.click(); } }, 100);
}
let stars = [], build = null, started = false;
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
  if (!started) { started = true; await start(); }
  stars = list; build?.(list);
}
async function start() {
  try {
    const THREE = await loadThree();
    const scene = new THREE.Scene(), group = new THREE.Group(); scene.add(group);
    const dustGeo = new THREE.BufferGeometry(), pts = new Float32Array(900 * 3);
    for (let i = 0; i < 900; i++) { const a = i * 2.39996, y = 1 - (i / 899) * 2, r = Math.sqrt(1 - y * y), s = 4.2 + (i % 7) * .32; pts.set([Math.cos(a) * r * s, y * s * .6, Math.sin(a) * r * s], i * 3); }
    dustGeo.setAttribute('position', new THREE.BufferAttribute(pts, 3));
    group.add(new THREE.Points(dustGeo, new THREE.PointsMaterial({ color: 0x9fc9b5, size: .028, transparent: true, opacity: .55 })));
    const glow = document.createElement('canvas'); glow.width = glow.height = 128; const g = glow.getContext('2d'), grad = g.createRadialGradient(64, 64, 0, 64, 64, 64);
    grad.addColorStop(0, '#fff'); grad.addColorStop(.25, 'rgba(255,255,255,.55)'); grad.addColorStop(1, 'rgba(255,255,255,0)'); g.fillStyle = grad; g.fillRect(0, 0, 128, 128);
    const map = new THREE.CanvasTexture(glow);
    const nodes = new THREE.Group(); group.add(nodes); let items = [];
    build = list => {
      nodes.clear(); layer.replaceChildren(); items = [];
      const hubs = { mathematics: new THREE.Vector3(-1.9, 0, 0), python: new THREE.Vector3(1.9, 0, 0) };
      const seen = {};
      const line = (a, b, o) => nodes.add(new THREE.Line(new THREE.BufferGeometry().setFromPoints([a, b]), new THREE.LineBasicMaterial({ color: 0xbfe0cf, transparent: true, opacity: o })));
      line(hubs.mathematics, hubs.python, .22);
      list.forEach(c => {
        const i = seen[c.subject] = (seen[c.subject] ?? -1) + 1, hub = hubs[c.subject] || hubs.python;
        const a = i * 2.1 + (c.subject === 'python' ? 1 : 0), pos = new THREE.Vector3(hub.x + Math.cos(a) * 1.45, (i % 3 - 1) * 1.15 + Math.sin(a) * .25, Math.sin(a) * 1.4);
        const s = new THREE.Sprite(new THREE.SpriteMaterial({ map, color: tone(c.percent), blending: THREE.AdditiveBlending, depthWrite: false, transparent: true }));
        s.position.copy(pos); s.userData.size = .45 + c.percent / 130; nodes.add(s); line(hub, pos, .35);
        const label = document.createElement('button'); label.type = 'button'; label.append(c.concept);
        const b = document.createElement('b'); b.textContent = c.percent + '%'; b.style.color = tone(c.percent); label.append(b);
        label.setAttribute('aria-label', `${c.concept}: ${c.percent}% mastery. Practise this.`);
        label.addEventListener('click', () => practise(topicFor(c.subject, c.concept)));
        layer.append(label); items.push({ s, label });
      });
      stage.kick();
    };
    let angle = 0;
    const stage = makeStage(THREE, document.getElementById('sky-canvas'), box, (t, dt, { renderer, camera, pointer, width, height }) => {
      camera.position.set(0, 1.1 - pointer.y * 1.5, width < 620 ? 15 : 10); camera.lookAt(0, 0, 0);
      angle = Math.sin(t * .16) * .55; group.rotation.y = angle + pointer.spin;
      items.forEach(({ s }, i) => s.scale.setScalar(s.userData.size * (1 + Math.sin(t * 1.4 + i) * .08)));
      group.updateMatrixWorld(); camera.updateMatrixWorld(); renderer.render(scene, camera);
      const v = new THREE.Vector3();
      items.forEach(({ s, label }) => { s.getWorldPosition(v); v.project(camera);
        const x = Math.min(width - label.offsetWidth - 2, Math.max(2, (v.x * .5 + .5) * width - label.offsetWidth / 2));
        label.style.transform = `translate(${x}px, ${(-v.y * .5 + .5) * height + 12}px)`; label.style.zIndex = Math.round((1 - v.z) * 1000); });
    });
  } catch (error) {
    console.warn('Knowledge map: 3D unavailable.', error);
    document.querySelector('.sky').hidden = true;
  }
}
new MutationObserver(() => { if (!view.hidden) refresh(); }).observe(view, { attributes: true, attributeFilter: ['hidden'] });
if (!view.hidden) refresh();
