// Front end of multiplayer.html: renders the multiplayer 3D level and talks to multiplayer_app.py.
import { Level, step, bodyPoints } from './snake3d.js';
import { PLAYER_COLORS, makeMultiplayerWorld, applyControl, stopAll, ControlCursor, winners, describeStop, describeDiagnostics } from './multiplayer_rules.mjs';

const $ = id => document.getElementById(id);
const LEVEL_DIR = './levels/hall_0807/';
const controlCursor = new ControlCursor();
let state = null, world = null, level = null, renderer = null, paused = false;
let busy = false, generation = 0, lastReply = 0, lastState = 0, lastFrame = performance.now();
let rosterKey = '', scoreKey = '', disconnected = true, lastControl = null;
let skipRecoveryBacklog = false, awaitingFreshInput = false;
let replayEpoch = null, replayNeedsRestart = false, pendingAudioPosition = null;
let replayAnchor = { position: 0, received: 0 };
const selected = new Set(), demoLevels = new Map();

async function request(path, body) {
  const controller = new AbortController(), timer = setTimeout(() => controller.abort(), body === undefined ? 1100 : 6000);
  try {
    const response = await fetch(path, body === undefined ? { signal: controller.signal, cache: 'no-store' } : {
      method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Array-UI': 'local' },
      body: JSON.stringify(body), signal: controller.signal,
    });
    const result = await response.json();
    if (!response.ok) throw new Error(result.error || `Request failed (${response.status}).`);
    return result;
  } finally { clearTimeout(timer); }
}

function notify(message = '') { $('message').textContent = message; $('message').hidden = !message; }
function element(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}
function playerName(id) { return state?.players?.find(p => p.id === id)?.name || (id === 'shared' ? 'Shared snake' : id); }
function keywordHint() {
  return state?.players?.map(player => player.keyword).filter(Boolean).join(' · ') || 'Use your assigned keyword.';
}
function colorOf(id) {
  const i = state?.players?.findIndex(p => p.id === id) ?? 0;
  const configured = state?.players?.[i]?.color;
  return typeof configured === 'string' && /^#[0-9a-f]{6}$/i.test(configured) ? configured : PLAYER_COLORS[Math.max(0, i) % PLAYER_COLORS.length];
}
function setBanner(title, subtitle = '') {
  $('banner').hidden = !title;
  $('banner-title').textContent = title || '';
  $('banner-subtitle').textContent = subtitle;
}
function rebuildWorld() {
  if (!level || !state) return;
  world = makeMultiplayerWorld(level, state.mode, state.players, { pellets: 25, seed: 452 });
  renderer?.reset(); paused = false; $('pause').textContent = 'Pause'; scoreKey = '';
  awaitingFreshInput = false;
  lastControl = null; $('last-input').textContent = 'No control event yet.';
  $('resultant').textContent = 'Waiting for input'; renderScores();
}

