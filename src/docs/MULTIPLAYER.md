# Multiplayer Back End (`backend/multiplayer`)

`python app.py --multiplayer` starts `backend/multiplayer_app.py`, which hosts the 3D game (`frontend/game.html`), the exported LiDAR levels (`mapping/levels/`), and the multiplayer session state for Spoken Bond and Keyword Duel. Live two-talker separation runs in `algorithms/native/xvf_core` (see [algorithms/native/README.md](../algorithms/native/README.md) and [ACOUSTIC_PROTOCOL.md](ACOUSTIC_PROTOCOL.md)), while `backend/multiplayer/` handles player rosters, keyword routing, loudness-weighted vector addition, and simulated demo input.

## Modes

- **Spoken Bond (`cooperative`)**: Players steer one shared snake together by saying `"snake"` within a 0.5 s window (`BOND_WINDOW_S` in `backend/app.py`). Each voice contributes along its 3D direction weighted by utterance loudness. A speaker repeating `"snake"` within 35 degrees replaces their earlier entry, and opposing voices (`magnitude <= 0.25 * total_weight`) cancel so the snake keeps its current heading. Players can also arm fixed directions for 8 s each via `bond_register`.
- **Keyword Duel (`competitive`)**: Up to 4 independent snakes in the same room. Default keywords in `config/multiplayer_config.json` are `snake` (p1), `rocket` (p2), `banana` (p3), and `tiger` (p4). Saying a keyword turns that player's snake toward the direction the voice came from, with a 0.6 s per-player cooldown on the live C++ path (`0.35 s` in `multiplayer_config.json` on the Python path).

## Running without hardware (demo)

Run from `src/`:

```bash
python -m pip install numpy
python app.py --multiplayer
```

This opens `http://127.0.0.1:8000/snake3d/game.html` (or double-click `hardware\windows\Multiplayer-Demo.cmd` on Windows). Pass `--port 0` if port 8000 is busy. Level files are loaded from `mapping/levels/hall_0807/` (`?map=test`) and `mapping/levels/scene_1202/` (`?map=school`).

While the server is running in demo mode, you can push simulated Spoken Bond or Duel keyword events from the terminal and watch `game.html` respond over WebSocket:

```bash
python -m backend.multiplayer.mp_demo_sender bond p1=.02 p4=.02
python -m backend.multiplayer.mp_demo_sender bond p1=.02 p6=.02
python -m backend.multiplayer.mp_demo_sender keyword snake --azimuth 90 --elevation 0
python -m backend.multiplayer.mp_demo_sender reset
```

Pass `--url http://127.0.0.1:PORT` before the subcommand if the server is on another port.

## Live array input

```bash
python -m pip install -r requirements-multiplayer.txt
python app.py --multiplayer --live --spi --bind 0.0.0.0   # Jetson over SPI
python app.py --multiplayer --live --serial COM5          # ESP32 over USB serial + Wi-Fi
python app.py --multiplayer --live --host 192.168.1.100   # ESP32 already streaming UDP
```

Keyword mode looks for `models/vosk-model-small-en-us-0.15` automatically, or you can pass `--speech-model <dir>`.

1. Calibrate the vertical board offset once per venue on `/` or from the side panel in `game.html` (hold a steady sound halfway between the two boards for 5 s).
2. In `game.html`, choose **Two Players**, select **Duel** or **Bond**, pick **Microphones**, and select the **C++** pipeline for simultaneous speech (`Bond` switches to C++ automatically when `xvf_core` is built).
3. Optional in **Bond**: click `P1`..`P4` under **Register** and have each player say `"snake"` alone once within 8 s (at least 35 degrees apart) so beam separation listens only at those angles. Click **Clear** to return to blind two-talker search.

## Vector addition (`backend/multiplayer/multiplayer_core.py`)

`combine_vectors()` sums per-player contributions in array coordinates `[front, right, up]`:

```text
u_i = [cos(el_i) cos(az_i), cos(el_i) sin(az_i), sin(el_i)]
a_i = gain_i * rms_i / rms_reference
v   = sum_i (a_i * u_i)
dir = v / ||v||
speed = min(max_speed, ||v||)
```

With default `gain = 1`, `rms_reference = 0.02` (full-scale normalized RMS from `0` to `1`), and `max_speed = 1.8 m/s`, an entry at `rms = 0.02` gives `1.0 m/s`. Only the strongest entry per player in a batch is kept so duplicate triggers do not stack. If the sum falls inside the dead zone (`max(0.03, 0.03 * total_weight)`) or below `1.5x` the combined uncertainty radius, `stop` is set. `mp_bridge.py` swaps the first two axes to `[right, front, up]` for the browser.

## Python keyword routing (`backend/multiplayer/multiplayer_speech.py`)

When running on the Python capture path instead of `xvf_core`, `multiplayer_speech.py` runs Vosk with a grammar restricted to the configured player words (plus an optional `"hey"` prefix) and `[unk]`. Every word in the phrase must clear `min_confidence` (default `0.65`), and if denoising is active both the beamformed stream and raw stream must agree on the player when both match. The direction comes from the tracked windows of that utterance. Simultaneous speech is handled by `algorithms/native/xvf_core`.

## HTTP endpoints (`backend/multiplayer_app.py`)

`POST` endpoints expect JSON and the header `X-Array-UI: local`.

| Route | Description |
| --- | --- |
| `GET /api/mp/state` | Current mode, player roster, keywords, readiness, and status text |
| `GET /api/mp/events?after=N` | Control events after cursor `N`, latest per-snake state, and session epoch |
| `POST /api/mp/mode` | Switch between `cooperative` and `competitive` |
| `POST /api/mp/reset` | Start a new round while keeping registered player directions |
| `POST /api/mp/register` | Set a player's angle in demo mode |
| `POST /api/mp/demo` | Inject simulated Spoken Bond voices or a Duel keyword in demo mode |

Mode switches and resets bump the session `epoch` so in-flight audio from an earlier round is ignored.

## Tests

From `src/`:

```bash
python -m unittest discover -s tests -q
node frontend/tests/test_snake3d.mjs
node frontend/tests/test_hand_direction.mjs
node frontend/tests/test_multiplayer_rules.mjs
```
