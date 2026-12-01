import { bodyPoints } from './snake3d.js';

// Visual adaptation of YiduoL/Acoustic-Snake, game.html, gh-pages commit
// b03da67a961ee16cec85731a83d50ca03dd84542 (2026-11-29).
// Keeps its warm point cloud, fog, toon lighting, ink outlines, flagstones and gems.
// This module renders the existing multiplayer world; it owns no input or game rules.

const M4 = {
  mul(a, b) {
    const out = new Float32Array(16);
    for (let c = 0; c < 4; c++) for (let r = 0; r < 4; r++) {
      for (let k = 0; k < 4; k++) out[c * 4 + r] += a[k * 4 + r] * b[c * 4 + k];
    }
    return out;
  },
  persp(fov, aspect, near, far) {
    const t = 1 / Math.tan(fov / 2), out = new Float32Array(16);
    out[0] = t / aspect; out[5] = t; out[10] = (far + near) / (near - far);
    out[11] = -1; out[14] = 2 * far * near / (near - far);
    return out;
  },
  lookAt(eye, center, up) {
    const sub = (a, b) => a.map((v, i) => v - b[i]);
    const norm = a => { const length = Math.hypot(...a); return a.map(v => v / length); };
    const cross = (a, b) => [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]];
    const dot = (a, b) => a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
    const z = norm(sub(eye, center)), x = norm(cross(up, z)), y = cross(z, x);
    return new Float32Array([x[0], y[0], z[0], 0, x[1], y[1], z[1], 0, x[2], y[2], z[2], 0,
      -dot(x, eye), -dot(y, eye), -dot(z, eye), 1]);
  },
  model(position, scale, yaw = 0) {
    const c = Math.cos(yaw), s = Math.sin(yaw);
    return new Float32Array([c * scale[0], 0, -s * scale[0], 0, 0, scale[1], 0, 0,
      s * scale[2], 0, c * scale[2], 0, position[0], position[1], position[2], 1]);
  },
};

// Game: x right, y forward, z up. WebGL: x right, y up, z towards the viewer.
const G = p => [p[0], p[2], -p[1]];
const FOG = 'vec3(0.075, 0.07, 0.10)';
const INK = [0.06, 0.035, 0.03, 1];
const FALLBACK_COLORS = ['#33c773', '#599ef2', '#e575bd', '#e7ba4a'];
const MAX_OBJECTS = 64;

// These are visual location halos only. Food collision still uses the original
// three-dimensional voxels in snake3d.js, not Yiduo's height-independent rule.
function objectHalos(level) {
  const { nx, ny, vox, origin, size } = level, columns = new Uint8Array(nx * ny);
  for (let n = 0; n < vox.length; n++) if (vox[n] >= 2) columns[n % columns.length] = vox[n];
  const groups = new Map();
  for (let n = 0; n < columns.length; n++) {
    if (columns[n] < 2) continue;
    const id = columns[n] - 1;
    if (!groups.has(id)) groups.set(id, []);
    groups.get(id).push([origin[0] + (n % nx + 0.5) * size, origin[1] + (Math.floor(n / nx) + 0.5) * size]);
  }
  return [...groups].map(([id, points]) => {
    const center = [0, 1].map(axis => points.reduce((sum, p) => sum + p[axis], 0) / points.length);
    let radius = 0;
    for (const p of points) radius = Math.max(radius, Math.hypot(p[0] - center[0], p[1] - center[1]));
    return { id, center, radius: radius + size / 2 };
  });
}

/**
 * Render an existing snake3d.js world without changing its physics or controls.
 * options.colorOf(id) supplies each snake's CSS hex color, including "shared".
 * render consumes world.events for visual effects, matching the previous renderer.
 * reset clears those effects; dispose releases this renderer's WebGL resources.
 */