function updateState(next) {
  state = next;
  const cooperative = state.mode === 'cooperative', demo = state.input_mode === 'demo', replay = state.input_mode === 'replay';
  const playerCount = state.players.length;
  $('input-badge').textContent = replay ? 'AUDIO REPLAY · ASSIGNED DIRECTION' : demo ? 'DEMO · SIMULATED' : 'LIVE · MICROPHONES';
  $('input-badge').className = `badge ${replay ? 'replay' : demo ? 'demo' : 'live'}`;
  document.querySelector('nav[aria-label="Game modes"]').hidden = replay;
  document.querySelector('.game-actions').hidden = replay;
  document.querySelectorAll('[data-mode]').forEach(button => {
    button.disabled = busy || replay;
    button.classList.toggle('active', button.dataset.mode === state.mode);
    button.setAttribute('aria-pressed', String(button.dataset.mode === state.mode));
  });
  $('mode-title').textContent = cooperative ? 'Cooperative play' : 'Keyword competition';
  $('mode-kicker').textContent = cooperative
    ? `${playerCount} ${playerCount === 1 ? 'PLAYER' : 'PLAYERS'} · ONE SHARED SNAKE`
    : `${playerCount} ${playerCount === 1 ? 'KEYWORD' : 'KEYWORDS'} · ${playerCount} INDEPENDENT ${playerCount === 1 ? 'SNAKE' : 'SNAKES'}`;
  $('control-title').textContent = cooperative ? `${playerCount} ${playerCount === 1 ? 'player' : 'players'}. One snake.` : 'Your word. Your snake.';
  $('control-help').textContent = cooperative
    ? 'Each player registers a direction with one solo clap. During play, clap strength weights those fixed directions. The sum steers the shared snake; equal opposing contributions stop it.'
    : 'Say your assigned keyword from the direction you want to steer. The recognized word chooses your snake; the microphone array supplies the direction. All snakes compete for food in the same room.';
  $('arena-help').textContent = cooperative
    ? 'Directions stay fixed after registration. The shared snake keeps its latest heading and speed until the next clap group. Equal opposing contributions stop it.'
    : 'Each snake has its own heading and score. Snakes pass through one another; self-collision still ends that player’s run. Highest score wins when the room is cleared.';
  $('roster-title').textContent = cooperative ? 'Player directions' : 'Player keywords';
  $('registration-help').textContent = cooperative
    ? (demo ? `Demo directions can be reset to a circle for ${playerCount} ${playerCount === 1 ? 'player' : 'players'}. Select players to simulate their claps below.` : 'Press Register, then let that player clap alone. Keep their position fixed during play.')
    : 'Keywords identify players regardless of their position. Speak one keyword clearly at a time.';
  $('demo-circle').textContent = `Register ${playerCount} demo directions`;
  $('registered-count').textContent = cooperative ? `${state.players.filter(p => p.registered).length} / ${playerCount}` : `${playerCount} ${playerCount === 1 ? 'snake' : 'snakes'}`;
  $('live-status').textContent = typeof state.status === 'string' ? state.status : (demo ? 'Synthetic events only. Connect hardware for a live demonstration.' : 'Listening for array audio.');
  $('calibration-link').hidden = demo || replay;
  $('roster-panel').hidden = replay;
  $('replay-panel').hidden = !replay;
  $('demo-panel').hidden = !demo;
  $('demo-cooperative').hidden = !cooperative;
  $('demo-competitive').hidden = cooperative;
  if (replay) {
    $('mode-title').textContent = 'Your recording in motion';
    $('mode-kicker').textContent = 'RECORDED SOUND · ONE ASSIGNED PLAYER';
    $('control-title').textContent = 'Recorded strength. Assigned direction.';
    const channelLabel = state.replay?.source_channels === 1 ? 'mono' : 'stereo';
    $('control-help').textContent = `This ${channelLabel} recording is not the eight synchronized microphone channels. Sound direction is assigned for this replay; it is not estimated from the recording. Detected transient candidates change the snake’s speed. They have not been verified by the live clap classifier.`;
    $('arena-help').textContent = 'The audio and replay controls start together. The snake keeps the latest command between detected transients. Its actual motion can slow or stop at LiDAR obstacles, even while a speed command remains nonzero.';
    $('keyboard-help').textContent = 'Space · replay play / pause';
    updateReplayState(state.replay);
  } else {
    $('keyboard-help').textContent = 'Space · pause';
  }
  const key = JSON.stringify([state.mode, state.input_mode, state.players, state.registration?.player_id]);
  if (key !== rosterKey) { rosterKey = key; renderRoster(); }
  $('diagnostics').textContent = describeDiagnostics(state.diagnostics);
}

