# Multiplayer Back End (`backend/multiplayer`)

`python app.py --multiplayer` starts `backend/multiplayer_app.py`, which serves both the main keyword-controlled game (`frontend/game.html`) and the earlier clap-and-replay test page (`frontend/multiplayer.html`). Live keyword Duel and Spoken Bond in `game.html` run through `backend/app.py` and `algorithms/native/xvf_core` (see [algorithms/native/README.md](../algorithms/native/README.md) and [ACOUSTIC_PROTOCOL.md](ACOUSTIC_PROTOCOL.md)). The sections below cover the Python `backend/multiplayer/` modules used by `multiplayer.html` and offline audio replay.

## Modes

- **Cooperative (`cooperative`)**: Up to 10 registered players steer one shared snake together. Each player claps from their registered spot, and the snake moves along the loudness-weighted vector sum of the claps in a 350 ms window.
- **Keyword competition (`competitive`)**: Up to 4 independent snakes in the same room. Default keywords in `config/multiplayer_config.json` are `snake` (p1), `rocket` (p2), `banana` (p3), and `tiger` (p4). Saying a keyword turns that player's snake toward the direction the voice came from, even if the player walks to another part of the room.

## Running without hardware (demo)

Run from `src/`:

```bash
python -m pip install numpy
python app.py --multiplayer
```

Open `http://127.0.0.1:8000/multiplayer` (or double-click `hardware\windows\Multiplayer-Demo.cmd` on Windows). Pass `--port 0` if port 8000 is busy. Level files are loaded from `mapping/levels/hall_0807/`.

In demo mode the page places 10 virtual players every 36 degrees. Pick a subset of players, set their clap sliders, and click **Send selected claps** to test vector addition or opposite-direction cancellation. Switch to **Keyword competition** (or start with `--mode competitive`) to send simulated keyword events to individual snakes.

You can also push demo events from the terminal while the server is running:

```bash
python -m backend.multiplayer.mp_demo_sender claps p1=.02 p6=.02
python -m backend.multiplayer.mp_demo_sender claps p1=.03 p6=.01
python -m backend.multiplayer.mp_demo_sender keyword snake --azimuth 90 --elevation 0
python -m backend.multiplayer.mp_demo_sender reset
```

Pass `--url http://127.0.0.1:PORT` before the subcommand if the server is on another port.

## Recorded audio replay

To drive the shared snake from transients in a mono or stereo recording at a chosen angle:

```bash
python app.py --multiplayer --audio-file "recording.wav" --replay-azimuth 90
```

On Windows you can drag a WAV file onto `hardware\windows\Multiplayer-Replay.cmd`. PCM WAV works with NumPy alone. Compressed files such as M4A or MP3 need `ffmpeg` and `ffprobe` on `PATH`.

Azimuth `0` is forward, `90` is right, `180` is back, and `-90` is left (`--replay-elevation` sets the vertical angle). `mp_audio_file.py` finds sharp broadband attacks and feeds their RMS into the same 350 ms grouping logic, with `--replay-reference-rms` (default `0.12`) mapped to `1 m/s` before speed clamping. Between attacks the snake keeps its last heading and speed until the recording finishes. Keep the replay tab visible while playing so browser tab throttling does not pause audio playback.

To inspect detected attacks or convert a recording to 16-bit WAV offline:

```bash
python -m backend.multiplayer.mp_audio_file "recording.m4a" --analyze
python -m backend.multiplayer.mp_audio_file "recording.m4a" --output replay_plan.json --write-wav recording.wav
```

## Live array input

```bash
python -m pip install -r requirements-multiplayer.txt
python app.py --multiplayer --live --spi --bind 0.0.0.0   # Jetson over SPI
python app.py --multiplayer --live --serial COM5          # ESP32 over USB serial + Wi-Fi
python app.py --multiplayer --live --host 192.168.1.100   # ESP32 already streaming UDP
```

