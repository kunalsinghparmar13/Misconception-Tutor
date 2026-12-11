/* Signature: "the wrong turn". A line of working as a path in space; one step bends away. Fixing it pulls the path back. */
import { calm, loadThree, makeStage } from './three-kit.js';
const box = document.getElementById('path-stage'), canvas = document.getElementById('path-canvas');
const button = document.getElementById('path-fix'), caption = document.getElementById('path-caption'), layer = document.getElementById('path-labels');
let fixed = false, target = 0;
button.addEventListener('click', () => {
  fixed = !fixed; target = fixed ? 1 : 0;
  button.setAttribute('aria-pressed', String(fixed)); button.textContent = fixed ? 'Show the slip again' : 'Fix the sign';
  caption.textContent = fixed ? '−3x + 4x is +x. The path runs straight to the answer.' : 'One line of this working takes a wrong turn.';
});
try {
  const THREE = await loadThree();
  const scene = new THREE.Scene(), group = new THREE.Group(); scene.add(group);
  scene.add(new THREE.HemisphereLight(0xffffff, 0x9db3a6, 1.7));
  const sun = new THREE.DirectionalLight(0xffffff, 1.6); sun.position.set(3, 6, 5); scene.add(sun);
  const V = (x, y, z) => new THREE.Vector3(x, y, z);
  const pine = new THREE.Color('#1b4237'), orange = new THREE.Color('#ff7424'), mint = new THREE.Color('#5fb98a');
  const start = V(-3.3, 1.35, -.4), mid = V(-1.15, .35, .55), wrong = V(1.1, -1.35, 1.1), right = V(1.35, .75, -.2), end = V(3.2, .2, .2);
  const mat = c => new THREE.MeshStandardMaterial({ color: c, roughness: .35, metalness: .1 });
  const tube = (pts, color, r) => { const m = new THREE.Mesh(new THREE.TubeGeometry(new THREE.CatmullRomCurve3(pts), 90, r, 14), mat(color)); group.add(m); return m; };
  tube([start, V(-2.2, 1.15, .3), mid], pine, .07);
  const slip = tube([mid, V(-.1, -.55, 1.1), wrong], orange, .07);
  const fix = tube([mid, V(.2, .85, .1), right], mint, .07), tail = tube([right, V(2.4, .65, .15), end], mint, .07);
  const count = fix.geometry.index.count, tcount = tail.geometry.index.count;
  const node = (p, color, r = .2) => { const m = new THREE.Mesh(new THREE.IcosahedronGeometry(r, 1), new THREE.MeshStandardMaterial({ color, roughness: .25, flatShading: true })); m.position.copy(p); group.add(m); return m; };
  const nodes = [node(start, pine), node(mid, pine), node(wrong, orange, .27), node(right, mint, .27), node(end, mint, .24)];
  const ring = new THREE.Mesh(new THREE.TorusGeometry(.46, .018, 8, 64), mat(orange)); ring.position.copy(wrong); group.add(ring);
  // a floor grid and drifting symbols give the space its depth
  const grid = new THREE.GridHelper(16, 32, 0xbfcabf, 0xd4dbd2); grid.position.y = -2.35; group.add(grid);
  const sprite = ch => { const c = document.createElement('canvas'); c.width = c.height = 96; const g = c.getContext('2d'); g.font = '500 68px Georgia'; g.textAlign = 'center'; g.textBaseline = 'middle'; g.fillStyle = '#1b4237'; g.fillText(ch, 48, 50);
    const s = new THREE.Sprite(new THREE.SpriteMaterial({ map: new THREE.CanvasTexture(c), transparent: true, opacity: .2, depthWrite: false })); return s; };
  const symbols = ['∫', '√', 'π', 'Σ', '{ }', 'x²', '≠', 'θ', '[i]', '∞', '÷', 'λ'].map((ch, i) => { const s = sprite(ch), a = i * 2.4;
    s.position.set(Math.cos(a) * (3 + i % 3), -1.2 + (i * .73) % 3.4, -1.8 - (i % 4) * .8); s.scale.setScalar(.55 + (i % 3) * .18); s.userData.y = s.position.y; group.add(s); return s; });
  const spark = node(start, 0xffffff, .09); spark.material.emissive.set('#ffb27a');
  const labels = [['(x − 3)(x + 4)', start, ''], ['x² + 4x − 3x − 12', mid, ''], ['x² − x − 12', wrong, 'wrong'], ['x² + x − 12', right, 'right']].map(([text, pos, cls]) => {
    const s = document.createElement('span'); s.textContent = text; s.className = cls; layer.append(s); return { s, pos, cls }; });
  const wrongPath = new THREE.CatmullRomCurve3([start, V(-2.2, 1.15, .3), mid, V(-.1, -.55, 1.1), wrong]);
  const rightPath = new THREE.CatmullRomCurve3([start, V(-2.2, 1.15, .3), mid, V(.2, .85, .1), right, V(2.4, .65, .15), end]);
  let k = 0;
  makeStage(THREE, canvas, box, (t, dt, { renderer, camera, pointer, width, height }) => {
    k = calm ? target : k + (target - k) * Math.min(1, dt * 3.2);
    const narrow = width < 620, scroll = Math.min(1, Math.max(0, -box.getBoundingClientRect().top / height));
    camera.position.set(pointer.x * 1.4, .5 - pointer.y * .9 + scroll * 2, narrow ? 17 : width < 900 ? 13 : 10.6); camera.lookAt(0, -.25, 0);
    group.rotation.y = pointer.spin + Math.sin(t * .25) * .12;
    fix.geometry.setDrawRange(0, Math.floor(count * Math.min(1, k * 1.5) / 3) * 3);
    tail.geometry.setDrawRange(0, Math.floor(tcount * Math.max(0, k * 2 - 1) / 3) * 3);
    slip.material.transparent = true; slip.material.opacity = 1 - k * .82;
    nodes[2].scale.setScalar((1 - k * .55) * (1 + Math.sin(t * 3.2) * .08 * (1 - k)));
    nodes[3].scale.setScalar(.35 + k * .65); nodes[4].scale.setScalar(.35 + k * .65);
    nodes.forEach((n, i) => { n.rotation.set(t * .3 + i, t * .45 + i, 0); });
    ring.scale.setScalar(Math.max(.001, (1 - k) * (1 + (t * .9 % 1) * .55))); ring.lookAt(camera.position);
    symbols.forEach((s, i) => { s.position.y = s.userData.y + Math.sin(t * .5 + i) * .18; });
    spark.position.copy((k > .5 ? rightPath : wrongPath).getPoint(calm ? 1 : (t * .17) % 1));
    group.updateMatrixWorld(); camera.updateMatrixWorld();
    renderer.render(scene, camera);
    const v = new THREE.Vector3();
    labels.forEach(({ s, pos, cls }) => {
      v.copy(pos); group.localToWorld(v); v.project(camera);
      const x = Math.min(width - s.offsetWidth - 8, Math.max(8, (v.x * .5 + .5) * width - s.offsetWidth / 2));
      const y = (-v.y * .5 + .5) * height + (cls === 'wrong' ? 24 : -54);
      s.style.transform = `translate(${x}px, ${y}px)`;
      s.style.opacity = cls === 'wrong' ? 1 - k * .65 : cls === 'right' ? k : 1;
    });
  });
} catch (error) {
  console.warn('3D scene unavailable, showing the working as text.', error);
  box.classList.add('no-webgl');
}