function renderRoster() {
  const cooperative = state.mode === 'cooperative', demo = state.input_mode === 'demo', replay = state.input_mode === 'replay';
  $('roster').replaceChildren();
  if (!cooperative) {
    const previous = $('demo-word').value;
    $('demo-word').replaceChildren();
    for (const player of state.players) {
      const row = element('div', 'player-row');
      const name = element('div', 'player-name', player.name || player.id); name.style.color = colorOf(player.id);
      name.append(element('small', '', `Say “${player.keyword || ''}” to steer this snake`)); row.append(name); $('roster').append(row);
      const option = element('option', '', `${player.name || player.id} · ${player.keyword || ''}`); option.value = player.keyword || ''; $('demo-word').append(option);
    }
    if ([...$('demo-word').options].some(option => option.value === previous)) $('demo-word').value = previous;
    return;
  }
  for (const player of state.players) {
    const row = element('div', 'player-row'), main = element('div', 'player-main');
    const name = element('div', 'player-name', player.name || player.id); name.style.color = colorOf(player.id);
    const listening = state.registration?.player_id === player.id;
    const angles = player.registered ? `${Math.round(player.azimuth || 0)}° azimuth · ${player.elevation == null ? 'elevation uncalibrated' : `${Math.round(player.elevation)}° elevation`}` : 'Direction not registered';
    name.append(element('small', '', listening ? 'Listening — clap alone now' : angles)); main.append(name);
    if (!demo && !replay) {
      const button = element('button', '', listening ? 'Listening…' : player.registered ? 'Re-register' : 'Register');
      button.type = 'button'; button.disabled = busy || Boolean(state.registration?.player_id);
      button.addEventListener('click', () => mutate(() => request('/api/mp/register', { player_id: player.id, action: 'listen' }), false));
      main.append(button); main.classList.toggle('listen', listening);
    }
    row.append(main);
    if (demo) {
      const controls = element('div', 'player-demo');
      const checkbox = document.createElement('input'); checkbox.type = 'checkbox'; checkbox.checked = selected.has(player.id);
      checkbox.disabled = !player.registered; checkbox.setAttribute('aria-label', `Include ${player.name || player.id}`);
      checkbox.addEventListener('change', () => checkbox.checked ? selected.add(player.id) : selected.delete(player.id));
      const slider = document.createElement('input'); slider.type = 'range'; slider.min = '0.002'; slider.max = '0.04'; slider.step = '0.002'; slider.value = String(demoLevels.get(player.id) || 0.02);
      slider.setAttribute('aria-label', `${player.name || player.id} clap strength`);
      const output = element('output', '', Number(slider.value).toFixed(3));
      slider.addEventListener('input', () => { demoLevels.set(player.id, +slider.value); output.textContent = (+slider.value).toFixed(3); });
      controls.append(checkbox, slider, output); row.append(controls);
    }
    $('roster').append(row);
  }
}

function renderScores() {
  if (!world) return;
  const data = [...world.snakes.values()].map(s => [s.id, s.score, s.alive, s.started, s.speed.toFixed(2)]);
  const key = JSON.stringify(data);
  if (key === scoreKey) return;
  scoreKey = key; $('scoreboard').replaceChildren();
  for (const [id, score, alive, started, speed] of data) {
    const card = element('div', `score-card${id === 'shared' ? ' shared' : ''}${alive ? '' : ' dead'}`);
    card.dataset.player = id;
    const name = element('div', 'name'); name.style.color = colorOf(id);
    name.append(element('span', 'swatch'), document.createTextNode(playerName(id)));
    card.append(name, element('strong', 'score', String(score)), element('span', 'detail', !alive ? 'Self-collision · out' : !started ? 'Waiting for input' : `${speed} m/s`));
    $('scoreboard').append(card);
  }
  $('objects-left').textContent = String(world.foodLeft);
}

function showControl(control) {
  lastControl = control;
  awaitingFreshInput = false;
  if (control.stop) {
    $('last-input').textContent = control.source === 'replay-pause' ? 'Recording paused. The snake is held in place.'
      : control.source === 'replay-end' ? 'Recording finished. The snake has stopped.' : describeStop(control);
    $('resultant').textContent = 'Stopped · 0.00 m/s';
  } else {
    const names = (control.contributors || []).map(p => playerName(p.player_id));
    $('last-input').textContent = state.input_mode === 'replay'
      ? `Recorded transient candidate → ${playerName(control.snake_id)} · assigned direction`
      : names.length ? `${names.join(' + ')} → ${playerName(control.snake_id)}` : `${control.keyword || 'Keyword'} → ${playerName(control.snake_id)}`;
    $('resultant').textContent = `${playerName(control.snake_id)} · ${Number(control.speed).toFixed(2)} m/s`;
  }
}

async function mutate(action, reset = true) {
  if (busy) return;
  busy = true; generation++; notify();
  if (reset) stopAll(world);
  document.querySelectorAll('.game-actions button,[data-mode],.demo-panel button').forEach(b => b.disabled = true);
  try {
    await action();
    const next = await request('/api/mp/state');
    const changed = !state || state.epoch !== next.epoch || state.mode !== next.mode;
    updateState(next);
    if (changed) rebuildWorld();
  } catch (error) { notify(error.name === 'AbortError' ? 'The local server did not respond in time.' : error.message); }
  finally {
    busy = false;
    document.querySelectorAll('.game-actions button,[data-mode],.demo-panel button').forEach(b => b.disabled = false);
    rosterKey = ''; if (state) updateState(state);
  }
}

