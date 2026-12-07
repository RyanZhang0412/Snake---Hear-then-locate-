// Script of game.html.
import { Level, createWorld, addSnake, setTarget, setSpeed, setSpeedLevel, step, bodyPoints, unit } from "./snake3d.js";
import { findStarts } from "./multiplayer_rules.mjs";

const Q = new URLSearchParams(location.search);
// named maps: ?map=test (the original hall) or ?map=school (the scan of 2026-12-02); ?level=<dir> still works
const MAPS = { test: { dir: "levels/hall_0807/", name: "Test" }, school: { dir: "levels/scene_1202/", name: "School" } };
const MAP = MAPS[Q.get("map")] || (Q.get("level") ? null : MAPS.test);
const LEVEL_DIR = (Q.get("level") || MAP.dir).replace(/([^/])$/, "$1/");
if (MAP) {
  document.title = `Acoustic Snake ${MAP.name}`;
  document.querySelector("#topbar .title").textContent = `Acoustic Snake ${MAP.name}`;
}
const $ = id => document.getElementById(id);
const cv = $("cv"), gl = cv.getContext("webgl2", { antialias: true, alpha: true });

// ---------------- tiny mat4 ----------------
const M4 = {
  mul(a, b) { const o = new Float32Array(16);
    for (let c = 0; c < 4; c++) for (let r = 0; r < 4; r++) { let s = 0; for (let k = 0; k < 4; k++) s += a[k * 4 + r] * b[c * 4 + k]; o[c * 4 + r] = s; }
    return o; },
  persp(fov, asp, n, f) { const t = 1 / Math.tan(fov / 2), o = new Float32Array(16);
    o[0] = t / asp; o[5] = t; o[10] = (f + n) / (n - f); o[11] = -1; o[14] = 2 * f * n / (n - f); return o; },
  lookAt(e, c, u) {
    const sub = (a, b) => a.map((v, i) => v - b[i]), nrm = a => { const l = Math.hypot(...a); return a.map(v => v / l); };
    const cross = (a, b) => [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]];
    const dot = (a, b) => a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
    const z = nrm(sub(e, c)), x = nrm(cross(u, z)), y = cross(z, x);
    return new Float32Array([x[0], y[0], z[0], 0, x[1], y[1], z[1], 0, x[2], y[2], z[2], 0, -dot(x, e), -dot(y, e), -dot(z, e), 1]); },
  model(t, s, ry = 0) { const c = Math.cos(ry), n = Math.sin(ry);
    return new Float32Array([c * s[0], 0, -n * s[0], 0, 0, s[1], 0, 0, n * s[2], 0, c * s[2], 0, t[0], t[1], t[2], 1]); },
};
// game frame (x right, y forward, z up) -> GL (x right, y up, z towards the viewer)
const G = p => [p[0], p[2], -p[1]];

function prog(vs, fs, attribs) {
  const p = gl.createProgram();
  for (const [t, src] of [[gl.VERTEX_SHADER, vs], [gl.FRAGMENT_SHADER, fs]]) {
    const s = gl.createShader(t); gl.shaderSource(s, src); gl.compileShader(s);
    if (!gl.getShaderParameter(s, gl.COMPILE_STATUS)) throw new Error(gl.getShaderInfoLog(s));
    gl.attachShader(p, s);
  }
  attribs.forEach((a, i) => gl.bindAttribLocation(p, i, a));
  gl.linkProgram(p);
  if (!gl.getProgramParameter(p, gl.LINK_STATUS)) throw new Error(gl.getProgramInfoLog(p));
  const u = {}; const n = gl.getProgramParameter(p, gl.ACTIVE_UNIFORMS);
  for (let i = 0; i < n; i++) { const nm = gl.getActiveUniform(p, i).name.replace("[0]", ""); u[nm] = gl.getUniformLocation(p, nm); }
  return { p, u };
}
// Painted look: warm stone for the scan, depth fog towards the backdrop, dark rims on points, toon-banded meshes.
const FOG = "vec3(0.075, 0.07, 0.10)";
const PTS = prog(`#version 300 es
in vec3 aPos; in float aLab;
uniform mat4 uVP; uniform vec3 uEye; uniform float uTime, uPt, uVH; uniform float uEat[64]; uniform vec3 uCtr[64];
out vec3 vCol; out float vFog;
float hash(vec3 p) { return fract(sin(dot(p, vec3(12.9898, 78.233, 37.719))) * 43758.5453); }
void main() {
  int L = int(aLab + 0.5);
  vec3 p = vec3(aPos.x, aPos.z, -aPos.y);
  float size = uPt, h = aPos.z, n = hash(floor(aPos * 9.0));
  if (L == 0) {
    if (h < 0.06) { vCol = vec3(0.2); size = 0.0; }                                  // floor returns: hidden, the flagstones replace them
    else vCol = mix(vec3(0.30, 0.24, 0.22), vec3(0.72, 0.62, 0.48), clamp(h / 2.6, 0., 1.)) * (0.85 + 0.3 * n);   // stone walls
  } else {
    float pulse = 0.5 + 0.5 * sin(uTime * 3.0 + float(L));
    vCol = mix(vec3(0.95, 0.55, 0.12), vec3(1.0, 0.86, 0.42), pulse) * (0.9 + 0.2 * n);   // treasure gold
    float e = uEat[L];
    if (e >= 0.0) { float k = clamp((uTime - e) / 0.6, 0., 1.);
      p = mix(p, uCtr[L] + vec3(0., 1.2 * k, 0.), k * k * (3. - 2. * k)); vCol = mix(vCol, vec3(1.0, 0.95, 0.8), k); size *= 1.0 - k; }
  }
  vFog = smoothstep(9.0, 22.0, distance(p, uEye));
  gl_Position = size > 0.0 ? uVP * vec4(p, 1.) : vec4(2., 2., 2., 1.);
  gl_PointSize = clamp(size * uVH / gl_Position.w, 1.0, 12.0);
}`, `#version 300 es
precision mediump float; in vec3 vCol; in float vFog; out vec4 o;
void main() { vec2 d = gl_PointCoord - 0.5; float r = dot(d, d); if (r > 0.25) discard;
  vec3 c = vCol * mix(1.0, 0.55, smoothstep(0.10, 0.25, r));
  o = vec4(mix(c, ${FOG}, vFog * 0.85), 1.); }`, ["aPos", "aLab"]);
const MESH = prog(`#version 300 es
in vec3 aPos; in vec3 aNrm; uniform mat4 uVP, uM; out vec3 vN;
void main() { vN = mat3(uM) * aNrm; gl_Position = uVP * uM * vec4(aPos, 1.); }`, `#version 300 es
precision mediump float; in vec3 vN; uniform vec4 uCol; uniform float uLit; out vec4 o;
void main() {
  float l = 1.0;
  if (uLit > 0.5) { vec3 n = normalize(vN); float d = dot(n, normalize(vec3(0.45, 1.0, 0.55)));
    l = d > 0.55 ? 1.12 : d > 0.05 ? 0.82 : 0.55;                      // three flat bands, like a painted card
    l += 0.25 * pow(1.0 - abs(n.z), 6.0) * step(0.0, n.y); }        // thin warm rim on top edges
  o = vec4(uCol.rgb * l, uCol.a); }`, ["aPos", "aNrm"]);
// flagstone floor over the arena, drawn procedurally
const FLOOR = prog(`#version 300 es
in vec3 aPos; uniform mat4 uVP; out vec2 vXY; out vec3 vW;
void main() { vXY = aPos.xy; vW = vec3(aPos.x, 0.004, -aPos.y); gl_Position = uVP * vec4(vW, 1.); }`, `#version 300 es
precision mediump float; in vec2 vXY; in vec3 vW; uniform vec3 uEye; uniform float uHalf; out vec4 o;
float hash(vec2 p) { return fract(sin(dot(p, vec2(127.1, 311.7))) * 43758.5453); }
void main() {
  vec2 q = vXY / 0.8; float row = floor(q.y); q.x += 0.5 * mod(row, 2.0);    // staggered stones, 0.8 m
  vec2 cell = floor(q), f = fract(q);
  float edge = min(min(f.x, 1.0 - f.x), min(f.y, 1.0 - f.y)), n = hash(cell);
  vec3 stone = mix(vec3(0.17, 0.15, 0.15), vec3(0.25, 0.21, 0.19), n) * (0.92 + 0.12 * hash(floor(vXY * 14.0)));
  vec3 c = mix(vec3(0.07, 0.055, 0.05), stone, smoothstep(0.02, 0.06, edge));
  float rim = smoothstep(uHalf - 0.6, uHalf, max(abs(vXY.x), abs(vXY.y)));   // darker towards the arena border
  c *= 1.0 - 0.45 * rim;
  o = vec4(mix(c, ${FOG}, smoothstep(9.0, 22.0, distance(vW, uEye)) * 0.85), 1.); }`, ["aPos"]);

