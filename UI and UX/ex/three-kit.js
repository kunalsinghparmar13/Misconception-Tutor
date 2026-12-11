/* Shared setup for the WebGL scenes: lazy three.js, capped pixel ratio, renders only while visible. */
export const calm = window.sikoraPrefs?.calm ?? matchMedia('(prefers-reduced-motion: reduce)').matches;
export const loadThree = () => import('/vendor/three-0.170.0.module.min.js')  // self-hosted copy of three@0.170.0, see vendor/README.md;
export function makeStage(THREE, canvas, box, draw) {
  const renderer = new THREE.WebGLRenderer({ canvas, antialias: true, alpha: true, powerPreference: 'low-power' });
  renderer.setPixelRatio(Math.min(devicePixelRatio, 1.75));
  const camera = new THREE.PerspectiveCamera(34, 1, .1, 100);
  const pointer = { x: 0, y: 0, drag: 0, spin: 0 };
  let w = 1, h = 1, visible = false, raf = 0, last = 0, dragging = null;
  const size = () => { w = box.clientWidth || 1; h = box.clientHeight || 1; renderer.setSize(w, h, false); camera.aspect = w / h; camera.updateProjectionMatrix(); };
  const frame = ms => {
    raf = 0; const t = ms / 1000, dt = Math.min(.05, t - last || .016); last = t;
    pointer.spin += (pointer.drag - pointer.spin) * Math.min(1, dt * 6);
    draw(calm ? 0 : t, dt, { renderer, camera, pointer, width: w, height: h });
    if (visible && !document.hidden) raf = requestAnimationFrame(frame);
  };
  const kick = () => { if (!raf) raf = requestAnimationFrame(frame); };
  new ResizeObserver(() => { size(); kick(); }).observe(box);
  new IntersectionObserver(([e]) => { visible = e.isIntersecting; if (visible) kick(); }).observe(box);
  document.addEventListener('visibilitychange', () => { if (!document.hidden && visible) kick(); });
  box.addEventListener('pointermove', e => { const r = box.getBoundingClientRect(); pointer.x = (e.clientX - r.left) / r.width - .5; pointer.y = (e.clientY - r.top) / r.height - .5;
    if (dragging !== null) { pointer.drag += (e.clientX - dragging) * .006; dragging = e.clientX; } if (calm) kick(); });
  box.addEventListener('pointerdown', e => { if (!e.target.closest('button')) dragging = e.clientX; });
  addEventListener('pointerup', () => { dragging = null; });
  size(); kick();
  const v = new THREE.Vector3();
  const project = (pos, group) => { v.copy(pos); if (group) group.localToWorld(v); v.project(camera); return { x: (v.x * .5 + .5) * w, y: (-v.y * .5 + .5) * h, z: v.z }; };
  return { renderer, camera, kick, project, pointer };
}