document.querySelectorAll('[data-mode]').forEach(button => button.addEventListener('click', () => {
  if (state?.input_mode === 'replay') return;
  if (state?.mode !== button.dataset.mode) mutate(() => request('/api/mp/mode', { mode: button.dataset.mode }));
}));
$('reset').addEventListener('click', () => mutate(() => request('/api/mp/reset', {})));
function togglePause() {
  if (state?.input_mode === 'replay') { replayAction(state.replay?.playing ? 'pause' : 'start'); return; }
  paused = !paused; $('pause').textContent = paused ? 'Resume' : 'Pause';
}
$('pause').addEventListener('click', togglePause);
document.addEventListener('keydown', event => {
  if (event.code === 'Space' && !['INPUT', 'SELECT', 'TEXTAREA', 'BUTTON'].includes(document.activeElement.tagName)) { event.preventDefault(); togglePause(); }
});
$('demo-circle').addEventListener('click', () => mutate(async () => {
  for (let i = 0; i < state.players.length; i++) await request('/api/mp/register', { player_id: state.players[i].id, azimuth: i * 360 / state.players.length, elevation: 0 });
}, false));
$('demo-claps').addEventListener('click', () => {
  const players = state.players.filter(p => selected.has(p.id) && p.registered).map(p => ({ player_id: p.id, rms: demoLevels.get(p.id) || 0.02 }));
  if (!players.length) return notify('Select at least one registered player first.');
  mutate(() => request('/api/mp/demo', { type: 'claps', players }), false);
});
$('demo-opposites').addEventListener('click', () => {
  const registered = state.players.filter(p => p.registered);
  let pair = null;
  for (const a of registered) for (const b of registered) {
    if (a.id === b.id) continue;
    const az = Math.abs(((a.azimuth - b.azimuth + 540) % 360) - 180);
    if (Math.abs(az - 180) < 0.01 && Math.abs((a.elevation || 0) + (b.elevation || 0)) < 0.01) pair = [a, b];
  }
  if (!pair) return notify('No opposing registered directions were found. Select a player or register the demo directions first.');
  selected.clear(); pair.forEach(p => { selected.add(p.id); demoLevels.set(p.id, 0.02); }); rosterKey = ''; updateState(state);
  mutate(() => request('/api/mp/demo', { type: 'claps', players: pair.map(p => ({ player_id: p.id, rms: 0.02 / (p.gain || 1) })) }), false);
});
$('demo-keyword').addEventListener('click', () => mutate(() => request('/api/mp/demo', {
  type: 'keyword', keyword: $('demo-word').value, azimuth: +$('demo-azimuth').value, elevation: +$('demo-elevation').value, rms: 0.02,
}), false));

