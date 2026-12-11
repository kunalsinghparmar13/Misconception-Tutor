/* One signature 3D object per page. Each is built the first time its page is seen,
   draws only while on screen, and holds still when motion is reduced. */
import { calm, loadThree, makeStage } from './three-kit.js';

export const INK = '#13231e', PINE = '#173b33', ORANGE = '#ff7424', SAGE = '#8cc7a1', APRICOT = '#ffd9bd', BUTTER = '#ffe9a8', WHITE = '#fdfdfb';
const ease = (a, b, dt, k = 5) => a + (b - a) * Math.min(1, dt * k);

function card(THREE, w, h, paint) {                       // a texture drawn once on a 2D canvas
  const c = document.createElement('canvas'); c.width = w; c.height = h; paint(c.getContext('2d'), w, h);
  const t = new THREE.CanvasTexture(c); t.colorSpace = THREE.SRGBColorSpace; t.anisotropy = 4; return t;
}
const glyph = (THREE, text, color) => card(THREE, 128, 128, g => {
  g.fillStyle = color; g.font = '700 76px "Bricolage Grotesque", system-ui'; g.textAlign = 'center'; g.textBaseline = 'middle'; g.fillText(text, 64, 68);
});

// maths and code symbols hanging at different depths
export function floaters(THREE, scene, symbols, { spread = 7, depth = 4, size = .62, color = '#5f7d70' } = {}) {
  const group = new THREE.Group(); scene.add(group);
  symbols.forEach((s, i) => {
    const m = new THREE.Sprite(new THREE.SpriteMaterial({ map: glyph(THREE, s, i % 4 === 0 ? ORANGE : color), transparent: true, depthWrite: false }));
    const a = i * 2.39996, r = .45 + .55 * ((i * .618) % 1);
    m.position.set(Math.cos(a) * r * spread / 2, Math.sin(a) * r * spread / 3.4, ((i * .37) % 1 - .5) * depth);
    m.scale.setScalar(size * (.7 + ((i * .73) % 1) * .7)); m.userData = { y: m.position.y, p: i * 1.7 };
    group.add(m);
  });
  return t => group.children.forEach(m => { m.position.y = m.userData.y + Math.sin(t * .7 + m.userData.p) * .16; });
}

export function lights(THREE, scene) {
  scene.add(new THREE.HemisphereLight(0xffffff, 0x5f7a6e, 2.1));
  const key = new THREE.DirectionalLight(0xfff1e2, 2.2); key.position.set(3, 5, 6); scene.add(key);
  const rim = new THREE.DirectionalLight(0xff8a45, 1.8); rim.position.set(-6, 1, -3); scene.add(rim);
}

