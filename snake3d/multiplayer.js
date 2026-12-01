import { Level, step } from './snake3d.js';
import { createRenderer } from './multiplayer_renderer.js';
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
let menuOpen = true;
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

function updateMenu() {
  const ready = Boolean(world && state && !disconnected);
  const replay = state?.input_mode === 'replay';
  $('menu-start').disabled = busy || !ready;
  $('menu-start').textContent = replay ? 'Open recording' :
    world && [...world.snakes.values()].some(snake => snake.started) && !world.over ? 'Resume game' : 'Enter the arena';
  $('menu-input-badge').textContent = $('input-badge').textContent;
  $('menu-input-badge').className = $('input-badge').className;
  $('menu-status').textContent = busy ? 'Updating the game…' : !ready ? 'Connecting to the game service…' :
    replay ? 'Recording ready. Playback begins when you press Play recording.' :
    state.input_mode === 'demo' ? 'Demo ready. Try the game with simulated claps and keywords.' :
    state.status || 'Microphone mode. Calibrate the array and register players before playing.';
  $('menu-mode-description').textContent = replay ?
    'Play your recording with its assigned direction. Detected sound transients control the speed.' :
    state?.mode === 'competitive' ?
    `${state.players.length} players, ${state.players.length} snakes. Your keyword selects your snake; sound direction steers it. Collect the most food in the shared room.` :
    `${state?.players?.length || 'Up to 10'} players share one snake. Register your directions, then combine clap strengths to steer together. Equal opposing contributions stop the snake.`;
}

function setMenuOpen(open) {
  menuOpen = open;
  $('mode-menu').hidden = !open;
  document.body.classList.toggle('menu-open', open);
  document.querySelector('main').inert = open;
  document.querySelector('.topbar').inert = open;
  $('menu-open').setAttribute('aria-expanded', String(open));
  if (open) {
    updateMenu();
    if (!$('menu-start').disabled) $('menu-start').focus({ preventScroll: true });
  } else {
    if (window.matchMedia('(max-width: 720px)').matches) setControlsCollapsed(true);
    $('cv').focus({ preventScroll: true });
  }
}

function setControlsCollapsed(collapsed) {
  document.body.classList.toggle('controls-collapsed', collapsed);
  $('panel-toggle').setAttribute('aria-expanded', String(!collapsed));
  $('panel-toggle').textContent = collapsed ? 'Show controls' : 'Hide controls';
}

function openMenu() {
  if (state?.input_mode === 'replay' && state.replay?.playing) replayAction('pause');
  setMenuOpen(true);
}

function rebuildWorld() {
  if (!level || !state) return;
  world = makeMultiplayerWorld(level, state.mode, state.players, { pellets: 25, seed: 452 });
  renderer?.reset(); paused = false; $('pause').textContent = 'Pause'; scoreKey = '';
  awaitingFreshInput = false;
  lastControl = null; $('last-input').textContent = 'No control event yet.';
  $('resultant').textContent = 'Waiting for input'; renderScores();
  updateMenu();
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
  document.body.dataset.mode = state.mode;
  updateMenu();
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
  updateMenu();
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
$('menu-open').addEventListener('click', openMenu);
$('menu-start').addEventListener('click', () => { if (!busy && world && !disconnected) setMenuOpen(false); });
$('panel-toggle').addEventListener('click', () => {
  setControlsCollapsed(!document.body.classList.contains('controls-collapsed'));
});
function togglePause() {
  if (state?.input_mode === 'replay') { replayAction(state.replay?.playing ? 'pause' : 'start'); return; }
  paused = !paused; $('pause').textContent = paused ? 'Resume' : 'Pause';
}
$('pause').addEventListener('click', togglePause);
document.addEventListener('keydown', event => {
  if (event.key === 'Escape' && !busy && world && !disconnected) {
    event.preventDefault();
    if (menuOpen) setMenuOpen(false); else openMenu();
    return;
  }
  if (!menuOpen && event.code === 'Space' && !['INPUT', 'SELECT', 'TEXTAREA', 'BUTTON'].includes(document.activeElement.tagName)) { event.preventDefault(); togglePause(); }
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
      updateMenu();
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
  updateMenu();
}

function frame(now) {
  let dt = Math.min(0.1, Math.max(0, (now - lastFrame) / 1000)); lastFrame = now;
  if (world) {
    // A menu action deliberately pauses polling. Only a failed request marks
    // the connection lost; a slow frame or successful POST must not discard
    // the user's new control as a reconnect backlog.
    const replay = state?.input_mode === 'replay';
    const replayRunning = !replay || (state.replay?.playing && !$('replay-audio').paused && !replayNeedsRestart);
    if (!menuOpen && !busy && !paused && !disconnected && replayRunning) {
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
  renderer = createRenderer($('cv'), level, points, { colorOf });
  updateState(next); rebuildWorld(); poll(); requestAnimationFrame(frame);
}

// Deliberately read-only debug access for local integration checks.
window.multiplayerDebug = { get world() { return world; }, get state() { return state; }, get cursor() { return controlCursor.cursor; }, get lastControl() { return lastControl; }, get menuOpen() { return menuOpen; } };
load().catch(error => {
  document.body.classList.add('fatal'); setMenuOpen(false);
  setBanner('Could not start the game', error.message); notify(error.message); console.error(error);
});