function timeLabel(value) {
  const seconds = Math.max(0, Number.isFinite(value) ? value : 0);
  return `${Math.floor(seconds / 60)}:${(seconds % 60).toFixed(1).padStart(4, '0')}`;
}
function setAudioPosition(position) {
  const audio = $('replay-audio');
  if (!Number.isFinite(position) || position < 0) return;
  if (audio.readyState < 1) { pendingAudioPosition = position; return; }
  try { audio.currentTime = position; pendingAudioPosition = null; }
  catch { pendingAudioPosition = position; }
}
function updateReplayState(replay) {
  if (!replay || state.input_mode !== 'replay') return;
  const audio = $('replay-audio');
  if (!audio.getAttribute('src')) audio.src = '/api/mp/replay-audio';
  const position = Number.isFinite(replay.position) ? Math.max(0, replay.position) : 0;
  const duration = Number.isFinite(replay.duration) ? Math.max(0, replay.duration) : 0;
  if (replayEpoch === null && position > 0.1) replayNeedsRestart = true;
  else if (replayEpoch !== null && replayEpoch !== state.epoch) {
    replayNeedsRestart = false; audio.pause(); setAudioPosition(0);
  }
  if (replay.needs_restart) replayNeedsRestart = true;
  replayEpoch = state.epoch;
  replayAnchor = { position, received: performance.now() };
  if (!replay.playing || replay.ended || replayNeedsRestart) audio.pause();
  if (!replayNeedsRestart && Math.abs(audio.currentTime - position) > 0.22) setAudioPosition(position);
  $('replay-source').textContent = replay.source_name || 'Selected audio recording';
  $('replay-duration').textContent = timeLabel(duration);
  $('replay-progress').max = duration || 1;
  $('replay-play').disabled = busy || Boolean(replay.playing) || Boolean(replay.ended) || replayNeedsRestart;
  $('replay-pause').disabled = busy || !replay.playing;
  $('replay-restart').disabled = busy;
  const direction = replay.simulated_direction || {};
  const azimuth = Number.isFinite(direction.azimuth) ? direction.azimuth : 90;
  const elevation = Number.isFinite(direction.elevation) ? direction.elevation : 0;
  $('replay-details').textContent = `${replay.event_count || 0} detected transient candidates · ${replay.commands_sent || 0} control commands sent · assigned to ${replay.player_id || 'p1'} at ${azimuth}° azimuth, ${elevation}° elevation. Direction and player identity are assigned for this replay.`;
  renderReplayProgress();
}
function renderReplayProgress() {
  if (state?.input_mode !== 'replay' || !state.replay) return;
  const replay = state.replay, audio = $('replay-audio');
  const elapsed = replay.playing && !disconnected && !replayNeedsRestart ? (performance.now() - replayAnchor.received) / 1000 : 0;
  const estimate = !audio.paused ? audio.currentTime : replayAnchor.position + elapsed;
  const position = Math.max(0, Math.min(replay.duration || 0, estimate));
  $('replay-progress').value = position;
  $('replay-position').textContent = timeLabel(position);
}
async function replayAction(action) {
  if (state?.input_mode !== 'replay' || busy) return;
  if (action === 'start' && (replayNeedsRestart || state.replay?.ended)) {
    notify('Restart the recording to synchronize the sound and game from the beginning.'); return;
  }
  const audio = $('replay-audio');
  if (action !== 'start') { audio.pause(); stopAll(world); }
  await mutate(async () => {
    document.querySelectorAll('.replay-panel button').forEach(button => button.disabled = true);
    if (action === 'start') {
      setAudioPosition(state.replay?.position || 0);
      audio.muted = $('replay-mute').checked;
      // Called directly from a user gesture so audible playback is permitted.
      await audio.play();
    } else if (action === 'restart') setAudioPosition(0);
    try { await request('/api/mp/replay', { action }); }
    catch (error) { audio.pause(); stopAll(world); throw error; }
  }, false);
}
$('replay-play').addEventListener('click', () => replayAction('start'));
$('replay-pause').addEventListener('click', () => replayAction('pause'));
$('replay-restart').addEventListener('click', () => replayAction('restart'));
$('replay-mute').addEventListener('change', () => { $('replay-audio').muted = $('replay-mute').checked; });
$('replay-audio').addEventListener('loadedmetadata', () => {
  if (pendingAudioPosition !== null) setAudioPosition(pendingAudioPosition);
});
$('replay-audio').addEventListener('ended', () => { if (state?.input_mode === 'replay') stopAll(world); });
$('replay-audio').addEventListener('waiting', () => {
  if (state?.input_mode === 'replay' && state.replay?.playing && !busy) {
    replayAction('pause');
    notify('Playback paused while the audio buffers. Press Play recording to continue when it is ready.');
  }
});
document.addEventListener('visibilitychange', () => {
  if (document.hidden && state?.input_mode === 'replay' && state.replay?.playing && !busy) replayAction('pause');
});
$('replay-audio').addEventListener('error', () => {
  if (state?.input_mode === 'replay') notify('The recording could not be played. Check that the selected audio file is readable and supported by this browser.');
});

async function poll() {
  if (!busy) {
    const thisGeneration = generation;
    try {
      const packet = await request(`/api/mp/events${controlCursor.epoch === null ? '' : `?after=${controlCursor.cursor}`}`);
      if (thisGeneration !== generation) return setTimeout(poll, 100);
      if (!state || state.epoch !== packet.epoch || performance.now() - lastState > 500) {
        const next = await request('/api/mp/state');
        if (thisGeneration !== generation) return setTimeout(poll, 100);
        if (next.epoch !== packet.epoch) return setTimeout(poll, 100);
        updateState(next); lastState = performance.now();
      }
      const batch = controlCursor.consume(packet, { skipBacklog: skipRecoveryBacklog });
      skipRecoveryBacklog = false;
      if (batch.reset) rebuildWorld();
      for (const control of batch.controls) if (applyControl(world, control)) showControl(control);
      if (state.input_mode === 'replay' && packet.replay) { state.replay = packet.replay; updateReplayState(packet.replay); }
      lastReply = performance.now(); disconnected = false;
      $('connection').textContent = state.input_mode === 'replay' ? 'Connected · audio file replay' : state.input_mode === 'demo' ? 'Connected · demo events' : 'Connected · live audio';
      $('connection').className = 'connected';
    } catch (error) {
      if (thisGeneration === generation) {
        if (performance.now() - lastReply > 1000) holdConnection();
        $('connection').textContent = 'Connection interrupted · movement held'; $('connection').className = 'offline';
      }
    }
  }
  setTimeout(poll, 100);
}