function vao(attribs, index) {
  const v = gl.createVertexArray(); gl.bindVertexArray(v);
  for (const [loc, data, size] of attribs) {
    const b = gl.createBuffer(); gl.bindBuffer(gl.ARRAY_BUFFER, b); gl.bufferData(gl.ARRAY_BUFFER, data, gl.STATIC_DRAW);
    gl.enableVertexAttribArray(loc); gl.vertexAttribPointer(loc, size, gl.FLOAT, false, 0, 0);
  }
  gl.bindVertexArray(null); return v;
}
const SPHERE = (() => {   // UV sphere, radius 1, as triangles
  const P = [], N = [], S = 16, R = 10;
  const pt = (i, j) => { const th = j / R * Math.PI, ph = i / S * 2 * Math.PI; return [Math.sin(th) * Math.cos(ph), Math.cos(th), Math.sin(th) * Math.sin(ph)]; };
  for (let j = 0; j < R; j++) for (let i = 0; i < S; i++) {
    const a = pt(i, j), b = pt(i + 1, j), c = pt(i + 1, j + 1), d = pt(i, j + 1);
    for (const q of [a, c, b, a, d, c]) { P.push(...q); N.push(...q); }
  }
  return { vao: vao([[0, new Float32Array(P), 3], [1, new Float32Array(N), 3]]), n: P.length / 3 };
})();
const CUBE = (() => {
  const P = [], N = [];
  for (const [ax, sg] of [[0, 1], [0, -1], [1, 1], [1, -1], [2, 1], [2, -1]]) {
    const u = (ax + 1) % 3, w = (ax + 2) % 3, q = [[-1, -1], [1, -1], [1, 1], [-1, -1], [1, 1], [-1, 1]];
    for (const [a, b] of (sg > 0 ? q : q.map(([a, b]) => [b, a]))) {
      const p = [0, 0, 0]; p[ax] = sg * .5; p[u] = a * .5; p[w] = b * .5; P.push(...p);
      const nn = [0, 0, 0]; nn[ax] = sg; N.push(...nn);
    }
  }
  return { vao: vao([[0, new Float32Array(P), 3], [1, new Float32Array(N), 3]]), n: 36 };
})();
const GEM = (() => {   // octahedron, flat-shaded
  const P = [], N = [], v = [[1, 0, 0], [-1, 0, 0], [0, 1.4, 0], [0, -1.4, 0], [0, 0, 1], [0, 0, -1]];
  const faces = [[0, 2, 4], [4, 2, 1], [1, 2, 5], [5, 2, 0], [4, 3, 0], [1, 3, 4], [5, 3, 1], [0, 3, 5]];
  for (const [a, b, c] of faces) {
    const A = v[a], B = v[b], C = v[c];
    const u = B.map((x, i) => x - A[i]), w = C.map((x, i) => x - A[i]);
    let n = [u[1] * w[2] - u[2] * w[1], u[2] * w[0] - u[0] * w[2], u[0] * w[1] - u[1] * w[0]];
    const l = Math.hypot(...n); n = n.map(x => x / l);
    if (n[0] * (A[0] + B[0] + C[0]) + n[1] * (A[1] + B[1] + C[1]) + n[2] * (A[2] + B[2] + C[2]) < 0) n = n.map(x => -x);
    for (const q of [A, B, C]) { P.push(...q); N.push(...n); }
  }
  return { vao: vao([[0, new Float32Array(P), 3], [1, new Float32Array(N), 3]]), n: P.length / 3 };
})();
let floorVao = null;
// outline = a bigger dark copy showing only its far side; which face is 'front' depends on how each mesh is wound
SPHERE.cull = gl.BACK; GEM.cull = gl.FRONT; CUBE.cull = gl.FRONT;


// ---------------- game setup ----------------
const cfg = { players: Q.get("players") === "2" ? 2 : 1, mp: Q.get("mp") === "coop" ? "coop" : "compete",
              input: ["camera", "audio", "keyboard"].includes(Q.get("input")) ? Q.get("input") : "camera" };
const COLORS = { p1: [0.2, 0.78, 0.45], p2: [0.35, 0.62, 1.0], team: [0.98, 0.72, 0.22] };
const NAMES = { p1: "Player 1", p2: "Player 2", team: "Team" };
// With microphones the keyword picks the snake, so the snakes are named after what to say (multiplayer_config.json)
const KEYWORDS = { p1: "snake", p2: "rocket" }, BOND_WORD = "snake";
function keywordNames() {
  const on = cfg.input === "audio";
  NAMES.p1 = on ? `"${KEYWORDS.p1.toUpperCase()}"` : "Player 1";
  NAMES.p2 = on ? `"${KEYWORDS.p2.toUpperCase()}"` : "Player 2";
  // spoken Bond: one snake, both say the same word; each voice pulls it towards whoever said it
  NAMES.team = on ? `"${BOND_WORD.toUpperCase()}" together` : "Team";
  return on;
}
async function loadKeywords() {
  try {
    const r = await fetch("/api/mp/state", { cache: "no-store" });
    const players = (await r.json()).players || [];
    for (const pl of players) if ((pl.id === "p1" || pl.id === "p2") && pl.keyword) KEYWORDS[pl.id] = pl.keyword;
    if (cfg.players === 1) KEYWORDS.p1 = "snake";      // solo always listens for "snake"
    if (ids.length && keywordNames()) buildHud();
  } catch {}
}
const css = c => `rgb(${c.map(x => Math.round(x * 255)).join(",")})`;
const VOICE_COLORS = [css(COLORS.p1), css(COLORS.p2), "#e87ba4", "#6250d6"];   // Bond voices 1-4 on the sphere
let level, world, ids = [], ptsVao, nPts, eatTime = new Float32Array(64).fill(-1), ctr = new Float32Array(64 * 3);
const GOAL_TIME = +(Q.get("time") || 180), PELLET_TIME = 3;
const bestKey = () => `acoustic-snake-best-${LEVEL_DIR}`;
const clock = t => `${Math.floor(t / 60)}:${String(Math.floor(t % 60)).padStart(2, "0")}`;
const stars = t => t <= GOAL_TIME * 0.5 ? 3 : t <= GOAL_TIME * 0.75 ? 2 : 1;
let goal = null, rings = [], flash = null, paused = true, menuOpen = true, lastT = performance.now(), pops = [], ctrl = {};

async function load() {
  const meta = await (await fetch(LEVEL_DIR + "level3d.json")).json();
  let vox = new Uint8Array(await (await fetch(LEVEL_DIR + "voxels.bin")).arrayBuffer());
  const buf = await (await fetch(LEVEL_DIR + meta.points.file)).arrayBuffer();
  // more headroom than the 2 m the level was exported with, so the snake doesn't keep bouncing off the ceiling;
  // walls that reach the old top keep going up, so the room stays closed
  const v0 = meta.voxel, want = Math.round(+(Q.get("height") || 3.5) / v0.size), extra = Math.max(0, want - v0.nz);
  if (extra) {
    const layer = v0.nx * v0.ny, tall = new Uint8Array(layer * (v0.nz + extra));
    tall.set(vox);
    const top = vox.subarray(layer * (v0.nz - 1));
    for (let k = v0.nz; k < v0.nz + extra; k++) for (let n = 0; n < layer; n++) if (top[n] === 1) tall[k * layer + n] = 1;
    vox = tall; v0.nz += extra; meta.arena.height = v0.nz * v0.size;
  }
  level = new Level(meta, vox);
  nPts = meta.points.n;
  const xyz = new Float32Array(buf, 0, nPts * 3), lab = new Uint8Array(buf, nPts * 12, nPts);
  ptsVao = vao([[0, xyz, 3], [1, Float32Array.from(lab), 1]]);
  for (const o of meta.objects) ctr.set(G(o.center), o.id * 3);
  { const hx = meta.arena.half_x, hy = meta.arena.half_y;
    floorVao = vao([[0, new Float32Array([-hx, -hy, 0, hx, -hy, 0, hx, hy, 0, -hx, -hy, 0, hx, hy, 0, -hx, hy, 0]), 3]]); }
  // each object's footprint on the floor (where flying over it eats it): centre + radius, for the gold floor ring
  const acc = {};
  for (let n = 0; n < level.foodXY.length; n++) {
    const v = level.foodXY[n]; if (v < 2) continue;
    const x = level.origin[0] + (n % level.nx + 0.5) * level.size, y = level.origin[1] + (Math.floor(n / level.nx) + 0.5) * level.size;
    (acc[v - 1] ||= []).push([x, y]);
  }
  rings = Object.entries(acc).map(([idx, pts]) => {
    const c = [0, 1].map(a => pts.reduce((t, p) => t + p[a], 0) / pts.length);
    return { idx: +idx, c, r: Math.max(...pts.map(p => Math.hypot(p[0] - c[0], p[1] - c[1]))) + level.size / 2 };
  });
}

