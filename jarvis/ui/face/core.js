// The core: a particle field drawn on the GPU, inside fine technical rings. Every particle's place is worked out in the vertex shader
// from its number and the time, so nothing is computed or uploaded per particle here. States only move the numbers in STATES;
// each number glides to its new value, so a change of state never jumps.
"use strict";

const STATES = {
  //          speed  swirl  spread focus  align  heat   rings  noise  dim
  standby:   {speed: .32, swirl: .10, spread: 1.00, focus: .00, align: .00, heat: .62, rings: .35, dim: 1.0, fps: 60},
  listening: {speed: .55, swirl: .16, spread: 1.03, focus: .22, align: .00, heat: 1.00, rings: .70, dim: 1.0, fps: 60},
  thinking:  {speed: .80, swirl: .85, spread: .84, focus: .55, align: .45, heat: .98, rings: 1.9, dim: 1.0, fps: 60},
  speaking:  {speed: .62, swirl: .22, spread: .98, focus: .30, align: .10, heat: 1.10, rings: .80, dim: 1.0, fps: 60},
  executing: {speed: .70, swirl: 1.10, spread: .92, focus: .30, align: .85, heat: .92, rings: 1.3, dim: 1.0, fps: 60},
  attention: {speed: .36, swirl: .12, spread: .96, focus: .20, align: .00, heat: .80, rings: .35, dim: 1.0, fps: 30},
  paused:    {speed: .08, swirl: .03, spread: .94, focus: .18, align: .06, heat: .56, rings: .08, dim: .82, fps: 12},
  offline:   {speed: .08, swirl: .02, spread: .94, focus: .00, align: .00, heat: .16, rings: .04, dim: .38, fps: 8},
};
const EXTENT = 2.05;   // half the canvas, in core radii

