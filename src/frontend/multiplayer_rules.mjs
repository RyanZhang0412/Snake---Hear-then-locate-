// Multiplayer adapters for the unchanged LiDAR Snake engine.
import { createWorld, addSnake, setTarget, setSpeed } from './snake3d.js';

export const PLAYER_COLORS = ['#6ce7a2', '#7cb8ff', '#ffbc70', '#dd9bff', '#ff91aa', '#74e0e3', '#d1df80', '#a6a6ff', '#e6baed', '#f0dfc4'];

const distance = (a, b) => Math.hypot(...a.map((v, i) => v - b[i]));

// Select nearby free positions in the same reachable room, not separate zones.
export function findStarts(level, count) {
  const { nx, ny, nz, vox, size, origin } = level;
  const index = (i, j, k) => (k * ny + j) * nx + i;
  const home = level.meta.start.map((v, i) => Math.floor((v - origin[i]) / size));
  if (home.some((v, i) => v < 0 || v >= [nx, ny, nz][i]) || level.at(level.meta.start) !== 0)
    throw new Error('The level start must be in free space.');
  const first = index(...home), seen = new Uint8Array(vox.length), queue = [first], candidates = [];
  seen[first] = 1;
  for (let cursor = 0; cursor < queue.length; cursor++) {
    const n = queue[cursor], i = n % nx, j = Math.floor(n / nx) % ny, k = Math.floor(n / (nx * ny));
    const p = [i, j, k].map((v, ax) => origin[ax] + (v + 0.5) * size);
    if (vox[n] === 0 && Math.abs(p[2] - level.meta.start[2]) <= size / 2 + 1e-6 &&
        [[0.18, 0, 0], [-0.18, 0, 0], [0, 0.18, 0], [0, -0.18, 0], [0, 0, 0.12], [0, 0, -0.12]]
          .every(d => level.at(p.map((v, ax) => v + d[ax])) === 0)) candidates.push(p);
    for (const [a, b, c] of [[i + 1, j, k], [i - 1, j, k], [i, j + 1, k], [i, j - 1, k], [i, j, k + 1], [i, j, k - 1]]) {
      if (a < 0 || b < 0 || c < 0 || a >= nx || b >= ny || c >= nz) continue;
      const other = index(a, b, c);
      if (!seen[other] && vox[other] !== 1) { seen[other] = 1; queue.push(other); }
    }
  }
  candidates.sort((a, b) => distance(a, level.meta.start) - distance(b, level.meta.start));
  const chosen = [];
  for (const p of candidates) {
    if (chosen.every(q => distance(p, q) >= 0.7 - 1e-6)) chosen.push(p);
    if (chosen.length === count) return chosen;
  }
  throw new Error(`This level has insufficient reachable free space for ${count} snakes.`);
}

export function makeMultiplayerWorld(level, mode, players, options = {}) {
  if (!['cooperative', 'competitive'].includes(mode)) throw new Error('Unknown multiplayer mode.');
  const ids = mode === 'cooperative' ? ['shared'] : players.map(p => p.id);
  if (!ids.length || new Set(ids).size !== ids.length) throw new Error('Player ids must be unique.');
  const starts = findStarts(level, ids.length);
  const world = createWorld(level, { ...options, minSpeed: 0, speed: 0 });
  ids.forEach((id, i) => addSnake(world, id, { start: starts[i], dir: [0, 1, 0] }));
  return world;
}

export function stopAll(world) {
  if (world) for (const id of world.snakes.keys()) setSpeed(world, id, 0);
}

export function applyControl(world, event) {
  if (!world || !event || event.type !== 'control' || !world.snakes.has(event.snake_id)) return false;
  if (event.stop === true || event.speed === 0) { setSpeed(world, event.snake_id, 0); return true; }
  if (!Array.isArray(event.dir) || event.dir.length !== 3 || !event.dir.every(Number.isFinite) ||
      Math.hypot(...event.dir) < 1e-9 || !Number.isFinite(event.speed) || event.speed < 0) return false;
  setTarget(world, event.snake_id, event.dir);
  setSpeed(world, event.snake_id, event.speed);
  return true;
}

// An epoch changes only on a mode change/reset. Each control is consumed once.
export class ControlCursor {
  constructor() { this.epoch = null; this.cursor = 0; }
  consume(packet, { skipBacklog = false } = {}) {
    if (!packet || !['string', 'number'].includes(typeof packet.epoch) ||
        !Number.isSafeInteger(packet.cursor) || packet.cursor < 0) throw new Error('Invalid control envelope.');
    const reset = packet.epoch !== this.epoch;
    if (!reset && packet.cursor < this.cursor) return { reset: false, controls: [] };
    const floor = reset ? -1 : this.cursor;
    const source = reset ? (packet.controls || []) : (packet.events || []);
    const used = new Set();
    const controls = source.filter(event => {
      if (!event || event.type !== 'control' || !Number.isSafeInteger(event.id) || event.id <= floor ||
          event.id > packet.cursor || used.has(event.id)) return false;
      used.add(event.id); return true;
    }).sort((a, b) => a.id - b.id);
    this.epoch = packet.epoch; this.cursor = packet.cursor;
    return { reset, controls: skipBacklog && !reset ? [] : controls };
  }
}

export function describeStop(event) {
  if (event.source === 'reset') return 'New round. Waiting for a fresh command.';
  if (event.source === 'registration') return 'Registering a player. The shared snake is held in place.';
  if (event.source === 'disconnect') return 'Audio stopped. Snakes are held in place.';
  if (event.source === 'speech-error') return 'Voice input stopped. Snakes are held in place.';
  if (event.stop_reason === 'uncertain_resultant') return 'The resultant is too uncertain to steer reliably. The shared snake is stopped.';
  if (event.stop_reason === 'quiet') return 'No active voice contribution. The shared snake is stopped.';
  if (event.stop_reason === 'cancelled') return 'The opposing contributions cancel within the dead zone. The shared snake is stopped.';
  return 'Snake stopped. Waiting for the next control event.';
}

export function describeDiagnostics(diagnostics) {
  if (typeof diagnostics === 'string') return diagnostics;
  if (!diagnostics || typeof diagnostics !== 'object') return '';
  const reasons = {
    no_registered_players: 'Register player directions before playing.',
    quiet: 'The input is below the voice activity threshold.',
    below_noise_floor: 'The voice could not be distinguished from the noise floor.',
    insufficient_spatial_evidence: 'Player contributions could not be distinguished reliably.',
    no_reliable_registered_source: 'No registered player could be identified reliably.',
  };
  const messages = [diagnostics.message, diagnostics.warning, reasons[diagnostics.reason],
    ...(Array.isArray(diagnostics.warnings) ? diagnostics.warnings : [])].filter(value => typeof value === 'string' && value);
  return [...new Set(messages)].join(' ');
}

export function winners(world) {
  const snakes = [...world.snakes.values()];
  const highest = Math.max(...snakes.map(s => s.score));
  return snakes.filter(s => s.score === highest).map(s => s.id);
}