function restart() {
  ids = cfg.players === 1 ? ["p1"] : cfg.mp === "coop" ? ["team"] : ["p1", "p2"];
  world = createWorld(level, { pellets: +(Q.get("pellets") ?? 25), seed: (Date.now() & 0xffff) || 1,
                               snakeCollision: ids.length > 1 ? "eat" : "ignore", wall: "bounce" });
  let starts = [level.meta.start];
  if (ids.length > 1) { try { starts = findStarts(level, ids.length); } catch { starts = ids.map(() => level.meta.start); } }
  ids.forEach((id, i) => addSnake(world, id, { start: starts[i % starts.length], dir: [0, 1, 0] }));
  if (cfg.input === "camera") ids.forEach(id => setSpeed(world, id, camSpeed()));
  if (cfg.input === "audio") ids.forEach(id => setSpeed(world, id, +($("aspeed")?.value || 0.7)));
  // audio mode: fly straight ahead from the start; a keyword only changes the heading
  if (cfg.input === "audio" && !menuOpen) ids.forEach(id => setTarget(world, id, world.snakes.get(id).dir));
  ctrl = {}; eatTime.fill(-1); pops = []; paused = menuOpen;
  // solo goal: eat every reachable treasure before the clock runs out; each pellet adds time
  goal = cfg.players === 1 ? { limit: GOAL_TIME, left: GOAL_TIME, used: 0, timeout: false, best: +localStorage.getItem(bestKey()) || null, saved: false } : null;
  $("timeplate").classList.toggle("hidden", !goal);
  buildHud();
  if (cfg.input === "audio") loadKeywords();
}
window.game = { get world() { return world; }, cfg, drive: (...a) => drive(...a) };   // for debugging / automated tests

// One entry point for every input: player p1/p2 wants game-frame direction v (and optionally a loudness level 0..1).
// Co-op: both players steer the one shared snake; their latest directions are summed (weighted by loudness for audio).
function drive(pid, v, lvl = null) {
  if (!world || paused || !v) return;
  if (ids[0] === "team") {
    const u = unit(v); if (!u) return;
    ctrl[pid] = { v: u, w: lvl ?? 1, t: performance.now() };
    const live = Object.values(ctrl).filter(c => performance.now() - c.t < 1500);
    const sum = live.reduce((a, c) => a.map((x, i) => x + c.w * c.v[i]), [0, 0, 0]);
    if (Math.hypot(...sum) > 0.15 * Math.max(1, live.length)) setTarget(world, "team", sum);
    if (lvl !== null) setSpeedLevel(world, "team", live.reduce((a, c) => a + c.w, 0) / live.length);
  } else if (world.snakes.has(pid)) {
    setTarget(world, pid, v);
    if (lvl !== null) setSpeedLevel(world, pid, lvl);
  }
}

// ---------------- input: camera ----------------
// Player frame of the hand tracker: x right, y up, z towards the screen -> game: x right, y forward, z up.
const playerToGame = v => [v[0], v[2], v[1]];
let cam = null, ws = null, keysDown = new Set();
const camSpeed = () => +($("cspeed")?.value || 0.7);

async function startCamera() {
  $("cam").style.display = "block";
  try {
    const [{ createHandLandmarker, openCamera, BONES }, { handDirections, OneEuro3 }] =
      await Promise.all([import("./hand_tracker.js"), import("./hand_direction.js")]);
    const hands = await createHandLandmarker(cfg.players);
    const video = $("camvid"), { stream, label } = await openCamera({ cameraLabel: Q.get("camera") || undefined });
    video.srcObject = stream; video.muted = true; await video.play();
    const filt = { p1: new OneEuro3(1.5, 0.05), p2: new OneEuro3(1.5, 0.05) }, ccv = $("camcv"), g = ccv.getContext("2d");
    let running = true, lastVT = -1;
    cam = { stop() { running = false; stream.getTracks().forEach(t => t.stop()); hands.close(); } };
    const loop = () => {
      if (!running) return;
      if (video.readyState >= 2 && video.currentTime !== lastVT) {
        lastVT = video.currentTime;
        const now = performance.now(), res = hands.detectForVideo(video, now);
        g.save(); g.translate(ccv.width, 0); g.scale(-1, 1); g.drawImage(video, 0, 0, ccv.width, ccv.height);
        // who is who: two players stand side by side; the hand on the left of the (mirrored) picture is player 1
        const seen = res.worldLandmarks.map((w, i) => ({ i, mx: 1 - res.landmarks[i][0].x })).sort((a, b) => a.mx - b.mx);
        if (cfg.players === 1) seen.splice(1);
        seen.forEach((h, k) => { h.pid = cfg.players === 1 ? "p1" : seen.length === 2 ? (k ? "p2" : "p1") : (h.mx < 0.5 ? "p1" : "p2"); });
        const lines = [label];
        for (const h of seen) {
          const lm = res.landmarks[h.i];
          g.strokeStyle = css(COLORS[h.pid]); g.lineWidth = 4;
          for (const [a, b] of BONES) { g.beginPath(); g.moveTo(lm[a].x * ccv.width, lm[a].y * ccv.height); g.lineTo(lm[b].x * ccv.width, lm[b].y * ccv.height); g.stroke(); }
          const d = handDirections(res.worldLandmarks[h.i], res.handedness[h.i]?.[0]?.categoryName);
          if (d.extension > 1.25) {               // index finger extended: steer
            const v = filt[h.pid].filter(d.index, now), bias = +($("cbias")?.value || 0);
            drive(h.pid, playerToGame([v[0], v[1], v[2] - bias]));
            lines.push(`${NAMES[h.pid]}: right ${v[0].toFixed(2)} up ${v[1].toFixed(2)} screen ${v[2].toFixed(2)}`);
          } else lines.push(`${NAMES[h.pid]}: hand seen, point with the index finger`);
        }
        g.restore();
        if (cfg.players === 2) {                  // the split line and labels, in screen coordinates
          g.strokeStyle = "rgba(255,255,255,.35)"; g.setLineDash([8, 8]); g.lineWidth = 2;
          g.beginPath(); g.moveTo(ccv.width / 2, 0); g.lineTo(ccv.width / 2, ccv.height); g.stroke(); g.setLineDash([]);
          g.font = "bold 22px system-ui"; g.fillStyle = css(COLORS.p1); g.fillText("P1", 12, 30);
          g.fillStyle = css(COLORS.p2); g.fillText("P2", ccv.width - 46, 30);
        }
        if (!seen.length) lines.push("no hand");
        if ($("camstat")) $("camstat").textContent = lines.join("\n");
      }
      requestAnimationFrame(loop);
    };
    loop();
  } catch (e) { if ($("camstat")) $("camstat").textContent = "camera failed: " + e.message; console.error(e); }
}

// ---------------- live localization panel (audio mode) ----------------
// Shows what the Jetson actually hears, with the Jetson page's own sphere (../sphere.js, served by app.py).
// Azimuth is the array convention: 0° = USB-C side = front of the game, clockwise from above.
let audSphere = null, audKey = { az: null, el: null, t: 0 };
function audPanel(on) {
  $("audpanel").style.display = on ? "block" : "none";
  if (!on || audSphere) return;
  const make = () => {
    audSphere = new DirectionSphere($("audsphere"));
    // face the 0° (USB-C) side towards the person at the screen: 0° at the bottom centre, on the near side
    audSphere.reset = function () { this.yaw = 0; this.tilt = .38; this.draw(); };
    audSphere.reset();
    $("audsphere").ondblclick = () => audSphere.reset();
  };
  if (typeof DirectionSphere !== "undefined") return make();
  // the Jetson page's own renderer (served by app.py next to snake3d/), loaded on demand
  const sc = document.createElement("script");
  sc.src = "../sphere.js";
  sc.onload = make;
  sc.onerror = () => { $("akw").textContent = "sphere.js not found (open the game from the Jetson)"; };
  document.head.appendChild(sc);
}
function audSource(text, cls) { $("asrc").textContent = text; $("asrc").className = "asrc " + (cls || ""); }
const fmtAz = a => a === null ? "—" : `${Math.round(a) % 360}°`;
const fmtEl = e => e === null ? "—" : `${e > 0 ? "+" : e < 0 ? "−" : ""}${Math.abs(Math.round(e))}°`;
let audKwMs = null, audFlash = null, audLive = null, audConfirmed = {}, audBondMarks = [];
const CONFIRMED_GREEN = "#2f8a4c", LIVE_GREY = "#a99a88";
const LIVE_STATUS = { tracking: ["LISTENING", "uncertain"], active: ["LISTENING", "uncertain"], uncertain: ["LISTENING", "uncertain"],
                      quiet: ["QUIET", ""], learning: ["LEARNING", ""] };
