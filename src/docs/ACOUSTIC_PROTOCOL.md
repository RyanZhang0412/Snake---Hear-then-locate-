# WebSocket and HTTP Acoustic Protocol

Wire format between `backend/app.py` (with `algorithms/native/xvf_core`) on the Jetson and `frontend/game.html` over Ethernet.

## Network setup

The Jetson uses static IP `192.168.50.10/24` so it stays clear of the Livox Mid-360 subnet (`192.168.1.0/24`). Give the laptop's Ethernet adapter an address on `192.168.50.0/24` such as `192.168.50.20` (mask `255.255.255.0`, no gateway needed).

Ports on the Jetson:
- `ws://192.168.50.10:8765` - bidirectional JSON WebSocket stream
- `http://192.168.50.10:8000` - HTTP endpoints (CORS enabled) and hosted web pages:
  - `GET /api/acoustic` - latest acoustic frame as JSON
  - `GET /api/mode` and `POST /api/mode` - read or change the active mode (`POST` needs header `X-Array-UI: local`)
  - `GET /api/state` - board status, SPI counters, and calibration state
  - `GET /` - array calibration and debug page
  - `GET /snake3d/game.html?audio=ws://192.168.50.10:8765` - game page served from the Jetson

If you host `game.html` locally on the laptop instead:

```text
http://localhost:8000/game.html?input=audio&audio=ws://192.168.50.10:8765
```

## Client-to-Jetson commands (WebSocket)

Send a JSON text frame on `ws://192.168.50.10:8765`. Every command returns a `{"type": "status", ...}` frame (or `{"type": "error", "error": "..."}`).

### Mode selection

```json
{"type": "set_mode", "mode": "solo"}
{"type": "set_mode", "mode": "cooperative"}
{"type": "set_mode", "mode": "competitive"}
```

`game.html` sends its menu state directly on connect, which is also accepted:

```json
{"type": "set_mode", "players": 1}
{"type": "set_mode", "players": 2, "mp": "coop"}
{"type": "set_mode", "players": 2, "mp": "compete"}
```

Accepted mode aliases: `solo` (`single`, `continuous`), `cooperative` (`coop`, `bond`), and `competitive` (`compete`, `duel`).

### Spoken Bond player registration (optional, C++ pipeline)

Arm a player slot (`0..3` for P1..P4) for 8 s while that player says `"snake"` once from their spot (at least 35 degrees from other registered players):

```json
{"type": "bond_register", "slot": 0}
```

Clear fixed player angles and return to blind two-talker voting:

```json
{"type": "bond_clear"}
```

(The separate `multiplayer_app.py` runner used by `multiplayer.html` also accepts `{"type": "register", ...}` with a 12 s window for its legacy clap mode.)

### Other commands

- `{"type": "get_state"}` - fetch current `status` frame
- `{"type": "set_pipeline", "pipeline": "cpp"}` - switch between `"cpp"` and `"python"` capture chains
- `{"type": "set_multi_source", "enabled": true}` - toggle two-talker separation in Duel
- `{"type": "set_mic_sensitivity", "level": 1}` - set C++ mic sensitivity (`0` normal, `1` high, `2` max)
- `{"type": "calibrate"}` - start 5 s middle-plane vertical calibration
- `{"type": "calibrate_undo"}` - restore the previous offset (within 1 minute of calibrating)
- `{"type": "restart_mic"}` - reset the ESP32 and re-init both XVF3800 boards
- `{"type": "set_audio", "trigger_input": "speech", "sensitivity": "high", "denoise": true}` - update Python audio settings
- `{"type": "reset"}` - reset direction tracker

## Jetson-to-client frames (WebSocket)

Angles follow `frontend/AUDIO_API.md`:
- `azimuth_cw_deg`: `0` is forward (+Y into the screen), increasing clockwise from above (`90` right, `180` back, `270` left).
- `elevation_deg`: `0` is level, `+90` is straight up (+Z), `-90` is straight down (-Z).
- `dir`: unit vector `[x_right, y_forward, z_up]`.