function holdConnection() {
  if (disconnected) return;
  stopAll(world); disconnected = true; skipRecoveryBacklog = true; awaitingFreshInput = true;
  $('last-input').textContent = 'Connection interrupted. Movement is held until a fresh input arrives after reconnection.';
  $('resultant').textContent = 'Connection hold · 0.00 m/s';
  if (state?.input_mode === 'replay') { $('replay-audio').pause(); replayNeedsRestart = true; }
}

function frame(now) {
  let dt = Math.min(0.1, Math.max(0, (now - lastFrame) / 1000)); lastFrame = now;
  if (world) {
    if (now - lastReply > 1000) holdConnection();
    const replay = state?.input_mode === 'replay';
    const replayRunning = !replay || (state.replay?.playing && !$('replay-audio').paused && !replayNeedsRestart);
    if (!paused && !disconnected && replayRunning) {
      while (dt > 1e-6) { const h = Math.min(0.02, dt); step(world, h); dt -= h; }
    }
    renderer?.render(world, now / 1000);
    renderScores();
    renderReplayProgress();
    const snakes = [...world.snakes.values()];
    if (world.won) setBanner(state.mode === 'cooperative' ? 'Room cleared!' : `${winners(world).map(playerName).join(' & ')} ${winners(world).length > 1 ? 'tie' : 'wins'}!`, 'Start a new round to play again.');
    else if (world.over) setBanner('Round over', 'All snakes have collided with themselves. Start a new round.');
    else if (paused) setBanner('Paused', 'Resume or press Space to continue.');
    else if (disconnected) setBanner('Waiting for the local server', 'Movement is held until a new control event arrives.');
    else if (replay && replayNeedsRestart) setBanner('Restart to synchronize playback', 'The sound and game need to start together. Use Restart, then Play recording.');
    else if (replay && state.replay?.ended) setBanner('Recording finished', 'Use Restart to replay the same audio and assigned direction.');
    else if (replay && !state.replay?.playing) setBanner(state.replay?.position > 0 ? 'Replay paused' : 'Ready to replay your recording', 'Press Play recording to hear the sound and watch the snake together.');
    else if (awaitingFreshInput) setBanner('Connection restored', 'Send a fresh clap group or keyword to resume.');
    else if (!snakes.some(s => s.started)) setBanner(state.mode === 'cooperative' ? 'Clap together to begin' : 'Say your keyword to begin', state.input_mode === 'demo' ? 'Use the simulated input controls on the right.' : state.mode === 'cooperative' ? 'Register player directions first.' : keywordHint());
    else setBanner(null);
  }
  requestAnimationFrame(frame);
}

async function load() {
  const [metaResponse, next] = await Promise.all([fetch(LEVEL_DIR + 'level3d.json'), request('/api/mp/state')]);
  if (!metaResponse.ok) throw new Error('The LiDAR level metadata could not be loaded.');
  const meta = await metaResponse.json();
  const responses = await Promise.all([fetch(LEVEL_DIR + 'voxels.bin'), fetch(LEVEL_DIR + meta.points.file)]);
  if (responses.some(response => !response.ok)) throw new Error('The LiDAR point cloud or voxel data is missing.');
  const [voxels, points] = await Promise.all(responses.map(response => response.arrayBuffer()));
  if (voxels.byteLength !== meta.voxel.nx * meta.voxel.ny * meta.voxel.nz || points.byteLength < meta.points.n * 13) throw new Error('The LiDAR level files are incomplete.');
  level = new Level(meta, new Uint8Array(voxels));
  renderer = createRenderer($('cv'), level, points);
  updateState(next); rebuildWorld(); poll(); requestAnimationFrame(frame);
}

// Deliberately read-only debug access for local integration checks.
window.multiplayerDebug = { get world() { return world; }, get state() { return state; }, get cursor() { return controlCursor.cursor; }, get lastControl() { return lastControl; } };
load().catch(error => { document.body.classList.add('fatal'); setBanner('Could not start the game', error.message); notify(error.message); console.error(error); });

// Renderer below reuses the original LiDAR Snake WebGL shaders and room format.