const SAME_SOUND = Math.cos(20 * Math.PI / 180);       // closer than this: the same sound, draw one circle
function sameSound(a, b) {
  const v = d => { const az = d.azimuth * Math.PI / 180, el = (d.elevation ?? 0) * Math.PI / 180;
                   return [Math.cos(el) * Math.cos(az), Math.cos(el) * Math.sin(az), Math.sin(el)]; };
  const p = v(a), q = v(b); return p[0] * q[0] + p[1] * q[1] + p[2] * q[2] >= SAME_SOUND;
}
let bondSwitched = false;
function audPipeline(name, available, status) {
  // spoken Bond needs the C++ two-talker separation: switch once when the game starts in that mode
  if (cfg.players === 2 && cfg.mp === "coop" && cfg.input === "audio" && name === "python" && available && !bondSwitched) {
    bondSwitched = true; setPipeline("cpp");
  }
  $("pp-python").classList.toggle("on", name === "python"); $("pp-cpp").classList.toggle("on", name === "cpp");
  if (available === false) $("pp-cpp").disabled = true;
  if (status && /switching|stopped|restart/i.test(status)) $("alat").textContent = status;
}
function audLatency(msg) {
  const L = msg.latency; if (!L) return;
  if (Number.isFinite(L.keyword_ms) && msg.event) audKwMs = L.keyword_ms;
  const f = v => Number.isFinite(v) ? `${Math.round(v)} ms` : "—";
  $("alat").textContent = `${msg.pipeline === "cpp" ? "C++" : "Python"}: proc ${f(L.proc_ms)} · audio→out ${f(L.age_ms)} · hop ${f(L.hop_ms)}` +
    (audKwMs !== null ? ` · keyword ${f(audKwMs)}` : "");
}
function setPipeline(name) {
  if (!ws || ws.readyState !== 1) return;
  $("alat").textContent = `switching to ${name === "cpp" ? "C++" : "Python"}… (a few seconds)`;
  ws.send(JSON.stringify({ type: "set_pipeline", pipeline: name }));
}
$("pp-python").onclick = () => setPipeline("python");
$("pp-cpp").onclick = () => setPipeline("cpp");
// noise reduction and mic sensitivity; the buttons light up from the server's status, not on click
const wsSend = m => { if (ws && ws.readyState === 1) ws.send(JSON.stringify(m)); };
$("adn-on").onclick = () => wsSend({ type: "set_audio", denoise: true });
$("adn-off").onclick = () => wsSend({ type: "set_audio", denoise: false });
document.querySelectorAll("#audpanel [data-sens]").forEach(b => b.onclick = () => wsSend({ type: "set_mic_sensitivity", level: +b.dataset.sens }));
function audMicSettings(msg) {
  if (typeof msg.denoise === "boolean") { $("adn-on").classList.toggle("on", msg.denoise); $("adn-off").classList.toggle("on", !msg.denoise); }
  if (Number.isInteger(msg.mic_sensitivity)) document.querySelectorAll("#audpanel [data-sens]").forEach(b => b.classList.toggle("on", +b.dataset.sens === msg.mic_sensitivity));
}
$("pp-restart").onclick = () => {
  if (!ws || ws.readyState !== 1) return;
  $("alat").textContent = "restarting the microphones… (a few seconds)";
  ws.send(JSON.stringify({ type: "restart_mic" }));
};
// Vertical calibration: the boards' relative delay is measured with the source at the middle plane between them
// (vertically matched mics are equidistant there). Without it the elevation is unreliable.
let audCalAsked = -Infinity;
function audCalibration(state, votes, offset, undo) {
  const st = $("acalst"), btn = $("acalbtn");
  btn.disabled = state === "sampling";
  // a fresh calibration can be undone for a minute (e.g. it was done without a source at board height)
  const recent = performance.now() - audCalAsked < 60000;
  $("acalundo").classList.toggle("hidden", !(state === "calibrated" && Number.isFinite(undo) && recent));
  $("acal").textContent = state === "calibrated" ? "calibrated" : state === "sampling" ? "calibrating…" : "not calibrated";
  if (state === "sampling") { st.className = "busy"; st.textContent = `hold a steady sound at board height… ${votes ?? 0} votes`; }
  else if (state === "calibrated") {
    const off = Number.isFinite(offset) ? ` (offset ${offset.toFixed(2)}` + (Number.isFinite(undo) && recent ? `, was ${undo.toFixed(2)})` : ")") : "";
    st.className = "ok"; st.textContent = (recent ? "done" : "vertical angle calibrated") + off;
  }
  else if (state === "retry") { st.className = "bad"; st.textContent = "failed: use a steadier sound level with the boards"; }
  else { st.className = ""; st.textContent = "vertical angle not calibrated"; }
}
$("acalbtn").onclick = () => {
  if (!ws || ws.readyState !== 1) { $("acalst").textContent = "not connected to the Jetson"; return; }
  audCalAsked = performance.now();
  ws.send(JSON.stringify({ type: "calibrate" }));
};
$("acalundo").onclick = () => { if (ws && ws.readyState === 1) ws.send(JSON.stringify({ type: "calibrate_undo" })); audCalAsked = -Infinity; };
$("asep").onchange = () => { if (ws && ws.readyState === 1) ws.send(JSON.stringify({ type: "set_multi_source", enabled: $("asep").checked })); };
let audBeams = { list: [], t: 0 };
// Bond registration: each player says the word alone once, then separation aims at the registered directions
let bondReg = {}, bondNote = null;
document.querySelectorAll("#abondrow button[data-slot]").forEach(btn => btn.onclick = () => {
  if (!ws || ws.readyState !== 1) return;
  bondNote = null; ws.send(JSON.stringify({ type: "bond_register", slot: +btn.dataset.slot }));
});
$("abondclr").onclick = () => { if (ws && ws.readyState === 1) { bondNote = null; ws.send(JSON.stringify({ type: "bond_clear" })); } };
function bondPanel(msg) {
  const on = cfg.players === 2 && cfg.mp === "coop" && cfg.input === "audio";
  $("abondrow").classList.toggle("hidden", !on); $("abondst").classList.toggle("hidden", !on);
  if (!on) return;
  if (msg.event === "bond_register") bondNote = msg.error ? `P${msg.slot + 1}: ${msg.error}` : null;
  const b = msg.bond; if (!b) return;
  bondReg = b.registered || {};
  document.querySelectorAll("#abondrow button[data-slot]").forEach(btn => {
    const id = "p" + (+btn.dataset.slot + 1);
    btn.classList.toggle("on", !!bondReg[id]); btn.disabled = !!b.registering && b.registering !== id;
  });
  const list = Object.entries(bondReg).map(([id, d]) => `${id.toUpperCase()} ${fmtAz(d.azimuth)}`).join(" · ");
  $("abondst").textContent = b.registering ? `${b.registering.toUpperCase()}: say "${BOND_WORD}" alone now, everyone else quiet`
    : bondNote || (list ? `${list}: listening only there` : `nobody registered: free search, 2 voices at a time`);
}
function audPanelUpdate(msg) {
  const now = performance.now();
  if (msg.type === "status") {
    if (msg.calibration) audCalibration(msg.calibration, null, msg.offset_samples);
    else $("acal").textContent = msg.calibrated ? "calibrated" : "not calibrated";
    if (msg.started === false && performance.now() - audCalAsked < 3000) {
      $("acalst").className = "bad"; $("acalst").textContent = "can't start: both boards must be online and the room learned (wait a few s)";
    }
    if (msg.pipeline) audPipeline(msg.pipeline, msg.native_available, msg.status);
    audMicSettings(msg);
    if (typeof msg.multi_source === "boolean") $("asep").checked = msg.multi_source;
    return;
  }
  if (msg.type === "error") { $("alat").textContent = `error: ${msg.error}`; if ($("abondst")) $("abondst").textContent = msg.error; return; }
  try { bondPanel(msg); } catch (err) { console.warn("bond", err); }
  if (msg.pipeline) { audPipeline(msg.pipeline); audLatency(msg); }
  if (msg.calibration) audCalibration(msg.calibration, msg.calibration_votes, msg.offset_samples, msg.undo_offset);
  const az = Number.isFinite(msg.azimuth_cw_deg) ? msg.azimuth_cw_deg : null;
  const el = Number.isFinite(msg.elevation_deg) ? msg.elevation_deg : null;
  // Sphere and readouts follow one rule (legend under the sphere):
  //   grey  = where sound is right now: the live estimate, or each separated talker in Duel/Bond. It may jump.
  //   green = confirmed by a keyword, i.e. where the snake was sent. It only changes on the next keyword
  //           (Duel: one per player, with the number). The tracker's "tracking" is NOT confirmed: any sound locks it
  //           for a few hundred ms, so it stays grey.
  //   Bond  = the voices of the last command (1, 2 in their player colours) and their combined direction Σ in gold.
  // The azimuth/elevation readout shows the confirmed direction only.
  const bond = cfg.players === 2 && cfg.mp === "coop";
  if (!msg.event) {
    const top = (msg.candidates || []).find(c => Number.isFinite(c.azimuth_cw_deg));
    audLive = az !== null ? { azimuth: az, elevation: el ?? 0, t: now }
            : top && msg.source !== "quiet" ? { azimuth: top.azimuth_cw_deg, elevation: top.elevation_deg ?? 0, t: now } : null;
    $("alive").textContent = `live sound: ${audLive ? `${fmtAz(audLive.azimuth)} ${fmtEl(audLive.elevation)}` : "—"}`;
  }
  const steered = msg.event && msg.event !== "bond_register" && !msg.cancelled && az !== null;
  if (steered) {
    audKey = { az, el, t: now };
    audFlash = { label: msg.event === "coop_word" ? "BOND" : "KEYWORD", cls: "tracking", until: now + 2500 };
  }
  if (steered && (msg.event === "speech" || msg.event === "keyword")) {
    const pl = msg.event === "keyword" ? msg.player || 1 : 1;
    // Duel: each player's confirmed direction in that player's own colour (P1 green, P2 blue, as their snakes)
    const color = cfg.players === 2 ? css(COLORS["p" + pl] || COLORS.p1) : CONFIRMED_GREEN;
    audConfirmed["p" + pl] = { azimuth: az, elevation: el ?? 0, number: cfg.players === 2 ? String(pl) : "", color, ray: 3 };
    $("akw").textContent = msg.event === "keyword" ? `P${pl} said "${msg.keyword}" at ${fmtAz(az)}` : `heard "Snake" at ${fmtAz(az)}`;
  }
  if (msg.event === "coop_word") {
    // spoken Bond: each voice in its own colour, and the combined direction in the Bond snake's gold with a ray
    const list = (msg.contributors || []).map((c, i) => ({ azimuth: c.azimuth, elevation: c.elevation, number: String(i + 1),
                                                            color: VOICE_COLORS[i % VOICE_COLORS.length], ray: 2 }));
    // with a single voice the combined direction IS that voice: a Σ on top would hide its mark, so draw only the voice
    if (!msg.cancelled && az !== null && list.length > 1) list.push({ azimuth: az, elevation: el ?? 0, number: "Σ", color: css(COLORS.team), ray: true });
    if (list.length === 1) list[0].ray = 3;
    audBondMarks = list;
    if (msg.cancelled) audFlash = { label: "CANCELLED", cls: "uncertain", until: now + 2500 };
    const who = (msg.contributors || []).map(c => `"${c.keyword}" ${fmtAz(c.azimuth)} ${Math.round(c.share * 100)}%`).join(" + ");
    $("akw").textContent = msg.cancelled ? `${who}: cancelled, keep going`
      : (msg.contributors || []).length === 1 ? `one voice: ${who} → ${fmtAz(az)}` : `${who} → ${fmtAz(az)}`;
  }
  if (msg.event === "bond_register")
    audFlash = msg.error ? { label: "TOO CLOSE", cls: "uncertain", until: now + 2500 } : { label: "REGISTERED", cls: "tracking", until: now + 2500 };
  // separated talkers (C++ Duel / Bond): grey, they are live too
  if (Array.isArray(msg.beams)) audBeams = { list: msg.beams.filter(b => b.on), t: now };
  if (now - audBeams.t > 1500) audBeams.list = [];
  $("abeams").textContent = audBeams.list.length ? `talkers: ${audBeams.list.map(b => fmtAz(b.azimuth)).join(" · ")}` : "";
  const confirmed = bond ? audBondMarks : Object.values(audConfirmed);
  const live = audBeams.list.length ? audBeams.list.filter(b => !b.registered)
             : audLive && now - audLive.t < 600 ? [audLive] : [];
  const greys = live.filter(c => !confirmed.some(g => sameSound(g, c)))      // same sound as a confirmed mark: one circle
                    .map(c => ({ azimuth: c.azimuth, elevation: c.elevation ?? 0, number: "", color: LIVE_GREY, ray: 2 }));
  const registered = bond ? Object.entries(bondReg).map(([id, d]) => ({ azimuth: d.azimuth, elevation: d.elevation, number: id.slice(1), color: "#8c7b6b" })) : [];
  audSphere?.setDirection({ azimuth: null, elevation: null }, greys.concat(registered, confirmed));
  $("aaz").textContent = fmtAz(audKey.az); $("ael").textContent = fmtEl(audKey.el);
  // status pill: green only right after a confirmed direction; amber = sound but nothing confirmed; grey = quiet
  if (audFlash && now < audFlash.until) audSource(audFlash.label, audFlash.cls);
  else if (!msg.event) { const [label, cls] = LIVE_STATUS[msg.source] || ["—", ""]; audSource(label, cls); }
  const pos = db => Math.max(0, Math.min(100, (db + 90) / 70 * 100));   // -90 .. -20 dBFS across the bar
  if (Number.isFinite(msg.level_dbfs)) { $("alev").style.width = pos(msg.level_dbfs) + "%"; $("adb").textContent = `${msg.level_dbfs.toFixed(0)} dBFS`; }
  if (Number.isFinite(msg.noise_floor_dbfs)) $("anoise").style.left = pos(msg.noise_floor_dbfs) + "%";
}