const PARTICLES = `#version 300 es
precision highp float;
uniform float uTime, uSwirl, uSpread, uFocus, uAlign, uHeat, uLevel, uPx, uDim, uTurn;
uniform int uCount;
out vec3 vColour;
uint pcg(uint v){ uint s = v*747796405u + 2891336453u; uint w = ((s >> ((s >> 28u) + 4u)) ^ s)*277803737u; return (w >> 22u) ^ w; }
float h(uint n){ return float(pcg(n)) / 4294967295.0; }
vec3 mod289(vec3 x){ return x - floor(x/289.0)*289.0; }
vec4 mod289(vec4 x){ return x - floor(x/289.0)*289.0; }
vec4 perm(vec4 x){ return mod289((x*34.0 + 1.0)*x); }
float noise(vec3 v){                                    // simplex noise, Ashima Arts / Gustavson (MIT)
  const vec2 C = vec2(1.0/6.0, 1.0/3.0);
  vec3 i = floor(v + dot(v, C.yyy)), x0 = v - i + dot(i, C.xxx);
  vec3 g = step(x0.yzx, x0.xyz), l = 1.0 - g, i1 = min(g.xyz, l.zxy), i2 = max(g.xyz, l.zxy);
  vec3 x1 = x0 - i1 + C.xxx, x2 = x0 - i2 + C.yyy, x3 = x0 - 0.5;
  i = mod289(i);
  vec4 p = perm(perm(perm(i.z + vec4(0.0, i1.z, i2.z, 1.0)) + i.y + vec4(0.0, i1.y, i2.y, 1.0)) + i.x + vec4(0.0, i1.x, i2.x, 1.0));
  vec3 ns = 0.142857142857*vec3(2.0, 0.5, 1.0) - vec3(0.0, 0.5, 0.0) - vec3(0.0, 0.0, 0.0);
  vec4 j = p - 49.0*floor(p*0.0204081632653);
  vec4 x_ = floor(j*0.142857142857), y_ = floor(j - 7.0*x_);
  vec4 x = x_*0.285714285714 - 0.928571428571, y = y_*0.285714285714 - 0.928571428571, hh = 1.0 - abs(x) - abs(y);
  vec4 b0 = vec4(x.xy, y.xy), b1 = vec4(x.zw, y.zw), s0 = floor(b0)*2.0 + 1.0, s1 = floor(b1)*2.0 + 1.0, sh = -step(hh, vec4(0.0));
  vec4 a0 = b0.xzyw + s0.xzyw*sh.xxyy, a1 = b1.xzyw + s1.xzyw*sh.zzww;
  vec3 p0 = vec3(a0.xy, hh.x), p1 = vec3(a0.zw, hh.y), p2 = vec3(a1.xy, hh.z), p3 = vec3(a1.zw, hh.w);
  vec4 n = 1.79284291400159 - 0.85373472095314*vec4(dot(p0,p0), dot(p1,p1), dot(p2,p2), dot(p3,p3));
  p0 *= n.x; p1 *= n.y; p2 *= n.z; p3 *= n.w;
  vec4 m = max(0.6 - vec4(dot(x0,x0), dot(x1,x1), dot(x2,x2), dot(x3,x3)), 0.0); m *= m;
  return 42.0*dot(m*m, vec4(dot(p0,x0), dot(p1,x1), dot(p2,x2), dot(p3,x3)));
}
vec3 flow(vec3 p){ return vec3(noise(p), noise(p + vec3(31.4, 7.7, 11.1)), noise(p + vec3(5.2, 61.3, 23.9))); }
vec3 dir(uint n){ float z = h(n)*2.0 - 1.0, a = h(n + 7919u)*6.2831853; return vec3(sqrt(1.0 - z*z)*vec2(cos(a), sin(a)), z); }
void main(){
  uint id = uint(gl_VertexID), seed = id*4u + 11u;
  float r1 = h(seed), r2 = h(seed + 1u), r3 = h(seed + 2u), kind = float(gl_VertexID)/float(uCount);
  vec3 p; float gain, size = 1.0, hot = 0.0;
  // Coherent folded sheets: neighbouring filaments share phase and curvature.
  // The sheet folds concentrate light into narrow caustics under additive blending.
  float ember = step(.964, kind);
  float phase = .41*uTime;
  if (kind < .84) {
    uint bundle = id % 7u;
    float lane = float((id / 7u) % 19u) / 18.0 - .5;
    float b = float(bundle)*2.39996;
    float t = 6.2831853*r1 + uSwirl*(1.0 + .05*b);
    float wave = sin(t*3.0 + phase + b + lane*.7);
    float radius = .53 + .16*wave + .14*cos(2.*t - b - phase*.62) + .24*lane;
    vec3 axis = normalize(mix(dir(1501u + bundle),vec3(.31,1.,.33), uAlign*.72));
    vec3 side = normalize(cross(axis,vec3(0.,0.,1.))), up = cross(side,axis);
    p = radius*(cos(t)*side + sin(t)*up) + axis*(.18*sin(t*2. + phase + b) + lane*.17);
    p += dir(seed+3u)*(.001 + .045*r2*r2*r2);
    gain = (.62 + .6*wave*wave)*(.51 + .78*r3);
    size = .96 + .24*r2; hot = .10 + .22*max(0., wave);
  } else {
    p = dir(seed+5u)*mix(.67*pow(r1,.54),.71+.37*r1*r1,ember);
    gain = mix(.76,.28*(1.-.7*r1),ember);
    size = 1. + .6*r2*r2; hot = -.52*ember;
  }
  vec3 w = flow(p*1.12 + vec3(.0, uTime*.115, uTime*.055));
  p += w*.235;
  p += flow(p*2.65 - vec3(uTime*.14,0.,0.))*.061;
  p.x += .09*sin(p.y*4. + phase)*cos(p.z*3.);
  p *= .90;
  float lobe = noise(p*1.5 + vec3(uTime*0.11, 4.0, 0.0));
  p *= uSpread*(1.0 + 0.085*lobe) * (1.0 + uLevel*(0.10 + 0.16*max(0.0, lobe)));
  p *= mix(1.0, 0.70 + 0.30*smoothstep(0.0, 1.0, length(p)), uFocus);
  float ty = uTurn, tx = 0.32 + 0.10*sin(uTurn*0.6);
  p.xz = mat2(cos(ty), -sin(ty), sin(ty), cos(ty))*p.xz;
  p.yz = mat2(cos(tx), -sin(tx), sin(tx), cos(tx))*p.yz;
  float z = 3.6/(3.6 - p.z), d = length(p);
  gl_Position = vec4(p.xy*z/${EXTENT.toFixed(2)}, 0.0, 1.0);
  float clump = smoothstep(-0.05, 0.85, noise(p*1.9 + vec3(0.0, -uTime*0.13, uTime*0.09)));
  float near = clamp(0.76 + 0.53*p.z, 0.12, 1.15), centre = exp(-d*d*2.3);
  float heat = clamp(hot + 0.30*clump + 0.34*centre + 0.20*near*clump + 0.22*uLevel*centre + 0.12*(uHeat - 0.6), 0.0, 1.0);
  vec3 c = mix(vec3(0.30, 0.028, 0.008), vec3(1.0, 0.105, 0.016), smoothstep(0.0, 0.40, heat));
  c = mix(c, vec3(1.0, 0.30, 0.052), smoothstep(0.40, 0.72, heat));
  c = mix(c, vec3(1.0, 0.82, 0.58), smoothstep(0.72, 1.0, heat));
  gl_PointSize = max(1.0, uPx*size*z*(0.72 + 0.65*r3));
  float twinkle = 0.78 + 0.22*sin(uTime*(1.2 + 2.0*r2) + r1*40.0);
  vColour = c*gain*near*twinkle*(0.54 + 1.22*clump + 0.66*centre)*(0.93 + 0.62*uHeat)*(1.0 + 0.55*uLevel)*uDim;
}`;
const DOT = `#version 300 es
precision mediump float; in vec3 vColour; out vec4 o;
void main(){ vec2 q = gl_PointCoord*2.0 - 1.0; float d = dot(q, q); if (d > 1.0) discard; o = vec4(vColour*exp(-d*2.6)*(1.0 - d), 1.0); }`;
const QUAD = `#version 300 es
out vec2 uv; void main(){ uv = vec2(gl_VertexID & 1, gl_VertexID >> 1)*2.0; gl_Position = vec4(uv*2.0 - 1.0, 0.0, 1.0); }`;
const BLUR = `#version 300 es
precision mediump float; in vec2 uv; uniform sampler2D tex; uniform vec2 by; out vec4 o;
void main(){ vec3 c = texture(tex, uv).rgb*0.227027;
  c += (texture(tex, uv + by*1.3846).rgb + texture(tex, uv - by*1.3846).rgb)*0.316216;
  c += (texture(tex, uv + by*3.2308).rgb + texture(tex, uv - by*3.2308).rgb)*0.070270; o = vec4(c, 1.0); }`;