function createRenderer(canvas, level, pointBuffer) {
  const gl = canvas.getContext('webgl2', { antialias: true });
  if (!gl) throw new Error('This browser needs WebGL2 to display the LiDAR room.');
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
const PTS = prog(`#version 300 es
in vec3 aPos; in float aLab;
uniform mat4 uVP; uniform float uTime, uPt, uVH; uniform float uEat[64]; uniform vec3 uCtr[64];
out vec3 vCol;
void main() {
  int L = int(aLab + 0.5);
  vec3 p = vec3(aPos.x, aPos.z, -aPos.y);
  float size = uPt, h = aPos.z;
  if (L == 0) vCol = h < 0.06 ? vec3(0.20, 0.23, 0.28) : mix(vec3(0.28, 0.42, 0.58), vec3(0.78, 0.84, 0.92), clamp(h / 2.5, 0., 1.));
  else {
    float pulse = 0.5 + 0.5 * sin(uTime * 4.0 + float(L));
    vCol = mix(vec3(1.0, 0.55, 0.05), vec3(1.0, 0.88, 0.35), pulse);
    float e = uEat[L];
    if (e >= 0.0) { float k = clamp((uTime - e) / 0.6, 0., 1.);
      p = mix(p, uCtr[L] + vec3(0., 1.2 * k, 0.), k * k * (3. - 2. * k)); vCol = mix(vCol, vec3(0.45, 1.0, 0.65), k); size *= 1.0 - k; }
  }
  gl_Position = size > 0.0 ? uVP * vec4(p, 1.) : vec4(2., 2., 2., 1.);
  gl_PointSize = clamp(size * uVH / gl_Position.w, 1.0, 10.0);
}`, `#version 300 es
precision mediump float; in vec3 vCol; out vec4 o;
void main() { vec2 d = gl_PointCoord - 0.5; if (dot(d, d) > 0.25) discard; o = vec4(vCol, 1.); }`, ["aPos", "aLab"]);
const MESH = prog(`#version 300 es
in vec3 aPos; in vec3 aNrm; uniform mat4 uVP, uM; out vec3 vN;
void main() { vN = mat3(uM) * aNrm; gl_Position = uVP * uM * vec4(aPos, 1.); }`, `#version 300 es
precision mediump float; in vec3 vN; uniform vec4 uCol; uniform float uLit; out vec4 o;
void main() { float l = 1.0; if (uLit > 0.5) l = 0.4 + 0.6 * max(dot(normalize(vN), normalize(vec3(0.4, 1.0, 0.5))), 0.);
  o = vec4(uCol.rgb * l, uCol.a); }`, ["aPos", "aNrm"]);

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


  const nPts = level.meta.points.n;
  const xyz = new Float32Array(pointBuffer, 0, nPts * 3), labels = new Uint8Array(pointBuffer, nPts * 12, nPts);
  const pointsVAO = vao([[0, xyz, 3], [1, Float32Array.from(labels), 1]]);
  const eatTime = new Float32Array(64).fill(-1), centers = new Float32Array(64 * 3);
  for (const object of level.objects) if (object.id < 64) centers.set(G(object.center), object.id * 3);
  let pops = [];
  const rgb = hex => [1, 3, 5].map(i => parseInt(hex.slice(i, i + 2), 16) / 255);
  return {
    reset() { eatTime.fill(-1); pops = []; },
    render(world, time) {
      for (const event of world.events.splice(0)) {
        if (event.type === 'eat' && event.object < 64) eatTime[event.object] = time;
        if (event.type === 'pellet') pops.push({ pos: event.pos, t: time });
      }
      const dpr = Math.min(devicePixelRatio || 1, 2);
      const w = Math.max(1, Math.round(canvas.clientWidth * dpr)), h = Math.max(1, Math.round(canvas.clientHeight * dpr));
      if (canvas.width !== w || canvas.height !== h) { canvas.width = w; canvas.height = h; }
      gl.viewport(0, 0, w, h);
      gl.clearColor(0.055, 0.063, 0.08, 1); gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT); gl.enable(gl.DEPTH_TEST);
      const arena = level.meta.arena, span = Math.max(arena.half_x, arena.half_y) * 2;
      const pitch = 0.98, dist = span * 1.12 / Math.min(1, (w / h) / 1.3), look = [0, 0.4, span * 0.1];
      const VP = M4.mul(M4.persp(0.85, w / h, 0.1, 200), M4.lookAt([look[0], look[1] + dist * Math.sin(pitch), look[2] + dist * Math.cos(pitch)], look, [0, 1, 0]));
      gl.useProgram(PTS.p); gl.uniformMatrix4fv(PTS.u.uVP, false, VP);
      gl.uniform1f(PTS.u.uTime, time); gl.uniform1f(PTS.u.uPt, 0.035); gl.uniform1f(PTS.u.uVH, h * 1.2);
      gl.uniform1fv(PTS.u.uEat, eatTime); gl.uniform3fv(PTS.u.uCtr, centers);
      gl.bindVertexArray(pointsVAO); gl.drawArrays(gl.POINTS, 0, nPts);
      gl.useProgram(MESH.p); gl.uniformMatrix4fv(MESH.u.uVP, false, VP);
      const draw1 = (mesh, position, scale, color, lit = 1, ry = 0) => {
        gl.bindVertexArray(mesh.vao); gl.uniformMatrix4fv(MESH.u.uM, false, M4.model(position, scale, ry));
        gl.uniform4fv(MESH.u.uCol, color); gl.uniform1f(MESH.u.uLit, lit); gl.drawArrays(gl.TRIANGLES, 0, mesh.n);
      };
      const r = world.opts.radius;
      for (const snake of world.snakes.values()) {
        const base = rgb(colorOf(snake.id)), body = bodyPoints(snake, r * 1.1);
        body.forEach((position, i) => {
          const fade = 1 - 0.4 * i / Math.max(body.length, 2), radius = i ? r : r * 1.35;
          const color = snake.alive ? [...base.map(v => v * fade), 1] : [0.45, 0.32, 0.34, 1];
          draw1(SPHERE, G(position), [radius, radius, radius], color);
        });
      }
      for (const object of level.objects) {
        if (world.eaten.has(object.id - 1)) continue;
        const y = object.top_m + 0.35 + 0.06 * Math.sin(time * 3 + object.id);
        draw1(CUBE, G([object.center[0], object.center[1], y]), [0.16, 0.16, 0.16], object.reachable === false ? [0.6, 0.6, 0.6, 1] : [1, 0.78, 0.1, 1], 1, time * 1.5 + object.id);
      }
      const pr = world.opts.pelletRadius;
      for (const pellet of world.pellets) {
        draw1(SPHERE, G([pellet.pos[0], pellet.pos[1], pellet.pos[2] + 0.03 * Math.sin(time * 2.5 + pellet.id)]), [pr, pr, pr], [0.3, 0.95, 1, 1], 0);
      }
      gl.enable(gl.BLEND); gl.blendFunc(gl.SRC_ALPHA, gl.ONE_MINUS_SRC_ALPHA); gl.depthMask(false);
      for (const pellet of world.pellets) {
        draw1(SPHERE, G(pellet.pos), [pr * 1.8, pr * 1.8, pr * 1.8], [0.3, 0.95, 1, 0.18], 0);
        const radius = world.opts.pelletHitXY;
        draw1(SPHERE, G([pellet.pos[0], pellet.pos[1], 0.012]), [radius, 0.002, radius], [0.3, 0.95, 1, 0.18], 0);
        draw1(CUBE, G([pellet.pos[0], pellet.pos[1], pellet.pos[2] / 2]), [0.012, pellet.pos[2], 0.012], [0.3, 0.95, 1, 0.35], 0);
      }
      pops = pops.filter(pop => time - pop.t < 0.4);
      for (const pop of pops) {
        const t = (time - pop.t) / 0.4, radius = pr * (1 + 4 * t);
        draw1(SPHERE, G(pop.pos), [radius, radius, radius], [0.6, 1, 1, 0.5 * (1 - t)], 0);
      }
      for (const snake of world.snakes.values()) {
        const base = rgb(colorOf(snake.id)), head = snake.head, body = bodyPoints(snake, r * 1.1);
        draw1(CUBE, G([head[0], head[1], head[2] / 2]), [0.02, head[2], 0.02], [...base, 0.7], 0);
        body.forEach((p, i) => { const radius = (i ? r : r * 1.35) * 1.1; draw1(SPHERE, G([p[0], p[1], 0.01]), [radius, 0.002, radius], [0, 0, 0, 0.4], 0); });
        if (snake.started && snake.alive) for (let k = 1; k <= 6; k++) {
          const p = head.map((v, i) => v + snake.target[i] * k * 0.1);
          draw1(SPHERE, G(p), [0.025, 0.025, 0.025], [...base, 0.25 + 0.1 * k], 0);
        }
      }
      gl.depthMask(true); gl.disable(gl.BLEND);
    },
  };
}