Keyword mode looks for `models/vosk-model-small-en-us-0.15` automatically, or you can pass `--speech-model <dir>`.

### Registering players for clap cooperation

1. Calibrate the vertical board offset first on `/` (hold a steady sound halfway between the two boards for 5 s).
2. On the multiplayer page in Cooperative mode, click **Register** next to a player slot and have that player clap once while everyone else stays quiet.
3. Repeat for each player (slots closer than 12 degrees are rejected). If someone changes where they stand, register that slot again.
4. Clap together within a 350 ms window to steer the snake. **New round** keeps the registered directions for the current server session.

## How clap cooperation works

`RegisteredClapEstimator.estimate()` in `backend/multiplayer/multiplayer_core.py` takes each 512-sample (32 ms) 8-channel clap onset frame and estimates how loud each registered direction clapped:

- When a small number of sources explain at least 93% of the frame energy (`residual <= 0.07`), it solves a ridge-regularized complex least-squares waveform fit across the steering vectors.
- When more claps overlap, it falls back to a nonnegative least-squares fit on the spatial covariance across four sub-bands from 1 kHz to 6.5 kHz, plus an incoherent noise term. If the cross-board offset has not been calibrated yet, the two 4-mic boards are solved without cross-board phase.

`combine_vectors()` then sums the contributions in array coordinates `[front, right, up]`:

```text
u_i = [cos(el_i) cos(az_i), cos(el_i) sin(az_i), sin(el_i)]
a_i = gain_i * rms_i / rms_reference
v   = sum_i (a_i * u_i)
dir = v / ||v||
speed = min(max_speed, ||v||)
```

With default `gain = 1`, `rms_reference = 0.02`, and `max_speed = 1.8 m/s`, a single clap at `rms = 0.02` gives `1.0 m/s`. `mp_bridge.py` swaps the first two axes to `[right, front, up]` for the browser.

Sample timestamps group claps into 350 ms rounds, keeping only the strongest onset per player in that window. `advance_audio()` waits for the classifier watermark to pass the end of the 350 ms window before flushing, so processing jitter does not split simultaneous claps across two rounds. If the fit is marked ambiguous, or if the vector sum falls inside the dead zone (`max(0.03, 0.03 * total_weight)`) or below `1.5x` the combined uncertainty radius, the shared snake stops.

## How Python keyword routing works

`backend/multiplayer/multiplayer_speech.py` runs Vosk with a grammar restricted to the configured player words (plus an optional `"hey"` prefix) and `[unk]`. Every word in the phrase must clear `min_confidence` (default `0.65`), and if denoising is active both the beamformed stream and raw stream must agree on the player when both match. The direction comes from the tracked windows of that utterance. This Python path handles one speaker at a time (simultaneous speech is handled by `algorithms/native/xvf_core`).

## HTTP endpoints (`backend/multiplayer_app.py`)

`POST` endpoints expect JSON and the header `X-Array-UI: local`.

| Route | Description |
| --- | --- |
| `GET /api/mp/state` | Current mode, player roster, registration state, readiness, and status text |
| `GET /api/mp/events?after=N` | Control events after cursor `N`, latest per-snake state, and session epoch |
| `POST /api/mp/mode` | Switch between `cooperative` and `competitive` |
| `POST /api/mp/reset` | Start a new round while keeping registered player directions |
| `POST /api/mp/register` | Arm live clap registration for one player, or set an angle in demo mode |
| `POST /api/mp/demo` | Inject simulated claps or a keyword when running in demo mode |
| `POST /api/mp/replay` | `start`, `pause`, or `restart` file replay |
| `GET /api/mp/replay-audio` | Stream the replay audio file with HTTP byte-range support |

Mode switches and resets bump the session `epoch` so in-flight audio from an earlier round is ignored.

## Tests

From `src/`:

```bash
python -m unittest discover -s tests -q
node frontend/tests/test_snake3d.mjs
node frontend/tests/test_hand_direction.mjs
node frontend/tests/test_multiplayer_rules.mjs
```