const builders = {
  // library: your saved questions as pages circling in a loose stack; the newest is orange
  library(THREE, scene) {
    const stack = new THREE.Group(); scene.add(stack);
    const page = hot => card(THREE, 256, 340, (g, w, h) => {
      g.fillStyle = hot ? ORANGE : WHITE; g.fillRect(0, 0, w, h);
      g.fillStyle = hot ? '#2a1204' : PINE; g.fillRect(26, 30, 120, 18);
      g.globalAlpha = .38; for (let y = 82; y < 300; y += 26) g.fillRect(26, y, 90 + ((y * 37) % 115), 8);
      g.globalAlpha = 1; g.fillStyle = hot ? WHITE : ORANGE; g.fillRect(26, 186, 150, 10);
    });
    const plain = page(false), hot = page(true), edge = new THREE.MeshStandardMaterial({ color: '#d9ddd4', roughness: .9 });
    const pages = Array.from({ length: 11 }, (_, i) => {
      const face = new THREE.MeshStandardMaterial({ map: i === 5 ? hot : plain, roughness: .75 });
      const m = new THREE.Mesh(new THREE.BoxGeometry(1.5, 2, .045), [edge, edge, edge, edge, face, face]);
      stack.add(m); return m;
    });
    return (t, dt, { camera, pointer }) => {
      camera.position.set(pointer.x * 1.6, 1 - pointer.y * 1.4, 7.7); camera.lookAt(0, 0, 0);
      const turn = t * .16 + pointer.spin + scrollY * .004;
      pages.forEach((m, i) => {
        const a = turn + i / pages.length * Math.PI * 2, front = Math.max(0, Math.cos(a));
        m.position.set(Math.sin(a) * 3.1, Math.sin(a * 2 + t * .5) * .22 + front * .15, Math.cos(a) * 1.7);
        m.rotation.set(0, Math.sin(a) * .55, Math.sin(i * 3.7) * .07); m.scale.setScalar(.82 + front * .3);
      });
    };
  },

  // practice, maths: a twisting surface of lines around a solid you can spin
  maths(THREE, scene) {
    const g = new THREE.Group(); scene.add(g);
    const core = new THREE.Mesh(new THREE.IcosahedronGeometry(1.05, 0), new THREE.MeshStandardMaterial({ color: ORANGE, roughness: .34, metalness: .15, flatShading: true }));
    const shell = new THREE.LineSegments(new THREE.EdgesGeometry(new THREE.IcosahedronGeometry(1.5, 0)), new THREE.LineBasicMaterial({ color: PINE, transparent: true, opacity: .55 }));
    const knot = new THREE.Points(new THREE.TorusKnotGeometry(2.05, .3, 220, 14, 2, 3), new THREE.PointsMaterial({ color: PINE, size: .036, transparent: true, opacity: .75 }));
    g.add(core, shell, knot);
    const float = floaters(THREE, scene, ['∫', 'Σ', 'π', 'x²', '√', 'Δ', 'θ', '∞'], { spread: 9 });
    return (t, dt, { camera, pointer }) => {
      camera.position.set(pointer.x * 1.2, -pointer.y * 1.2, 9); camera.lookAt(0, 0, 0);
      core.rotation.set(t * .4 + pointer.y, t * .55 + pointer.spin, 0); shell.rotation.set(-t * .22, t * .3 + pointer.spin, t * .1);
      knot.rotation.set(.5 + pointer.y * .6, t * .12 + pointer.x * .8, t * .08); float(t);
    };
  },

  // practice, Python: a grid being searched breadth first, which is what two of the topics are about
  python(THREE, scene) {
    const g = new THREE.Group(); scene.add(g);
    const box = new THREE.BoxGeometry(.62, .62, .62), off = new THREE.Color(PINE), on = new THREE.Color(ORANGE), seen = new THREE.Color(SAGE);
    const cells = [];
    for (let x = 0; x < 4; x++) for (let y = 0; y < 3; y++) for (let z = 0; z < 3; z++) {
      const m = new THREE.Mesh(box, new THREE.MeshStandardMaterial({ color: PINE, roughness: .45 }));
      m.position.set((x - 1.5) * .98, (y - 1) * .98, (z - 1) * .98); m.userData = { d: x + y + z, home: m.position.clone() }; g.add(m); cells.push(m);
    }
    const float = floaters(THREE, scene, ['{}', '[ ]', 'def', '()', '==', 'n−1', 'for', ':'], { spread: 9.4, size: .7 });
    return (t, dt, { camera, pointer }) => {
      camera.position.set(0, 0, 10); camera.lookAt(0, 0, 0);
      g.rotation.set(.42 + pointer.y * .8, -.6 + t * .14 + pointer.spin + pointer.x, 0);
      const wave = calm ? 3 : (t * 2.4) % 11;
      cells.forEach(m => {
        const k = wave - m.userData.d, hit = Math.max(0, 1 - Math.abs(k) * 1.4);
        m.material.color.copy(k > .7 ? seen : off).lerp(on, hit);
        m.position.copy(m.userData.home).multiplyScalar(1 + hit * .14); m.scale.setScalar(1 + hit * .12);
      });
      float(t);
    };
  },

  // progress: your real mastery figures as a ring of columns; nothing is drawn until they arrive
  progress(THREE, scene) {
    const g = new THREE.Group(); scene.add(g);
    const plate = new THREE.Mesh(new THREE.CylinderGeometry(3.1, 3.1, .12, 64), new THREE.MeshStandardMaterial({ color: '#dfe8e1', roughness: .9 }));
    plate.position.y = -1.46; g.add(plate);
    const bar = new THREE.CylinderGeometry(.34, .34, 1, 28); bar.translate(0, .5, 0);
    let bars = [];
    const build = data => {
      const list = Object.values(data?.bkt_concept_mastery || {}).flat().filter(c => Number.isFinite(c.percent));
      bars.forEach(b => g.remove(b));
      bars = list.map((c, i) => {
        const a = i / list.length * Math.PI * 2;
        const m = new THREE.Mesh(bar, new THREE.MeshStandardMaterial({ color: c.percent < 60 ? ORANGE : c.percent < 80 ? '#e7b85a' : c.percent < 87 ? SAGE : PINE, roughness: .35 }));
        m.position.set(Math.cos(a) * 2.15, -1.4, Math.sin(a) * 2.15); m.scale.y = calm ? c.percent / 30 : .02; m.userData.h = c.percent / 30; g.add(m); return m;
      });
    };
    build(window.sikoraDashboard); addEventListener('sikora:dashboard', e => build(e.detail));
    return (t, dt, { camera, pointer }) => {
      camera.position.set(pointer.x * 1.5, 3.8 - pointer.y * 2, 8.2); camera.lookAt(0, -.1, 0);
      g.rotation.y = t * .18 + pointer.spin;
      bars.forEach((b, i) => { b.scale.y = calm ? b.userData.h : ease(b.scale.y, b.userData.h, dt, 2.4 + i * .35); });
    };
  },
};

function mount(view, name, label) {
  const header = view?.querySelector('.view-header'); if (!header) return null;
  const box = document.createElement('div'); box.className = 'page-scene'; box.dataset.scene = name;
  const canvas = document.createElement('canvas'); canvas.setAttribute('role', 'img'); canvas.setAttribute('aria-label', label);
  box.append(canvas); header.append(box);
  new IntersectionObserver(async ([e], io) => {
    if (!e.isIntersecting) return; io.disconnect();
    try {
      const [THREE] = await Promise.all([loadThree(), document.fonts?.ready]);
      const scene = new THREE.Scene(); lights(THREE, scene);
      const draw = builders[name](THREE, scene);
      makeStage(THREE, canvas, box, (t, dt, ctx) => { draw(t, dt, ctx); ctx.renderer.render(scene, ctx.camera); });
      box.classList.add('ready');
    } catch { box.remove(); }                              // no WebGL: the page simply has no ornament
  }).observe(box);
  return box;
}

const $ = id => document.getElementById(id);   // on pages without these views, mount() does nothing
mount($('view-library'), 'library', 'Pages of saved work circling slowly');
mount($('view-practice'), 'maths', 'A spinning solid surrounded by maths symbols');
mount($('view-practice'), 'python', 'A grid of cubes being searched step by step');
mount($('view-progress'), 'progress', 'Your concept mastery as a ring of columns');
