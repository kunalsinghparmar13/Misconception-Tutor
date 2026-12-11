/* Decoration only. Sign-in itself lives in the page's own script and is untouched.
   Sikora is a small neural network with signals running through it; Humex is a voice, in rings. */
import { calm, loadThree, makeStage } from './three-kit.js';
import { floaters, lights, PINE, ORANGE, SAGE, BUTTER } from './scenes.js';

const intro = document.querySelector('.intro');
const box = document.createElement('div'); box.className = 'scene'; box.setAttribute('aria-hidden', 'true');
const canvas = document.createElement('canvas'); box.append(canvas); intro.prepend(box);

const brands = document.createElement('div'); brands.className = 'brands'; brands.setAttribute('role', 'group'); brands.setAttribute('aria-label', 'Show Sikora or Humex');
const copy = intro.querySelector('p'), sikoraText = copy.textContent;
let night = false, kick = () => {};
for (const [name, isNight] of [['Sikora', false], ['Humex', true]]) {
  const b = document.createElement('button'); b.type = 'button'; b.textContent = name; b.setAttribute('aria-pressed', String(!isNight));
  b.addEventListener('click', () => {
    night = isNight; document.body.classList.toggle('night', night);
    brands.querySelectorAll('button').forEach(x => x.setAttribute('aria-pressed', String(x === b)));
    copy.textContent = night ? 'Talk it through with Humo, a 3D study companion who gives hints and questions, not answers.' : sikoraText;
    kick();
  });
  brands.append(b);
}
intro.querySelector('img').after(brands);

try {
  const [THREE] = await Promise.all([loadThree(), document.fonts?.ready]);
  const scene = new THREE.Scene(); lights(THREE, scene);
  const world = new THREE.Group(), net = new THREE.Group(), voice = new THREE.Group(); scene.add(world); world.add(net, voice);

  const layers = [3, 5, 5, 2], ball = new THREE.SphereGeometry(.2, 24, 18), nodes = [];
  layers.forEach((n, l) => {
    const column = [];
    for (let i = 0; i < n; i++) {
      const m = new THREE.Mesh(ball, new THREE.MeshStandardMaterial({ color: l === 0 ? ORANGE : l === 3 ? PINE : SAGE, roughness: .3, metalness: .1 }));
      m.position.set((l - 1.5) * 1.9, (i - (n - 1) / 2) * 1.02, Math.sin(i * 2.1 + l) * .7); net.add(m); column.push(m);
    }
    nodes.push(column);
  });
  const edges = [];
  for (let l = 0; l < layers.length - 1; l++) for (const a of nodes[l]) for (const b of nodes[l + 1]) edges.push([a.position, b.position]);
  net.add(new THREE.LineSegments(new THREE.BufferGeometry().setFromPoints(edges.flat()), new THREE.LineBasicMaterial({ color: '#5f8a76', transparent: true, opacity: .35 })));
  const spark = new THREE.SphereGeometry(.065, 10, 8), hot = new THREE.MeshBasicMaterial({ color: ORANGE });
  const sparks = Array.from({ length: 22 }, (_, i) => { const m = new THREE.Mesh(spark, hot); net.add(m); return { m, e: (i * 17) % edges.length, p: (i * .37) % 1, v: .35 + (i % 5) * .08 }; });

  const rings = Array.from({ length: 6 }, (_, i) => {
    const m = new THREE.Mesh(new THREE.TorusGeometry(.55 + i * .46, .035 + (i % 2) * .025, 12, 100), new THREE.MeshStandardMaterial({ color: i % 2 ? SAGE : BUTTER, roughness: .35 }));
    voice.add(m); return m;
  });
  const core = new THREE.Mesh(new THREE.SphereGeometry(.36, 32, 24), new THREE.MeshStandardMaterial({ color: BUTTER, emissive: '#6b5514', roughness: .3 })); voice.add(core);
  const float = floaters(THREE, scene, ['∫', 'π', 'x²', '{}', 'Σ', 'def', '√', 'θ', '∂', '[ ]', '≠', 'λ'], { spread: 13, depth: 6 });

  let mix = night ? 1 : 0;
  const stage = makeStage(THREE, canvas, box, (t, dt, { renderer, camera, pointer, width, height }) => {
    mix = calm ? +night : mix + (+night - mix) * Math.min(1, dt * 4);
    const wide = width / height;
    camera.position.set(pointer.x * 2, -pointer.y * 1.6, wide < 1.3 ? 15 : 11.5); camera.lookAt(0, 0, 0);
    world.position.set(wide > 1.3 ? 1.6 : 2.4, wide > 1.3 ? .9 : 2.2, 0); world.scale.setScalar(wide > 1.3 ? .9 : .66);
    net.visible = mix < .99; voice.visible = mix > .01;
    net.scale.setScalar(Math.max(.001, 1 - mix)); voice.scale.setScalar(Math.max(.001, mix));
    net.rotation.set(pointer.y * .5, Math.sin(t * .22) * .45 + pointer.x * .8 + pointer.spin + mix * 2, 0);
    sparks.forEach(s => { const p = (s.p + t * s.v) % 1, [a, b] = edges[s.e]; s.m.position.lerpVectors(a, b, p); s.m.scale.setScalar(.4 + Math.sin(p * Math.PI)); });
    rings.forEach((r, i) => { r.rotation.set(Math.sin(t * .8 - i * .55) * .38 + pointer.y, Math.cos(t * .6 - i * .5) * .3 + pointer.x + pointer.spin, 0); r.scale.setScalar(1 + Math.sin(t * 2.2 - i * .8) * .04); });
    core.scale.setScalar(1 + Math.sin(t * 2.2) * .12);
    float(t); renderer.render(scene, camera);
  });
  // the form sits over nothing of ours, but the headline does: let the pointer move the scene from anywhere on this half
  intro.addEventListener('pointermove', e => { const r = box.getBoundingClientRect(); stage.pointer.x = (e.clientX - r.left) / r.width - .5; stage.pointer.y = (e.clientY - r.top) / r.height - .5; });
  kick = stage.kick; box.classList.add('ready');
} catch { box.remove(); }