// ---------------- input: audio (AUDIO_API.md; two players add "player": 1 | 2) ----------------
function audioInput(msg) {
  if (typeof msg === "string") msg = JSON.parse(msg);
  try { audPanelUpdate(msg); } catch (err) { console.warn("panel", err); }
  if (msg.type === "status" || msg.type === "error") {
    if (msg.type === "status" && msg.keywords && cfg.players === 2) {
      for (const k of ["p1", "p2"]) if (msg.keywords[k]) KEYWORDS[k] = msg.keywords[k];
      if (ids.length && keywordNames()) buildHud();
    }
    if ($("audstat")) $("audstat").textContent = msg.type === "error"
      ? `error: ${msg.error}`
      : `mode: ${msg.mode} | cal: ${msg.calibrated ? "ok" : "uncal"}`;
    return;
  }
  let v = null;
  if (Array.isArray(msg.dir)) v = msg.dir;
  else if (Number.isFinite(msg.azimuth_cw_deg)) {   // Hear-then-Locate convention: 0 = front, clockwise seen from above
    const az = msg.azimuth_cw_deg * Math.PI / 180, el = (msg.elevation_deg || 0) * Math.PI / 180;
    v = [Math.cos(el) * Math.sin(az), Math.cos(el) * Math.cos(az), Math.sin(el)];
  } else if (Number.isFinite(msg.azimuth_deg)) {
    const az = msg.azimuth_deg * Math.PI / 180, el = (msg.elevation_deg || 0) * Math.PI / 180;
    v = [Math.cos(el) * Math.cos(az), Math.cos(el) * Math.sin(az), Math.sin(el)];   // 0 deg = right, 90 = forward
  }
  // The array sits with its USB-C side (0°) facing the players, while the game's 0° points into the screen:
  // turn the direction half a circle about the vertical axis (left/right and front/back swap, height stays).
  if (v && ($("usbfacing")?.checked ?? Q.get("usb") !== "screen")) v = [-v[0], -v[1], v[2]];
  const pid = cfg.players === 2 && String(msg.player ?? 1).replace("p", "") === "2" ? "p2" : "p1";
  // Steer only on recognized events: "Snake" (solo), a player's keyword (duel) or the spoken Bond resultant
  // (coop_word, already the loudness-weighted sum of every voice in the last second; cancelled ones carry no dir).
  // Continuous frames track any sound in the room; they steer only with "follow any sound" ticked (debugging).
  const followAny = $("anysound")?.checked;
  if (msg.event || followAny) drive(pid, v, followAny && !msg.event && Number.isFinite(msg.level) ? msg.level : null);
  if (Number.isFinite(msg.speed)) for (const id of ids) if (id === pid || id === "team") setSpeed(world, id, msg.speed);
  if ($("audstat")) $("audstat").textContent = `${ws && ws.readyState === 1 ? "connected" : "local"}\nlast: ${JSON.stringify(msg).slice(0, 90)}`;
}
window.audioInput = audioInput;
function connectAudio(url) {
  if (ws) ws.close();
  ws = new WebSocket(url);
  ws.onopen = () => {
    if ($("audstat")) $("audstat").textContent = "connected to " + url;
    try { ws.send(JSON.stringify({ type: "set_mode", players: cfg.players, mp: cfg.mp })); } catch {}
  };
  ws.onmessage = e => { try { audioInput(e.data); } catch (err) { console.warn("bad audio message", e.data); } };
  ws.onclose = () => { if ($("audstat")) $("audstat").textContent = "disconnected"; audSource("OFFLINE", "offline"); };
  ws.onerror = () => { if ($("audstat")) $("audstat").textContent = "cannot connect to " + url; audSource("OFFLINE", "offline"); };
}