const FINISH = `#version 300 es
precision highp float; in vec2 uv; out vec4 o;
uniform sampler2D sharp, soft, wide; uniform float uR, uA, uB, uC, uHeat, uDim, uLevel, uRed, uProgress, uRings, uBreath; uniform vec3 uGround;
const float TAU = 6.2831853;
float line(float d, float w){ return 1.0 - smoothstep(w*0.5, w*0.5 + 1.1, abs(d)); }   // distances in device pixels
float turn(float a, float by){ return fract((a + by)/TAU); }
void main(){
  vec2 p = (uv*2.0 - 1.0)*${EXTENT.toFixed(2)}; float r = length(p), a = atan(p.y, p.x), px = r*uR;
  vec3 light = texture(sharp, uv).rgb*1.55 + texture(soft, uv).rgb*vec3(.95,.68,.44) + texture(wide, uv).rgb*vec3(1.38,.52,.26);
  light += vec3(1., .10, .025)*exp(-r*r*1.45)*.29*uHeat*uDim*uBreath;               // air around it
  light += vec3(0.75, 0.13, 0.03)*exp(-r*1.75)*0.040*uHeat*uDim;
  light = mix(light, light*vec3(1.15, 0.38, 0.34), uRed);
  // A small amount of spectral whitening on filament peaks only.
  float peak = smoothstep(.82,3.2,light.r);
  light.gb += peak * vec2(.46,.27) * (1. - uRed);
  vec3 c = 1.0 - exp(-light*1.5);
  vec3 amber = mix(vec3(1.0, 0.52, 0.20), vec3(1.0, 0.24, 0.15), uRed); float g = 0.0;
  if (uRings > 0.0) {
    float radius = uR*.945;
    float s = radius/170.0;                                                                 // marks keep their proportion
    g += line(px - 1.16*radius, 0.1)*0.21;
    float t = turn(a, uA), n = 180.0, k = floor(t*n + 0.5), off = abs(t*n - k)/n*TAU*px, major = step(mod(k, 15.0), 0.5), mid = step(mod(k, 5.0), 0.5);
    float len = mix(mix(3.0, 5.5, mid), 10.0, major)*s*(1.0 + 0.5*uLevel);
    g += line(off, 1.0)*step(1.205*radius, px)*step(px, 1.205*radius + len)*mix(0.20, 0.55, max(mid*0.5, major));
    float u = turn(a, uB), seg = step(u, 0.21) + step(0.31, u)*step(u, 0.38) + step(0.50, u)*step(u, 0.76) + step(0.84, u)*step(u, 0.865);
    g += line(px - 1.345*radius, 0.24)*(0.06 + 0.46*seg);
    float v = turn(a, uC), k2 = floor(v*4.0 + 0.5)/4.0, node = length(vec2((v - k2)*TAU*px, px - 1.50*radius));
    g += line(px - 1.50*radius, 0.12)*0.14*smoothstep(3.0, 9.0, node/s) + (1.0 - smoothstep(1.4*s, 1.4*s + 1.2, node))*0.75;
    float d = turn(a, -uA*0.6)*240.0, dot_ = length(vec2((fract(d) - 0.5)/240.0*TAU*px, px - 1.64*radius));
    g += (1.0 - smoothstep(0.28*s, 0.28*s + 1.1, dot_))*0.17;
    float q = abs(fract(a/TAU*4.0 + 0.5) - 0.5)/4.0*TAU*px;                              // four fixed calibration marks
    g += line(q, 0.2)*step(1.76*radius, px)*step(px, 1.81*radius)*0.20 + line(px - 1.80*radius, 0.05)*0.082*smoothstep(26.0*s, 60.0*s, q);
    if (uProgress >= 0.0) { float w = fract(0.25 - a/TAU); g += line(px - 1.275*radius, 2.4)*(0.10 + 0.95*step(w, uProgress)); }
    g *= uRings*uDim;
  }
  c += amber*g*0.72;
  c += uGround*(1.0 - max(c.r, max(c.g, c.b)));
  float edge = 1.0 - smoothstep(0.86, 1.0, max(abs(uv.x*2.0 - 1.0), abs(uv.y*2.0 - 1.0)));
  c = mix(uGround, c, edge);
  c += (fract(sin(dot(gl_FragCoord.xy, vec2(12.9898, 78.233)))*43758.5453) - 0.5)/255.0;  // no bands in the dark
  o = vec4(c, 1.0);
}`;