### `solo` frame (~8 Hz in Python, ~15.6 Hz in C++, plus immediate `"snake"` keyword events)

```json
{
  "type": "acoustic",
  "mode": "solo",
  "timestamp": 1796027418.642,
  "source": "tracking",
  "calibrated": true,
  "azimuth_cw_deg": 114.0,
  "elevation_deg": -6.0,
  "dir": [0.9085, -0.4045, -0.1045],
  "score": 0.417,
  "level": 0.463,
  "level_dbfs": -26.1,
  "noise_floor_dbfs": -43.0,
  "rms": 0.049545,
  "candidates": [
    {"azimuth_cw_deg": 114.0, "elevation_deg": -6.0, "dir": [0.9085, -0.4045, -0.1045], "score": 0.417},
    {"azimuth_cw_deg": 258.0, "elevation_deg": 9.0, "dir": [-0.9661, -0.2053, 0.1564], "score": 0.238}
  ]
}
```

When the room is quiet or no stable peak clears the threshold, `azimuth_cw_deg` and `dir` are left out so the snake keeps its current heading while `level`, `level_dbfs`, `rms`, and `candidates` still update.

### `cooperative` Spoken Bond frame (`event: "coop_word"`)

Background windows omit steering fields (`dir`, `azimuth_cw_deg`, `level`) while in `cooperative` mode. When players say `"snake"` within the 0.5 s Bond window on the C++ pipeline, `app.py` sums their loudness-weighted vectors (replacing an earlier entry if the same speaker repeats within 35 degrees) and sends:

```json
{
  "type": "acoustic",
  "mode": "cooperative",
  "timestamp": 1796027421.108,
  "source": "tracking",
  "calibrated": true,
  "azimuth_cw_deg": 73.4,
  "elevation_deg": -3.1,
  "dir": [0.9569, 0.2853, -0.0541],
  "level": 0.512,
  "level_dbfs": -24.6,
  "noise_floor_dbfs": -43.0,
  "rms": 0.058884,
  "candidates": [],
  "event": "coop_word",
  "keyword": "snake",
  "contributors": [
    {"keyword": "snake", "azimuth": 42.0, "elevation": -3.0, "share": 0.612},
    {"keyword": "snake", "azimuth": 126.0, "elevation": -3.0, "share": 0.388}
  ],
  "cancelled": false,
  "event_source": "native"
}
```

If opposing voices cancel (`magnitude <= 0.25 * total_weight`), `cancelled` is `true` and `azimuth_cw_deg` and `dir` are omitted so the snake keeps its current heading.

### `competitive` Duel keyword frame (`event: "keyword"`)

Default player words in `config/multiplayer_config.json` are `snake` (P1), `rocket` (P2), `banana` (P3), and `tiger` (P4). Background windows omit steering fields so one player's voice does not steer another player's snake, and `app.py` applies a 0.6 s per-player cooldown:

```json
{
  "type": "acoustic",
  "mode": "competitive",
  "timestamp": 1796027425.391,
  "source": "tracking",
  "calibrated": true,
  "azimuth_cw_deg": 243.0,
  "elevation_deg": 6.0,
  "dir": [-0.8861, -0.4515, 0.1045],
  "level": 0.488,
  "level_dbfs": -25.3,
  "noise_floor_dbfs": -43.0,
  "rms": 0.054325,
  "candidates": [],
  "player": 2,
  "event": "keyword",
  "player_id": "p2",
  "keyword": "rocket",
  "event_source": "native",
  "beam": 1
}
```

### `status` frame (sent on connect and after commands)

```json
{
  "type": "status",
  "mode": "solo",
  "input_mode": "live",
  "calibrated": true,
  "calibration": "calibrated",
  "offset_samples": 0.267,
  "boards": [true, true],
  "ready": true,
  "pipeline": "cpp",
  "native_available": true,
  "multi_source": true,
  "mic_sensitivity": 1,
  "clap_available": true,
  "speech_available": true,
  "ws_port": 8765
}
```