// ---------------- input: keyboard ----------------
const F = [0, 1, 0], B = [0, -1, 0], Lf = [-1, 0, 0], R = [1, 0, 0], U = [0, 0, 1], D = [0, 0, -1];
const KEYS = { p1: { KeyW: F, KeyS: B, KeyA: Lf, KeyD: R, KeyE: U, KeyQ: D },
               p2: { ArrowUp: F, ArrowDown: B, ArrowLeft: Lf, ArrowRight: R, ShiftRight: U, Slash: U, ControlRight: D, Period: D } };
function keyTargets() {
  if (cfg.input !== "keyboard") return;
  for (const pid of ["p1", "p2"]) {
    const map = cfg.players === 1 ? { ...KEYS.p1, ...KEYS.p2 } : KEYS[pid];
    if (cfg.players === 1 && pid === "p2") continue;
    let v = [0, 0, 0], any = false;
    for (const k of keysDown) if (map[k]) { v = v.map((x, i) => x + map[k][i]); any = true; }
    if (any && Math.hypot(...v) > 0) drive(pid, v);
  }
}

// ---------------- mode switching + menu ----------------
const HOW = {
  camera: n => n === 1 ? "Point with your index finger. At the screen flies into the room, up climbs."
    : "Stand side by side. Left of the camera is P1 (green), right is P2 (blue). One finger each.",
  audio: n => n === 1 ? "The mic array gives the direction, loudness gives the speed."
    : "The mic array tags each sound with a player. Loudness is speed.",
  keyboard: n => n === 1 ? "Arrows or WASD to move. E climbs, Q dives. + and - for speed."
    : "P1: WASD, E climbs, Q dives.   P2: arrows, right Shift climbs, right Ctrl dives.",
};
const MP = { compete: "Duel: bite the other snake and its tail is yours. Head to head, the longer snake swallows the shorter.",
             coop: "Bond: one snake goes where both of you point. Point opposite ways and it stalls." };
