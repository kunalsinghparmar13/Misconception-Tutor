/* Humex's signature: the room reacts to the conversation. Rings of light follow whether Humo is speaking,
   thinking or listening (read from the status line code.js keeps), and his latest line shows as a subtitle. */
(() => {
  const studio = document.querySelector('.studio'), state = document.getElementById('state'), canvas = document.getElementById('aura');
  const subtitle = document.getElementById('subtitle'), messages = document.getElementById('messages');
  const calm = window.sikoraPrefs?.calm ?? matchMedia('(prefers-reduced-motion: reduce)').matches;
  let mode = 'idle', timer, kick = () => {};
  const read = () => { const s = state.textContent;
    mode = /speaking/i.test(s) ? 'speaking' : /listening/i.test(s) ? 'listening' : /thinking/i.test(s) ? 'thinking' : 'idle';
    studio.dataset.voice = mode; kick(); };
  new MutationObserver(read).observe(state, { childList: true, characterData: true, subtree: true }); read();
  new MutationObserver(records => records.forEach(r => r.addedNodes.forEach(n => {
    if (n.tagName !== 'ARTICLE' || n.classList.contains('user')) return;
    const text = n.querySelector('p')?.textContent || ''; subtitle.textContent = text; subtitle.hidden = !text;
    clearTimeout(timer); timer = setTimeout(() => { subtitle.hidden = true; }, Math.max(6000, text.length * 65));
  }))).observe(messages, { childList: true });

  const gl = canvas.getContext('webgl', { antialias: false, alpha: true, powerPreference: 'low-power' });
  if (!gl) return;                                   // the CSS gradient stays
  const compile = (type, src) => { const s = gl.createShader(type); gl.shaderSource(s, src); gl.compileShader(s); return s; };
  const program = gl.createProgram();
  gl.attachShader(program, compile(gl.VERTEX_SHADER, 'attribute vec2 p;void main(){gl_Position=vec4(p,0.,1.);}'));
  gl.attachShader(program, compile(gl.FRAGMENT_SHADER, `precision mediump float;
    uniform vec2 res, look; uniform float t, energy; uniform vec3 tint;
    float hash(vec2 p){return fract(sin(dot(p,vec2(41.3,289.1)))*43758.5);}
    void main(){
      vec2 uv=(gl_FragCoord.xy-res*.5)/res.y;
      // a lamp above him that leans toward the pointer, with haze caught in its beam
      vec2 d=uv-vec2(look.x*.22,.72);
      float ang=atan(d.x,-d.y);
      float beam=exp(-ang*ang*13.)*smoothstep(1.35,.1,length(d));
      beam*=.8+.2*sin(ang*38.+t*.5)*sin(ang*17.-t*.3);
      // the floor: a plane seen in perspective, carrying rings outward from his feet
      float fy=-.27-uv.y; float floorLight=0.;
      if(fy>0.){
        float z=.22/(fy+.04); vec2 p=vec2((uv.x-look.x*.04)*z*2.2,(z-1.25)*2.4);
        float r=length(p);
        for(int i=0;i<4;i++){ float f=fract(t*(.06+energy*.17)+float(i)*.25); floorLight+=smoothstep(.035+energy*.03,0.,abs(r-f*2.6))*(1.-f); }
        floorLight=floorLight*(.35+energy*.9)+exp(-r*r*1.6)*(.22+energy*.3);
        floorLight*=smoothstep(0.,.07,fy);
      }
      // a halo behind his head that swells with his voice
      float a=atan(uv.y-.17,uv.x), r=length(uv-vec2(0.,.17));
      float wob=(sin(a*6.+t*2.1)+sin(a*11.-t*2.9))*.004*energy*4.;
      float halo=smoothstep(.006,0.,abs(r+wob-.31))*(.18+energy*.7)+exp(-r*r*14.)*.1;
      // dust, one mote per cell, drifting up through the beam
      vec2 q=uv*13.; q.y-=t*(.18+energy*.5); vec2 id=floor(q), g=fract(q)-.5;
      g+=(vec2(hash(id),hash(id+7.))-.5)*.7;
      float mote=smoothstep(.07,0.,length(g))*step(.72,hash(id+3.))*(.25+beam*1.4);
      float al=clamp(beam*(.16+energy*.14)+floorLight+halo+mote*.6,0.,.9);
      gl_FragColor=vec4(tint*al,al);
    }`));
  gl.linkProgram(program); if (!gl.getProgramParameter(program, gl.LINK_STATUS)) return;
  gl.useProgram(program);
  gl.bindBuffer(gl.ARRAY_BUFFER, gl.createBuffer()); gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 3, -1, -1, 3]), gl.STATIC_DRAW);
  gl.enableVertexAttribArray(0); gl.vertexAttribPointer(0, 2, gl.FLOAT, false, 0, 0);
  const u = n => gl.getUniformLocation(program, n), uRes = u('res'), uT = u('t'), uE = u('energy'), uC = u('tint'), uL = u('look');
  let lx = 0, lean = 0;
  studio.addEventListener('pointermove', e => { const r = studio.getBoundingClientRect(); lx = (e.clientX - r.left) / r.width * 2 - 1; kick(); }, { passive: true });
  const looks = { idle: [.12, [.62, .86, .72]], speaking: [1, [1, .9, .62]], listening: [.65, [1, .55, .25]], thinking: [.4, [.65, .82, 1]] };
  let energy = .12, tint = [.62, .86, .72], clock = 0, last = 0, raf = 0, visible = true;
  const frame = ms => {
    raf = 0; const dt = Math.min(.05, (ms - last) / 1000 || .016); last = ms;
    const [e, c] = looks[mode], k = calm ? 1 : Math.min(1, dt * 4);
    energy += (e - energy) * k; tint = tint.map((v, i) => v + (c[i] - v) * k); clock += calm ? 0 : dt;
    const w = Math.round(canvas.clientWidth * .75), h = Math.round(canvas.clientHeight * .75);
    if (canvas.width !== w || canvas.height !== h) { canvas.width = w; canvas.height = h; gl.viewport(0, 0, w, h); }
    gl.uniform2f(uRes, w, h); gl.uniform1f(uT, clock + 3); gl.uniform1f(uE, energy); lean += (lx - lean) * k * .5; gl.uniform2f(uL, lean, 0); gl.uniform3fv(uC, tint); gl.drawArrays(gl.TRIANGLES, 0, 3);
    if (visible && !calm && !document.hidden) raf = requestAnimationFrame(frame);
  };
  kick = () => { if (!raf) raf = requestAnimationFrame(frame); };
  new IntersectionObserver(([x]) => { visible = x.isIntersecting; if (visible) kick(); }).observe(studio);
  document.addEventListener('visibilitychange', kick); new ResizeObserver(kick).observe(studio); kick();
})();