export function createRenderer(canvas, level, pointBuffer, options = {}) {
  const nPoints = level.meta.points.n;
  if (!Number.isInteger(nPoints) || nPoints < 0 || !(pointBuffer instanceof ArrayBuffer) || pointBuffer.byteLength < nPoints * 13) {
    throw new Error('The LiDAR point cloud is incomplete or has an unsupported layout.');
  }
  const gl = canvas.getContext('webgl2', { antialias: true, alpha: true });
  if (!gl) throw new Error('This browser needs WebGL2 to display the LiDAR room.');
  const programs = [], shaders = [], buffers = [], vaos = [];
  let disposed = false;
  function dispose() {
    if (disposed) return;
    disposed = true;
    for (const vao of vaos) gl.deleteVertexArray(vao);
    for (const buffer of buffers) gl.deleteBuffer(buffer);
    for (const program of programs) gl.deleteProgram(program);
    for (const shader of shaders) gl.deleteShader(shader);
  }
  function program(vertex, fragment, attributes) {
    const p = gl.createProgram(); programs.push(p);
    for (const [type, source] of [[gl.VERTEX_SHADER, vertex], [gl.FRAGMENT_SHADER, fragment]]) {
      const shader = gl.createShader(type); shaders.push(shader);
      gl.shaderSource(shader, source); gl.compileShader(shader);
      if (!gl.getShaderParameter(shader, gl.COMPILE_STATUS)) throw new Error(gl.getShaderInfoLog(shader));
      gl.attachShader(p, shader);
    }
    attributes.forEach((name, i) => gl.bindAttribLocation(p, i, name));
    gl.linkProgram(p);
    if (!gl.getProgramParameter(p, gl.LINK_STATUS)) throw new Error(gl.getProgramInfoLog(p));
    const u = {};
    for (let i = 0; i < gl.getProgramParameter(p, gl.ACTIVE_UNIFORMS); i++) {
      const name = gl.getActiveUniform(p, i).name.replace('[0]', '');
      u[name] = gl.getUniformLocation(p, name);
    }
    return { p, u };
  }
  function vao(attributes) {
    const v = gl.createVertexArray(); vaos.push(v); gl.bindVertexArray(v);
    for (const [location, data, size] of attributes) {
      const buffer = gl.createBuffer(); buffers.push(buffer);
      gl.bindBuffer(gl.ARRAY_BUFFER, buffer); gl.bufferData(gl.ARRAY_BUFFER, data, gl.STATIC_DRAW);
      gl.enableVertexAttribArray(location); gl.vertexAttribPointer(location, size, gl.FLOAT, false, 0, 0);
    }
    gl.bindVertexArray(null);
    return v;
  }
  function mesh(positions, normals, cull) {
    return { vao: vao([[0, new Float32Array(positions), 3], [1, new Float32Array(normals), 3]]), n: positions.length / 3, cull };
  }

  try {
    const PTS = program(`#version 300 es
in vec3 aPos; in float aLab;
uniform mat4 uVP; uniform vec3 uEye; uniform float uTime, uPt, uVH; uniform float uEat[64]; uniform vec3 uCtr[64];
out vec3 vCol; out float vFog;
float hash(vec3 p) { return fract(sin(dot(p, vec3(12.9898, 78.233, 37.719))) * 43758.5453); }
void main() {
  int L = clamp(int(aLab + 0.5), 0, 63);
  vec3 p = vec3(aPos.x, aPos.z, -aPos.y);
  float size = uPt, h = aPos.z, n = hash(floor(aPos * 9.0));
  if (L == 0) {
    if (h < 0.06) { vCol = vec3(0.2); size = 0.0; }
    else vCol = mix(vec3(0.30, 0.24, 0.22), vec3(0.72, 0.62, 0.48), clamp(h / 2.6, 0., 1.)) * (0.85 + 0.3 * n);
  } else {
    float pulse = 0.5 + 0.5 * sin(uTime * 3.0 + float(L));
    vCol = mix(vec3(0.95, 0.55, 0.12), vec3(1.0, 0.86, 0.42), pulse) * (0.9 + 0.2 * n);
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
  o = vec4(mix(c, ${FOG}, vFog * 0.85), 1.); }`, ['aPos', 'aLab']);
    const MESH = program(`#version 300 es
in vec3 aPos; in vec3 aNrm; uniform mat4 uVP, uM; out vec3 vN;
void main() { vN = mat3(uM) * aNrm; gl_Position = uVP * uM * vec4(aPos, 1.); }`, `#version 300 es
precision mediump float; in vec3 vN; uniform vec4 uCol; uniform float uLit; out vec4 o;
void main() {
  float l = 1.0;
  if (uLit > 0.5) { vec3 n = normalize(vN); float d = dot(n, normalize(vec3(0.45, 1.0, 0.55)));
    l = d > 0.55 ? 1.12 : d > 0.05 ? 0.82 : 0.55;
    l += 0.25 * pow(1.0 - abs(n.z), 6.0) * step(0.0, n.y); }
  o = vec4(uCol.rgb * l, uCol.a); }`, ['aPos', 'aNrm']);
    const FLOOR = program(`#version 300 es
in vec3 aPos; uniform mat4 uVP; out vec2 vXY; out vec3 vW;
void main() { vXY = aPos.xy; vW = vec3(aPos.x, 0.004, -aPos.y); gl_Position = uVP * vec4(vW, 1.); }`, `#version 300 es
precision mediump float; in vec2 vXY; in vec3 vW; uniform vec3 uEye; uniform float uHalf; out vec4 o;
float hash(vec2 p) { return fract(sin(dot(p, vec2(127.1, 311.7))) * 43758.5453); }
void main() {
  vec2 q = vXY / 0.8; float row = floor(q.y); q.x += 0.5 * mod(row, 2.0);
  vec2 cell = floor(q), f = fract(q);
  float edge = min(min(f.x, 1.0 - f.x), min(f.y, 1.0 - f.y)), n = hash(cell);
  vec3 stone = mix(vec3(0.17, 0.15, 0.15), vec3(0.25, 0.21, 0.19), n) * (0.92 + 0.12 * hash(floor(vXY * 14.0)));
  vec3 c = mix(vec3(0.07, 0.055, 0.05), stone, smoothstep(0.02, 0.06, edge));
  float rim = smoothstep(uHalf - 0.6, uHalf, max(abs(vXY.x), abs(vXY.y)));
  c *= 1.0 - 0.45 * rim;
  o = vec4(mix(c, ${FOG}, smoothstep(9.0, 22.0, distance(vW, uEye)) * 0.85), 1.); }`, ['aPos']);

    const SPHERE = (() => {
      const positions = [], normals = [], slices = 16, rows = 10;
      const point = (i, j) => {
        const theta = j / rows * Math.PI, phi = i / slices * 2 * Math.PI;
        return [Math.sin(theta) * Math.cos(phi), Math.cos(theta), Math.sin(theta) * Math.sin(phi)];
      };
      for (let j = 0; j < rows; j++) for (let i = 0; i < slices; i++) {
        const a = point(i, j), b = point(i + 1, j), c = point(i + 1, j + 1), d = point(i, j + 1);
        for (const p of [a, c, b, a, d, c]) { positions.push(...p); normals.push(...p); }
      }
      // Its triangle winding is opposite to GEM/CUBE; show the far surface for ink.
      return mesh(positions, normals, gl.BACK);
    })();
    const CUBE = (() => {
      const positions = [], normals = [];
      for (const [axis, sign] of [[0, 1], [0, -1], [1, 1], [1, -1], [2, 1], [2, -1]]) {
        const u = (axis + 1) % 3, w = (axis + 2) % 3;
        const face = [[-1, -1], [1, -1], [1, 1], [-1, -1], [1, 1], [-1, 1]];
        for (const [a, b] of (sign > 0 ? face : face.map(([a, b]) => [b, a]))) {
          const p = [0, 0, 0], n = [0, 0, 0];
          p[axis] = sign * 0.5; p[u] = a * 0.5; p[w] = b * 0.5; n[axis] = sign;
          positions.push(...p); normals.push(...n);
        }
      }
      return mesh(positions, normals, gl.FRONT);
    })();
    const GEM = (() => {
      const positions = [], normals = [];
      const vertices = [[1, 0, 0], [-1, 0, 0], [0, 1.4, 0], [0, -1.4, 0], [0, 0, 1], [0, 0, -1]];
      const faces = [[0, 2, 4], [4, 2, 1], [1, 2, 5], [5, 2, 0], [4, 3, 0], [1, 3, 4], [5, 3, 1], [0, 3, 5]];
      for (const [a, b, c] of faces) {
        const A = vertices[a], B = vertices[b], C = vertices[c];
        const u = B.map((x, i) => x - A[i]), w = C.map((x, i) => x - A[i]);
        let n = [u[1] * w[2] - u[2] * w[1], u[2] * w[0] - u[0] * w[2], u[0] * w[1] - u[1] * w[0]];
        const length = Math.hypot(...n); n = n.map(x => x / length);
        if (n.reduce((sum, x, i) => sum + x * (A[i] + B[i] + C[i]), 0) < 0) n = n.map(x => -x);
        for (const p of [A, B, C]) { positions.push(...p); normals.push(...n); }
      }
      return mesh(positions, normals, gl.FRONT);
    })();

    const xyz = new Float32Array(pointBuffer, 0, nPoints * 3);
    const labels = new Uint8Array(pointBuffer, nPoints * 12, nPoints);
    const pointsVAO = vao([[0, xyz, 3], [1, Float32Array.from(labels), 1]]);
    const arena = level.meta.arena, hx = arena.half_x, hy = arena.half_y;
    const floorVAO = vao([[0, new Float32Array([-hx, -hy, 0, hx, -hy, 0, hx, hy, 0,
      -hx, -hy, 0, hx, hy, 0, -hx, hy, 0]), 3]]);
    const halos = objectHalos(level), eatTime = new Float32Array(MAX_OBJECTS).fill(-1);
    const centers = new Float32Array(MAX_OBJECTS * 3), colorCache = new Map();
    for (const object of level.objects) if (object.id < MAX_OBJECTS) centers.set(G(object.center), object.id * 3);
    let pops = [], currentWorld = null;
    const colorOf = (id, index) => {
      let hex = options.colorOf?.(id);
      if (typeof hex !== 'string' || !/^#(?:[0-9a-f]{3}|[0-9a-f]{6})$/i.test(hex)) {
        hex = id === 'shared' ? '#fabb38' : FALLBACK_COLORS[index % FALLBACK_COLORS.length];
      }
      if (hex.length === 4) hex = '#' + [...hex.slice(1)].map(char => char + char).join('');
      if (!colorCache.has(hex)) colorCache.set(hex, [1, 3, 5].map(i => parseInt(hex.slice(i, i + 2), 16) / 255));
      return colorCache.get(hex);
    };
    function reset() { eatTime.fill(-1); pops = []; currentWorld = null; }
    function render(world, timeSeconds) {
      if (disposed || !world || gl.isContextLost()) return;
      const time = Number.isFinite(timeSeconds) ? timeSeconds : 0;
      if (world !== currentWorld) { reset(); currentWorld = world; }
      for (const event of world.events.splice(0)) {
        if (event.type === 'eat' && event.object > 0 && event.object < MAX_OBJECTS) eatTime[event.object] = time;
        if (event.type === 'pellet' && event.pos) pops.push({ pos: event.pos.slice(), t: time });
      }
      // Engine keys are object ids, not zero-based object indices. Also handles
      // attaching the renderer to an already-running/restored world.
      for (const id of world.eaten) if (id > 0 && id < MAX_OBJECTS && eatTime[id] < 0) eatTime[id] = Math.max(0, time - 1);
      const dpr = Math.min(globalThis.devicePixelRatio || 1, 2);
      const width = Math.max(1, Math.round(canvas.clientWidth * dpr));
      const height = Math.max(1, Math.round(canvas.clientHeight * dpr));
      if (canvas.width !== width || canvas.height !== height) { canvas.width = width; canvas.height = height; }
      gl.viewport(0, 0, width, height); gl.depthMask(true); gl.disable(gl.BLEND); gl.disable(gl.CULL_FACE);
      gl.clearColor(0, 0, 0, 0); gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT); gl.enable(gl.DEPTH_TEST);
      const span = Math.max(hx, hy) * 2, pitch = 0.98;
      const distance = span * 1.12 / Math.min(1, (width / height) / 1.3), look = [0, 0.4, span * 0.1];
      const eye = [look[0], look[1] + distance * Math.sin(pitch), look[2] + distance * Math.cos(pitch)];
      const VP = M4.mul(M4.persp(0.85, width / height, 0.1, 200), M4.lookAt(eye, look, [0, 1, 0]));
      gl.useProgram(FLOOR.p); gl.uniformMatrix4fv(FLOOR.u.uVP, false, VP); gl.uniform3fv(FLOOR.u.uEye, eye);
      gl.uniform1f(FLOOR.u.uHalf, Math.max(hx, hy)); gl.bindVertexArray(floorVAO); gl.drawArrays(gl.TRIANGLES, 0, 6);
      gl.useProgram(PTS.p); gl.uniformMatrix4fv(PTS.u.uVP, false, VP); gl.uniform3fv(PTS.u.uEye, eye);
      gl.uniform1f(PTS.u.uTime, time); gl.uniform1f(PTS.u.uPt, 0.035); gl.uniform1f(PTS.u.uVH, height * 1.2);
      gl.uniform1fv(PTS.u.uEat, eatTime); gl.uniform3fv(PTS.u.uCtr, centers);
      gl.bindVertexArray(pointsVAO); gl.drawArrays(gl.POINTS, 0, nPoints);
      gl.useProgram(MESH.p); gl.uniformMatrix4fv(MESH.u.uVP, false, VP);
      const draw = (shape, position, scale, color, lit = 1, yaw = 0) => {
        gl.bindVertexArray(shape.vao); gl.uniformMatrix4fv(MESH.u.uM, false, M4.model(position, scale, yaw));
        gl.uniform4fv(MESH.u.uCol, color); gl.uniform1f(MESH.u.uLit, lit); gl.drawArrays(gl.TRIANGLES, 0, shape.n);
      };
      const inked = (shape, position, scale, color, width = 1.18, yaw = 0) => {
        gl.enable(gl.CULL_FACE); gl.cullFace(shape.cull);
        draw(shape, position, scale.map(x => x * width), INK, 0, yaw); gl.disable(gl.CULL_FACE);
        draw(shape, position, scale, color, 1, yaw);
      };
      const radius = world.opts.radius;
      const snakes = [...world.snakes.values()].map((snake, i) => ({ snake, color: colorOf(snake.id, i), body: bodyPoints(snake, radius * 1.1) }));
      for (const { snake, color, body } of snakes) body.forEach((position, i) => {
        const fade = 1 - 0.4 * i / Math.max(body.length, 2), r = i ? radius : radius * 1.35;
        const tint = !snake.alive ? [0.85, 0.25, 0.25, 1] : i ? [...color.map(x => x * fade), 1]
          : snake.blocked ? [1, 0.6, 0.2, 1] : [Math.min(1, color[0] + 0.35), Math.min(1, color[1] + 0.25), Math.min(1, color[2] + 0.3), 1];
        inked(SPHERE, G(position), [r, r, r], tint, i ? 1.16 : 1.2);
      });
      for (const object of level.objects) {
        if (world.eaten.has(object.id)) continue;
        const z = object.top_m + 0.35 + 0.06 * Math.sin(time * 3 + object.id);
        inked(GEM, G([object.center[0], object.center[1], z]), [0.1, 0.1, 0.1],
          object.reachable === false ? [0.6, 0.6, 0.6, 1] : [1, 0.8, 0.25, 1], 1.25, time * 1.5 + object.id);
      }
      const pr = world.opts.pelletRadius;
      for (const pellet of world.pellets) {
        const z = pellet.pos[2] + 0.03 * Math.sin(time * 2.5 + pellet.id);
        inked(GEM, G([pellet.pos[0], pellet.pos[1], z]), [pr * 0.8, pr * 0.8, pr * 0.8], [0.45, 0.85, 1, 1], 1.3, time * 2 + pellet.id);
      }
      gl.enable(gl.BLEND); gl.blendFunc(gl.SRC_ALPHA, gl.ONE_MINUS_SRC_ALPHA); gl.depthMask(false);
      for (const pellet of world.pellets) {
        draw(SPHERE, G(pellet.pos), [pr * 1.8, pr * 1.8, pr * 1.8], [0.3, 0.95, 1, 0.18 + 0.08 * Math.sin(time * 4 + pellet.id)], 0);
        const r = world.opts.pelletHitXY;
        draw(SPHERE, G([pellet.pos[0], pellet.pos[1], 0.012]), [r, 0.002, r], [0.3, 0.85, 1, 0.08 + 0.04 * Math.sin(time * 3 + pellet.id)], 0);
        draw(CUBE, G([pellet.pos[0], pellet.pos[1], pellet.pos[2] / 2]), [0.012, pellet.pos[2], 0.012], [0.3, 0.95, 1, 0.35], 0);
      }
      for (const halo of halos) if (!world.eaten.has(halo.id)) {
        draw(SPHERE, G([halo.center[0], halo.center[1], 0.014]), [halo.radius, 0.002, halo.radius],
          [1, 0.78, 0.1, 0.13 + 0.05 * Math.sin(time * 3 + halo.id)], 0);
      }
      pops = pops.filter(pop => time - pop.t < 0.4);
      for (const pop of pops) {
        const progress = Math.max(0, (time - pop.t) / 0.4), r = pr * (1 + 4 * progress);
        draw(SPHERE, G(pop.pos), [r, r, r], [0.6, 1, 1, 0.5 * (1 - progress)], 0);
      }
      for (const { snake, color, body } of snakes) {
        const head = snake.head;
        draw(CUBE, G([head[0], head[1], head[2] / 2]), [0.02, head[2], 0.02], [...color, 0.8], 0);
        body.forEach((position, i) => {
          const r = (i ? radius : radius * 1.35) * 1.1;
          draw(SPHERE, G([position[0], position[1], 0.01]), [r, 0.002, r], [0, 0, 0, 0.45], 0);
        });
        if (snake.started && snake.alive) for (let k = 1; k <= 6; k++) {
          const point = head.map((v, i) => v + snake.target[i] * k * 0.1);
          draw(SPHERE, G(point), [0.025, 0.025, 0.025], [1, 0.85, 0.2, 0.25 + 0.1 * k], 0);
        }
      }
      gl.depthMask(true); gl.disable(gl.BLEND); gl.bindVertexArray(null);
    }
    return { render, reset, dispose };
  } catch (error) {
    dispose();
    throw error;
  }
}
