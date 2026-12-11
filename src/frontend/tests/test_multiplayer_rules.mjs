// Run: node frontend/tests/test_multiplayer_rules.mjs
import assert from 'node:assert/strict';
import { Level, DEFAULTS, step } from '../snake3d.js';
import { makeMultiplayerWorld, applyControl, stopAll, ControlCursor, winners, findStarts, describeStop, describeDiagnostics } from '../multiplayer_rules.mjs';

function makeLevel() {
  const nx = 60, ny = 60, nz = 16;
  const voxels = new Uint8Array(nx * ny * nz);
  for (let k = 0; k < nz; k++) for (let j = 0; j < ny; j++) for (let i = 0; i < nx; i++) {
    if (!i || !j || !k || i === nx - 1 || j === ny - 1 || k === nz - 1) voxels[(k * ny + j) * nx + i] = 1;
  }
  return new Level({ voxel: { size: 0.1, nx, ny, nz, origin: [-3, -3, 0] }, start: [0.05, 0.05, 0.55], objects: [] }, voxels);
}
const players = ['dragon', 'rocket', 'banana', 'tiger'].map((keyword, i) => ({ id: `p${i + 1}`, keyword }));
const level = makeLevel();
const world = makeMultiplayerWorld(level, 'competitive', players, { pellets: 0, selfCollision: 'ignore' });
assert.equal(DEFAULTS.minSpeed, 0.15, 'the original engine default is preserved');
assert.equal(world.opts.minSpeed, 0, 'multiplayer allows a true stop');
assert.equal(world.snakes.size, 4, 'all keyword players are in one world');
const starts = [...world.snakes.values()].map(s => s.head.slice());
for (const [i, start] of starts.entries()) {
  assert.equal(level.at(start), 0, 'spawn is free');
  for (let j = 0; j < i; j++) assert.ok(Math.hypot(...start.map((v, axis) => v - starts[j][axis])) >= 0.7 - 1e-6, 'spawns do not overlap');
}
assert.deepEqual(findStarts(level, 4), starts, 'spawning is deterministic');
step(world, 0.25);
assert.deepEqual([...world.snakes.values()].map(s => s.head), starts, 'all players wait for input');
assert.equal(applyControl(world, { type: 'control', snake_id: 'p2', dir: [0, 1, 0], speed: 0.6 }), true);
step(world, 0.1);
assert.ok(world.snakes.get('p2').head[1] > starts[1][1], 'selected keyword player moves');
for (const id of ['p1', 'p3', 'p4']) assert.deepEqual(world.snakes.get(id).head, starts[Number(id[1]) - 1], 'other players keep their positions');
assert.equal(applyControl(world, { type: 'control', snake_id: 'p9', dir: [1, 0, 0], speed: 1 }), false, 'unknown identity cannot steer anyone');
assert.equal(applyControl(world, { type: 'control', snake_id: 'p2', dir: [NaN, 0, 0], speed: 1 }), false);
assert.equal(applyControl(world, { type: 'control', snake_id: 'p2', dir: [0, 0, 0], speed: 1 }), false);
stopAll(world);
assert.ok([...world.snakes.values()].every(s => s.speed === 0), 'disconnect can stop all snakes');

const cooperative = makeMultiplayerWorld(level, 'cooperative', players, { pellets: 0, selfCollision: 'ignore' });
applyControl(cooperative, { type: 'control', snake_id: 'shared', dir: [0, 1, 0], speed: 1 });
step(cooperative, 0.1);
const beforeStop = cooperative.snakes.get('shared').head.slice();
applyControl(cooperative, { type: 'control', snake_id: 'shared', dir: [0, 0, 0], speed: 0, stop: true });
step(cooperative, 0.1);
assert.deepEqual(cooperative.snakes.get('shared').head, beforeStop, 'opposing vectors produce an actual stop, not minSpeed movement');
assert.equal(cooperative.snakes.size, 1, 'cooperation controls one shared snake');

const cursor = new ControlCursor();
const event = id => ({ id, type: 'control', snake_id: 'shared', dir: [0, 1, 0], speed: 1 });
assert.deepEqual(cursor.consume({ epoch: 1, cursor: 5, controls: [], events: [event(5)] }), { reset: true, controls: [] }, 'first connection does not replay historical events');
assert.deepEqual(cursor.consume({ epoch: 1, cursor: 7, events: [event(5), event(7), event(6), event(6)] }).controls.map(e => e.id), [6, 7], 'ordered delivery without duplicates');
assert.equal(cursor.consume({ epoch: 1, cursor: 7, events: [event(6), event(7)], controls: [event(7)] }).controls.length, 0, 'reconnect at same epoch does not reapply old snapshot');
assert.equal(cursor.consume({ epoch: 1, cursor: 4, events: [event(4)] }).controls.length, 0, 'late packets cannot move the cursor backwards');
assert.deepEqual(cursor.consume({ epoch: 2, cursor: 8, controls: [{ ...event(8), speed: 0, stop: true }], events: [event(7)] }).controls.map(e => e.id), [8], 'reset uses only current controls');
assert.deepEqual(cursor.consume({ epoch: 2, cursor: 10, events: [event(9), event(10)] }, { skipBacklog: true }).controls, [], 'recovery discards commands queued during an outage');
assert.equal(cursor.cursor, 10, 'discarding old commands still advances the cursor');
assert.deepEqual(cursor.consume({ epoch: 2, cursor: 11, events: [event(9), event(10), event(11)] }).controls.map(e => e.id), [11], 'only a fresh command after recovery resumes steering');
assert.throws(() => cursor.consume({ epoch: 2, cursor: '8' }), /Invalid/);
assert.match(describeStop({ stop_reason: 'uncertain_resultant' }), /uncertain/);
assert.doesNotMatch(describeStop({ stop_reason: 'uncertain_resultant' }), /cancel/);
assert.match(describeStop({ stop_reason: 'cancelled' }), /cancel/);
assert.match(describeStop({ source: 'speech-error' }), /Voice input stopped/);
assert.equal(describeDiagnostics({ reason: 'insufficient_spatial_evidence', warnings: ['Unmeasured elevations use horizontal steering.'] }), 'Player contributions could not be distinguished reliably. Unmeasured elevations use horizontal steering.');
world.snakes.get('p2').score = 4; world.snakes.get('p4').score = 4;
assert.deepEqual(winners(world), ['p2', 'p4'], 'ties are reported explicitly');
console.log('Multiplayer frontend rules: all assertions passed.');