class Core {
  constructor(canvas, {count = 20000, rings = 1, ground = [0,0,0], cap = 2} = {}) {
    const gl = this.gl = canvas.getContext("webgl2", {alpha: false, antialias: false, depth: false, powerPreference: "low-power", preserveDrawingBuffer: !!window.KEEP_FRAME});
    if (!gl || !gl.getExtension("EXT_color_buffer_float") && !gl.getExtension("EXT_color_buffer_half_float")) throw new Error("WebGL 2 isn't available");
    this.canvas = canvas; this.full = this.count = count; this.rings = rings; this.ground = ground; this.cap = cap;
    this.particles = this._program(PARTICLES, DOT); this.blur = this._program(QUAD, BLUR); this.finish = this._program(QUAD, FINISH);
    gl.bindVertexArray(this.vao = gl.createVertexArray());
    this.state = "standby"; this.now = {...STATES.standby}; this.time = 40; this.swirl = 0; this.turn = 0; this.a = this.b = this.c = 0;
    this.lvl = this.heard = 0; this.red = 0; this.progress = this.reached = -1; this.calm = false; this.saving = false; this.running = false; this.quality = 1; this.slow = 0;
    this.at = (t, size) => { gl.bindFramebuffer(gl.FRAMEBUFFER, t ? t.fb : null); gl.viewport(0, 0, size, size); };
    this.bind = (i, t) => { gl.activeTexture(gl.TEXTURE0 + i); gl.bindTexture(gl.TEXTURE_2D, t.tex); };
    this.pass = (from, to, x, y) => { this.at(to, to.size); this.bind(0, from); gl.uniform2f(this.blur.u.by, x/to.size, y/to.size); gl.drawArrays(gl.TRIANGLES, 0, 3); };
    this.runFrame = t => { if (this.running) { this.frame(t); if (!this.calm || t < this.settleUntil) this._next(); } };
    this.schedule = () => { if (this.running) this.raf = requestAnimationFrame(this.runFrame); };
    canvas.addEventListener("webglcontextlost", e => { e.preventDefault(); this.lost = true; });
    canvas.addEventListener("webglcontextrestored", () => location.reload());
    this.resize();
  }
  _program(vs, fs) {
    const gl = this.gl, p = gl.createProgram();
    for (const [type, source] of [[gl.VERTEX_SHADER, vs], [gl.FRAGMENT_SHADER, fs]]) {
      const s = gl.createShader(type); gl.shaderSource(s, source); gl.compileShader(s);
      if (!gl.getShaderParameter(s, gl.COMPILE_STATUS)) throw new Error(gl.getShaderInfoLog(s));
      gl.attachShader(p, s);
    }
    gl.linkProgram(p);
    if (!gl.getProgramParameter(p, gl.LINK_STATUS)) throw new Error(gl.getProgramInfoLog(p));
    const u = {}; for (let i = 0; i < gl.getProgramParameter(p, gl.ACTIVE_UNIFORMS); i++) { const n = gl.getActiveUniform(p, i).name; u[n] = gl.getUniformLocation(p, n); }
    return {p, u};
  }
  _target(size) {
    const gl = this.gl, tex = gl.createTexture(), fb = gl.createFramebuffer();
    gl.bindTexture(gl.TEXTURE_2D, tex); gl.texStorage2D(gl.TEXTURE_2D, 1, gl.RGBA16F, size, size);
    for (const [k, v] of [[gl.TEXTURE_MIN_FILTER, gl.LINEAR], [gl.TEXTURE_MAG_FILTER, gl.LINEAR], [gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE], [gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE]]) gl.texParameteri(gl.TEXTURE_2D, k, v);
    gl.bindFramebuffer(gl.FRAMEBUFFER, fb); gl.framebufferTexture2D(gl.FRAMEBUFFER, gl.COLOR_ATTACHMENT0, gl.TEXTURE_2D, tex, 0);
    return {tex, fb, size};
  }
  resize() {
    const side = this.canvas.clientWidth, dpr = Math.min(window.devicePixelRatio || 1, this.cap)*this.quality, size = Math.max(32, Math.round(side*dpr));
    if (size === this.size) return;
    const gl = this.gl; this.size = this.canvas.width = this.canvas.height = size; this.dpr = dpr;
    for (const t of this.targets || []) { gl.deleteTexture(t.tex); gl.deleteFramebuffer(t.fb); }
    const q = Math.max(8, size >> 2), e = Math.max(4, size >> 3);
    this.targets = [this._target(size), this._target(q), this._target(q), this._target(e), this._target(e)]; this.wake();
  }
  set(state) { if (STATES[state] && state !== this.state) { this.state = state; if (state === "attention") this.red = 1; this.wake(); } }
  set calm(value) {
    if (this._calm === value) return;
    this._calm = value;
    if (this.running) { this.stop(); this.start(); }
  }
  get calm() { return this._calm; }
  level(v) { this.heard = Math.min(1, Math.max(0, v)); }
  start() { if (this.running || this.lost) return; this.running = true; this.last = performance.now(); this.settleUntil = this.last + 1500; this._next(true); }
  stop() { this.running = false; clearTimeout(this.timer); cancelAnimationFrame(this.raf); }
  wake() { if (this.running && this.calm) { this.settleUntil = performance.now()+1500; clearTimeout(this.timer); cancelAnimationFrame(this.raf); this._next(true); } }
  release() { this.stop(); const x = this.gl.getExtension("WEBGL_lose_context"); if (x) x.loseContext(); this.lost = true; }
  fps() { const f = STATES[this.state].fps; return this.calm ? Math.min(f, 6) : this.saving ? this.state === "standby" ? 20 : Math.min(f, 30)*(f <= 24 ? .8 : 1) : f; }
  _next(now) {
    const wait = now ? 0 : Math.max(0, 1000/this.fps() - 9);
    if (wait < 9) this.schedule(); else this.timer = setTimeout(this.schedule, wait);
  }
  frame(t) {
    const gap = t - this.last, dt = Math.min(.12, Math.max(0, gap/1000)); this.last = t; this.step(dt); this.draw(); this.frames = (this.frames || 0) + 1;
    if (this.fps() === 60) {                          // too slow for this machine: fewer pixels first, then fewer particles
      this.slow = gap > 30 ? this.slow + 1 : Math.max(0, this.slow - .25);
      if (this.slow > 20) { this.slow = 0; if (this.quality > .6) { this.quality = this.quality > .8 ? .8 : .6; this.resize(); } else this.count = Math.max(Math.min(this.full,6000), this.count*.75 | 0); }
    }
  }
  step(dt) {
    const to = STATES[this.state], k = 1 - Math.exp(-dt*2.6), n = this.now;
    for (const key in n) n[key] += (to[key] - n[key])*k;
    const pace = this.calm ? 0 : 1, want = this.calm ? 0 : this.heard;
    this.lvl += (want - this.lvl)*(1 - Math.exp(-dt*(want > this.lvl ? 22 : 7)));
    this.red += ((this.state === "attention" ? .55 : 0) - this.red)*(1 - Math.exp(-dt*1.4));
    this.reached = this.progress < 0 || this.reached < 0 ? this.progress : this.reached + (this.progress - this.reached)*(1 - Math.exp(-dt*5));
    this.time += dt*n.speed*pace*1.9; this.swirl += dt*n.swirl*pace; this.turn += dt*(.045 + .12*n.swirl)*pace;
    this.a += dt*.030*n.rings*pace; this.b -= dt*.075*n.rings*pace; this.c += dt*.018*n.rings*pace;
  }
  draw() {
    const gl = this.gl, n = this.now, [scene, q1, q2, e1, e2] = this.targets, R = this.size/2/EXTENT, breath = 1 + .05*Math.sin(this.time*1.15);
    const {at, bind, pass} = this;
    at(scene, scene.size); gl.clearColor(0, 0, 0, 1); gl.clear(gl.COLOR_BUFFER_BIT);
    gl.enable(gl.BLEND); gl.blendFunc(gl.ONE, gl.ONE);
    let u = this.particles.u; gl.useProgram(this.particles.p);
    gl.uniform1f(u.uTime, this.time);
    gl.uniform1f(u.uSwirl, this.swirl);
    gl.uniform1f(u.uSpread, n.spread*breath);
    gl.uniform1f(u.uFocus, n.focus);
    gl.uniform1f(u.uAlign, n.align);
    gl.uniform1f(u.uHeat, n.heat);
    gl.uniform1f(u.uLevel, this.lvl);
    gl.uniform1f(u.uDim, (this.rings ? 1 : .27)*n.dim*Math.sqrt(20000/this.count)*Math.min(1, .55 + R/330*.45));
    gl.uniform1f(u.uTurn, this.turn);
    gl.uniform1f(u.uPx, this.rings ? Math.max(1.56, R/89) : 1.25);
    gl.uniform1i(u.uCount, this.count); gl.drawArrays(gl.POINTS, 0, this.count); gl.disable(gl.BLEND);
    u = this.blur.u; gl.useProgram(this.blur.p); gl.uniform1i(u.tex, 0);
    pass(scene, q1, 1, 0); pass(q1, q2, 0, 1); pass(q2, q1, 1.6, 0); pass(q1, q2, 0, 1.6);
    pass(q2, e1, 1.8, 0); pass(e1, e2, 0, 1.8); pass(e2, e1, 3.2, 0); pass(e1, e2, 0, 3.2);
    at(null, this.size); u = this.finish.u; gl.useProgram(this.finish.p); bind(0, scene); bind(1, q2); bind(2, e2);
    gl.uniform1i(u.sharp, 0); gl.uniform1i(u.soft, 1); gl.uniform1i(u.wide, 2); gl.uniform3fv(u.uGround, this.ground);
    gl.uniform1f(u.uR, R);
    gl.uniform1f(u.uA, this.a);
    gl.uniform1f(u.uB, this.b);
    gl.uniform1f(u.uC, this.c);
    gl.uniform1f(u.uHeat, n.heat);
    gl.uniform1f(u.uDim, n.dim);
    gl.uniform1f(u.uLevel, this.lvl);
    gl.uniform1f(u.uRed, this.red);
    gl.uniform1f(u.uProgress, this.reached);
    gl.uniform1f(u.uRings, this.rings);
    gl.uniform1f(u.uBreath, breath);
    gl.drawArrays(gl.TRIANGLES, 0, 3);
  }
}
Core.EXTENT = EXTENT;