function menuSync() {
  document.querySelectorAll("#menu .opts").forEach(row => row.querySelectorAll("button").forEach(b =>
    b.classList.toggle("on", String(cfg[row.dataset.key]) === b.dataset.v)));
  $("q-mp").style.display = document.querySelector('[data-key="mp"]').style.display = cfg.players === 1 ? "none" : "";
  $("resume").classList.toggle("hidden", !canResume());
  $("go").textContent = canResume() ? "NEW GAME" : "EMBARK";
  $("how").textContent = (cfg.players === 2 ? MP[cfg.mp] + "  " : `Goal: eat all ${level?.foodTotal ?? ""} treasures in ${clock(GOAL_TIME)}. Pellets add ${PELLET_TIME} s. Faster clears earn more stars.  `) + HOW[cfg.input](cfg.players);
}
document.querySelectorAll("#menu .opts").forEach(row => row.querySelectorAll("button").forEach(b => b.onclick = () => {
  cfg[row.dataset.key] = row.dataset.key === "players" ? +b.dataset.v : b.dataset.v; menuSync();
}));
let playing = null;   // settings of the run in progress (JSON), so the menu can offer RESUME
const canResume = () => playing === JSON.stringify(cfg) && world && !world.over;
function showMenu(on) {
  menuOpen = on; $("menu").style.display = on ? "flex" : "none";
  if (on) { paused = true; menuSync(); }
}
function resumeGame() { showMenu(false); paused = false; }
function stopInputs() {
  if (cam) { cam.stop(); cam = null; } $("cam").style.display = "none"; audPanel(false);
  if (ws) { ws.close(); ws = null; }
  keysDown.clear();
}
function settingsUI() {
  const box = $("settings"), mode = `${cfg.players === 1 ? "Solo" : cfg.mp === "coop" ? "Bond" : "Duel"} · ${{ camera: "Camera", audio: "Microphones", keyboard: "Keyboard" }[cfg.input]}`;
  if (cfg.input === "camera") box.innerHTML = `<div class="h">${mode}</div><br>
    speed <input type="range" id="cspeed" min="0.2" max="1.6" step="0.1" value="0.7"> <span id="vcspeed">0.7</span> m/s<br>
    depth bias <input type="range" id="cbias" min="-0.4" max="0.6" step="0.05" value="${Q.get("bias") || 0}"> <span id="vcbias">${Q.get("bias") || 0}</span>
    <span title="A single camera reads a finger as pointing a bit towards the screen. If the snake drifts forward while you point sideways, raise this.">(?)</span>
    <div class="mono" id="camstat">starting camera...</div>`;
  else if (cfg.input === "audio") box.innerHTML = `<div class="h">${mode}</div><br>
    <input type="text" id="wsurl" value="${Q.get("audio") || `ws://${location.hostname || "localhost"}:8765`}"> <button id="wsgo">connect</button><br>
    ${cfg.players === 1 ? 'Say <b>"Snake"</b> from where you want the snake to go.' : cfg.mp === "coop" ? `Both say <b>"${BOND_WORD}"</b> at the same time from where you stand. The snake goes between you, towards the louder voice; opposite voices cancel. Runs on the C++ pipeline.` : `Say <b>"${KEYWORDS.p1}"</b> or <b>"${KEYWORDS.p2}"</b> (shown above each score) from where you want your snake to go.`}<br>
    speed <input type="range" id="aspeed" min="0.2" max="1.6" step="0.1" value="0.7"> <span id="vaspeed">0.7</span> m/s<br>
    <label><input type="checkbox" id="anysound"> follow any sound (debug)</label><br>
    <label><input type="checkbox" id="usbfacing" ${Q.get("usb") === "screen" ? "" : "checked"}> array USB-C side faces the players</label>
    <div class="mono" id="audstat">not connected</div>`;
  else box.innerHTML = `<div class="h">${mode}</div><br>${HOW.keyboard(cfg.players)}`;
  if (cfg.input === "camera") {
    $("cspeed").oninput = () => { $("vcspeed").textContent = $("cspeed").value; ids.forEach(id => setSpeed(world, id, camSpeed())); };
    $("cbias").oninput = () => { $("vcbias").textContent = $("cbias").value; };
  }
  if (cfg.input === "audio") {
    $("wsgo").onclick = () => connectAudio($("wsurl").value);
    $("aspeed").oninput = () => { $("vaspeed").textContent = $("aspeed").value; ids.forEach(id => setSpeed(world, id, +$("aspeed").value)); };
  }
  $("help").textContent = "Fly over a glowing object to eat it (+5). Cyan pellets +1. Walls bounce you back. " +
    (ids.length === 2 ? "Bite the other snake to take its tail. " : `Eat all treasures before the clock hits 0; pellets add ${PELLET_TIME} s. `) + "Space pause.";
}
function startGame() {
  stopInputs(); showMenu(false); settingsUI(); restart();
  playing = JSON.stringify(cfg); document.body.classList.add("side"); paused = false;
  if (cfg.input === "camera") startCamera();
  if (cfg.input === "audio") { audPanel(true); connectAudio($("wsurl").value); }
  const u = new URL(location); u.searchParams.set("players", cfg.players); u.searchParams.set("mp", cfg.mp); u.searchParams.set("input", cfg.input);
  history.replaceState(null, "", u);
}
$("go").onclick = startGame;
$("resume").onclick = resumeGame;
$("btn-menu").onclick = () => menuOpen && canResume() ? resumeGame() : showMenu(!menuOpen);
$("btn-restart").onclick = () => { restart(); paused = menuOpen; };

addEventListener("keydown", e => {
  if (e.target.tagName === "INPUT") return;
  if (e.code === "KeyM" || e.code === "Escape") { if (menuOpen && canResume()) resumeGame(); else if (!menuOpen) showMenu(true); return; }
  if (menuOpen) { if (e.code === "Enter") canResume() ? resumeGame() : startGame(); return; }
  if (e.code === "KeyR") { restart(); paused = false; }
  else if (e.code === "Space") { paused = !paused; e.preventDefault(); }
  else if (cfg.input === "keyboard" && ["Equal", "NumpadAdd", "Minus", "NumpadSubtract"].includes(e.code)) {
    const d = e.code.includes("Add") || e.code === "Equal" ? 0.1 : -0.1;
    ids.forEach(id => setSpeed(world, id, world.snakes.get(id).speed + d));
  } else if (KEYS.p1[e.code] || KEYS.p2[e.code]) { keysDown.add(e.code); keyTargets(); e.preventDefault(); }
});
addEventListener("keyup", e => { keysDown.delete(e.code); });

// ---------------- HUD ----------------
function buildHud() {
  const say = keywordNames();
  $("players").innerHTML = ids.map(id => `<div class="plate" id="hud-${id}"><span class="gem" data-color="${css(COLORS[id])}"></span>` +
    (say ? `say <span class="kw">${NAMES[id]}</span>` : NAMES[id]) +
    ` <b id="sc-${id}">${world?.snakes.get(id)?.score ?? 0}</b><span class="sp" id="sp-${id}"></span></div>`).join("");
  // inline style attributes are blocked by the server's CSP; setting the property from script is allowed
  document.querySelectorAll("#players .gem").forEach(g => { g.style.background = g.dataset.color; });
}
function hud() {
  for (const id of ids) {
    const s = world.snakes.get(id);
    $("sc-" + id).textContent = s.score;
    $("sp-" + id).textContent = s.alive ? `${s.length.toFixed(1)} m` : "eaten";
    $("hud-" + id).className = "plate" + (s.alive ? "" : " dead");
  }
  $("left").textContent = `${level.foodTotal - world.foodLeft} / ${level.foodTotal}`;
  if (goal) { $("clock").textContent = clock(Math.max(0, goal.left)); $("timeplate").className = "plate" + (goal.left < 30 ? " low" : ""); }
}

// ---------------- loop + draw ----------------
function frame(now) {
  let dt = Math.min(0.25, (now - lastT) / 1000); lastT = now;   // real time, even at a low frame rate
  if (world && !paused && goal && !world.over && world.snakes.get("p1").started) {
    goal.left -= dt; goal.used += dt;
    if (goal.left <= 0) { goal.left = 0; goal.timeout = true; world.over = true; }
  }
  if (world && !paused) {
    while (dt > 1e-6) { const h = Math.min(0.02, dt); step(world, h); dt -= h; }
    for (const ev of world.events.splice(0)) {
      if (ev.type === "eat") eatTime[ev.object] = now / 1000;
      if (ev.type === "pellet") { pops.push({ pos: ev.pos, t: now / 1000 }); if (goal) { goal.left += PELLET_TIME; flash = { text: `+${PELLET_TIME} s`, t: now / 1000 }; } }
      if (ev.type === "bite" || ev.type === "swallow") { pops.push({ pos: ev.pos, t: now / 1000, bite: true }); flash = { text: `${NAMES[ev.snake]} ${ev.type === "bite" ? "bites" : "swallows"} ${NAMES[ev.prey]}!`, t: now / 1000 }; }
    }
  }
  if (world) draw(now / 1000);
  requestAnimationFrame(frame);
}

// ---------------- map view: drag to orbit, wheel to zoom, compass / double-click to reset ----------------
const VIEW0 = { yaw: 0, pitch: 0.98, zoom: 1 };
const view = { ...VIEW0, resetting: false };
{
  let drag = null;
  cv.addEventListener("pointerdown", e => { drag = [e.clientX, e.clientY]; view.resetting = false; cv.setPointerCapture(e.pointerId); cv.classList.add("dragging"); });
  cv.addEventListener("pointermove", e => {
    if (!drag) return;
    view.yaw -= (e.clientX - drag[0]) * 0.006;
    view.pitch = Math.min(1.45, Math.max(0.3, view.pitch + (e.clientY - drag[1]) * 0.004));
    drag = [e.clientX, e.clientY];
  });
  for (const ev of ["pointerup", "pointercancel", "lostpointercapture"]) cv.addEventListener(ev, () => { drag = null; cv.classList.remove("dragging"); });
  cv.addEventListener("wheel", e => { e.preventDefault(); view.resetting = false; view.zoom = Math.min(1.8, Math.max(0.45, view.zoom * Math.exp(e.deltaY * 0.001))); }, { passive: false });
  cv.addEventListener("dblclick", () => { view.resetting = true; });
  $("compass").onclick = () => { view.resetting = true; };
}
function stepView() {
  if (!view.resetting) return;
  const dyaw = Math.atan2(Math.sin(VIEW0.yaw - view.yaw), Math.cos(VIEW0.yaw - view.yaw));   // the short way round
  view.yaw += dyaw * 0.18; view.pitch += (VIEW0.pitch - view.pitch) * 0.18; view.zoom += (VIEW0.zoom - view.zoom) * 0.18;
  if (Math.abs(dyaw) < 1e-3 && Math.abs(VIEW0.pitch - view.pitch) < 1e-3 && Math.abs(VIEW0.zoom - view.zoom) < 1e-3) { Object.assign(view, VIEW0); view.resetting = false; }
}
function updateCompass(VP) {
  // project the room centre and a point towards the front (-z in GL) to find where "front" is on screen
  const P = p => { const w = VP[3] * p[0] + VP[7] * p[1] + VP[11] * p[2] + VP[15];
                   return [(VP[0] * p[0] + VP[4] * p[1] + VP[8] * p[2] + VP[12]) / w, (VP[1] * p[0] + VP[5] * p[1] + VP[9] * p[2] + VP[13]) / w]; };
  const a = P([0, 0, 0]), b = P([0, 0, -2]), asp = cv.width / cv.height;
  const deg = Math.atan2((b[0] - a[0]) * asp, b[1] - a[1]) * 180 / Math.PI;
  $("needle").setAttribute("transform", `rotate(${deg.toFixed(1)})`);
}

function draw(time) {
  const dpr = devicePixelRatio || 1, w = cv.clientWidth * dpr, h = cv.clientHeight * dpr;
  if (cv.width !== w || cv.height !== h) { cv.width = w; cv.height = h; }
  gl.viewport(0, 0, w, h);
  gl.clearColor(0, 0, 0, 0); gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);
  gl.enable(gl.DEPTH_TEST);
  const A = level.meta.arena, span = Math.max(A.half_x, A.half_y) * 2;
  // default: from the near side (yaw 0); the user can orbit around the room centre and zoom
  stepView();
  const { yaw, pitch } = view, fov = 0.85, dist = span * 1.12 / Math.min(1, (w / h) / 1.3) * view.zoom;
  const look = [span * 0.1 * Math.sin(yaw), 0.4, span * 0.1 * Math.cos(yaw)];
  const eye = [look[0] + dist * Math.cos(pitch) * Math.sin(yaw), look[1] + dist * Math.sin(pitch), look[2] + dist * Math.cos(pitch) * Math.cos(yaw)];
  const VP = M4.mul(M4.persp(fov, w / h, 0.1, 200), M4.lookAt(eye, look, [0, 1, 0]));
  updateCompass(VP);
  gl.useProgram(FLOOR.p); gl.uniformMatrix4fv(FLOOR.u.uVP, false, VP); gl.uniform3fv(FLOOR.u.uEye, eye);
  gl.uniform1f(FLOOR.u.uHalf, Math.max(A.half_x, A.half_y)); gl.bindVertexArray(floorVao); gl.drawArrays(gl.TRIANGLES, 0, 6);

  gl.useProgram(PTS.p);
  gl.uniformMatrix4fv(PTS.u.uVP, false, VP);
  gl.uniform3fv(PTS.u.uEye, eye); gl.uniform1f(PTS.u.uTime, time); gl.uniform1f(PTS.u.uPt, 0.035); gl.uniform1f(PTS.u.uVH, h * 1.2);
  gl.uniform1fv(PTS.u.uEat, eatTime); gl.uniform3fv(PTS.u.uCtr, ctr);
  gl.bindVertexArray(ptsVao); gl.drawArrays(gl.POINTS, 0, nPts);

  gl.useProgram(MESH.p); gl.uniformMatrix4fv(MESH.u.uVP, false, VP);
  const draw1 = (mesh, t, s, col, lit = 1, ry = 0) => {
    gl.bindVertexArray(mesh.vao);
    gl.uniformMatrix4fv(MESH.u.uM, false, M4.model(t, s, ry)); gl.uniform4fv(MESH.u.uCol, col); gl.uniform1f(MESH.u.uLit, lit);
    gl.drawArrays(gl.TRIANGLES, 0, mesh.n);
  };
  const INK = [0.06, 0.035, 0.03, 1];
  const inked = (mesh, t, s, col, k = 1.18, ry = 0) => {   // dark outline, then the toon-shaded mesh
    gl.enable(gl.CULL_FACE); gl.cullFace(mesh.cull); draw1(mesh, t, s.map(x => x * k), INK, 0, ry); gl.disable(gl.CULL_FACE);
    draw1(mesh, t, s, col, 1, ry);
  };
  const r = world.opts.radius, snakes = ids.map(id => world.snakes.get(id));
  const bodies = snakes.map(s => bodyPoints(s, r * 1.1));
  snakes.forEach((s, si) => {
    const c = COLORS[s.id];
    bodies[si].forEach((p, i) => {
      const f = i / Math.max(bodies[si].length, 2), rr = i ? r : r * 1.35;
      const col = !s.alive ? [0.85, 0.25, 0.25, 1] : i ? [c[0] * (1 - 0.4 * f), c[1] * (1 - 0.4 * f), c[2] * (1 - 0.4 * f), 1]
                : s.blocked ? [1, 0.6, 0.2, 1] : [Math.min(1, c[0] + 0.35), Math.min(1, c[1] + 0.25), Math.min(1, c[2] + 0.3), 1];
      inked(SPHERE, G(p), [rr, rr, rr], col, i ? 1.16 : 1.2);
    });
  });
  for (const o of level.objects) {   // spinning marker above each uneaten object
    if (world.eaten.has(o.id - 1)) continue;
    const c = o.center, y = o.top_m + 0.35 + 0.06 * Math.sin(time * 3 + o.id);
    inked(GEM, G([c[0], c[1], y]), [0.1, 0.1, 0.1], o.reachable === false ? [0.6, 0.6, 0.6, 1] : [1, 0.8, 0.25, 1], 1.25, time * 1.5 + o.id);
  }
  const pr = world.opts.pelletRadius;
  for (const p of world.pellets) {
    const b = 0.03 * Math.sin(time * 2.5 + p.id);
    inked(GEM, G([p.pos[0], p.pos[1], p.pos[2] + b]), [pr * 0.8, pr * 0.8, pr * 0.8], [0.45, 0.85, 1.0, 1], 1.3, time * 2 + p.id);
  }
  gl.enable(gl.BLEND); gl.blendFunc(gl.SRC_ALPHA, gl.ONE_MINUS_SRC_ALPHA); gl.depthMask(false);
  for (const p of world.pellets) {   // halo + floor ring + stalk, so the height can be judged
    draw1(SPHERE, G(p.pos), [pr * 1.8, pr * 1.8, pr * 1.8], [0.3, 0.95, 1.0, 0.18 + 0.08 * Math.sin(time * 4 + p.id)], 0);
    const hr = world.opts.pelletHitXY;
    draw1(SPHERE, G([p.pos[0], p.pos[1], 0.012]), [hr, 0.002, hr], [0.3, 0.85, 1.0, 0.08 + 0.04 * Math.sin(time * 3 + p.id)], 0);
    draw1(CUBE, G([p.pos[0], p.pos[1], p.pos[2] / 2]), [0.012, p.pos[2], 0.012], [0.3, 0.95, 1.0, 0.35], 0);
  }
  for (const g of rings) if (!world.eaten.has(g.idx))   // gold floor ring: fly over it to eat the object
    draw1(SPHERE, G([g.c[0], g.c[1], 0.014]), [g.r, 0.002, g.r], [1, 0.78, 0.1, 0.13 + 0.05 * Math.sin(time * 3 + g.idx)], 0);
  pops = pops.filter(q => time - q.t < (q.bite ? 0.7 : 0.4));
  for (const q of pops) {
    const k = (time - q.t) / (q.bite ? 0.7 : 0.4), rr = (q.bite ? 0.12 : pr) * (1 + 4 * k);
    draw1(SPHERE, G(q.pos), [rr, rr, rr], q.bite ? [1, 0.25, 0.15, 0.6 * (1 - k)] : [0.6, 1, 1, 0.5 * (1 - k)], 0);
  }
  snakes.forEach((s, si) => {
    const c = COLORS[s.id], hd = s.head;
    draw1(CUBE, G([hd[0], hd[1], hd[2] / 2]), [0.02, hd[2], 0.02], [c[0], c[1], c[2], 0.8], 0);   // stalk to the floor
    bodies[si].forEach((p, i) => { const rr = (i ? r : r * 1.35) * 1.1; draw1(SPHERE, G([p[0], p[1], 0.01]), [rr, 0.002, rr], [0, 0, 0, 0.45], 0); });
    if (s.started && s.alive) for (let k = 1; k <= 6; k++) {   // target direction: a thin arrow from the head
      const q = [hd[0] + s.target[0] * k * 0.1, hd[1] + s.target[1] * k * 0.1, hd[2] + s.target[2] * k * 0.1];
      draw1(SPHERE, G(q), [0.025, 0.025, 0.025], [1, 0.85, 0.2, 0.25 + 0.1 * k], 0);
    }
  });
  gl.depthMask(true); gl.disable(gl.BLEND);

  hud();
  if (menuOpen) return banner(null);
  const alive = snakes.filter(s => s.alive), top = Math.max(...snakes.map(s => s.score));
  const lead = snakes.filter(s => s.score === top);
  const result = ids.length === 2 ? (lead.length === 2 ? `Draw, ${top} : ${top}` : `${NAMES[lead[0].id]} wins, ${snakes.map(s => s.score).join(" : ")}`) : `Score ${top}`;
  if (goal && world.won) {
    if (!goal.saved) { goal.saved = true; if (!goal.best || goal.used < goal.best) { goal.newBest = true; localStorage.setItem(bestKey(), goal.used.toFixed(1)); } }
    banner(`Victory  ${"★".repeat(stars(goal.used))}${"☆".repeat(3 - stars(goal.used))}`,
           `All ${level.foodTotal} treasures in ${clock(goal.used)}${goal.newBest ? " · new best!" : goal.best ? ` · best ${clock(goal.best)}` : ""} · R again · M menu`);
  }
  else if (goal && goal.timeout) banner("Out of time", `${level.foodTotal - world.foodLeft} of ${level.foodTotal} treasures · R again · M menu`);
  else if (world.won) banner("Room cleared", `${result} · R again · M menu`);
  else if (!alive.length) banner(ids.length === 2 ? "Game over" : "You bit yourself", `${result} · R again · M menu`);
  else if (paused) banner("Paused", "Space to resume");
  else if (!snakes.some(s => s.started)) banner(goal ? `Eat all ${level.foodTotal} treasures in ${clock(GOAL_TIME)}`
      : cfg.input === "camera" ? "Point to begin" : cfg.input === "audio" ? (cfg.mp === "coop" ? 'Say "Snake" together to begin' : "Say your keyword to begin") : "Press a direction",
      goal ? `${cfg.input === "camera" ? "Point" : cfg.input === "audio" ? 'Say "Snake"' : "Press a direction"} to start the clock · pellets add ${PELLET_TIME} s`
           : "fly over the glowing objects to eat them");
  else if (flash && time - flash.t < 1.4) banner(flash.text, "", true);
  else banner(null);
}
function banner(t, sub, small = false) {
  $("banner").style.display = t ? "block" : "none"; $("banner").classList.toggle("small", small);
  if (t) { $("bt").textContent = t; $("bs").textContent = sub; }
}

if (!gl) document.body.innerHTML = "<p style='padding:40px'>This browser has no WebGL2.</p>";
else load().then(() => { restart(); menuSync(); if (Q.get("start") === "1") startGame(); }).catch(err => {
  document.body.insertAdjacentHTML("beforeend", `<p class="loaderr">
    Couldn't load ${LEVEL_DIR} (${err.message}). Serve the folder: <code>python3 -m http.server 8000</code></p>`);
  console.error(err);
});
requestAnimationFrame(frame);
