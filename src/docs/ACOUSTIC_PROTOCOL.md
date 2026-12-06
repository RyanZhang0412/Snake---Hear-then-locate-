# WebSocket and HTTP Acoustic Protocol

Wire format between `backend/app.py` on the Jetson and `frontend/game.html` (or any external client) over Ethernet.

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

### Player registration (for clap-based `cooperative` mode)

Arm live listening for 12 s so one player can clap from their spot:

```json
{"type": "register", "player": 1, "action": "listen"}
```

Or set a player's angle directly (clockwise from front, elevation `-90..90`):

```json
{"type": "register", "player": 1, "azimuth_cw_deg": 62.0, "elevation_deg": -5.0}
```

### Other commands

- `{"type": "get_state"}` - fetch current `status` frame
- `{"type": "calibrate"}` - start 5 s middle-plane vertical calibration
- `{"type": "calibrate_undo"}` - restore the previous offset (within 1 minute of calibrating)
- `{"type": "set_pipeline", "pipeline": "cpp"}` - switch between `"cpp"` and `"python"` capture chains
- `{"type": "restart_mic"}` - reset the ESP32 and re-init both XVF3800 boards
- `{"type": "set_audio", "trigger_input": "clap", "sensitivity": "high", "denoise": true}` - update audio settings
- `{"type": "reset"}` - reset direction tracker and current multiplayer round

## Jetson-to-client frames (WebSocket)

Angles follow `frontend/AUDIO_API.md`:
- `azimuth_cw_deg`: `0` is forward (+Y into the screen), increasing clockwise from above (`90` right, `180` back, `270` left).
- `elevation_deg`: `0` is level, `+90` is straight up (+Z), `-90` is straight down (-Z).
- `dir`: unit vector `[x_right, y_forward, z_up]`.

### `solo` frame (~8 Hz in Python, ~15.6 Hz in C++, plus immediate keyword or clap events)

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

### `cooperative` event frame

Background windows omit steering fields (`dir`, `azimuth_cw_deg`, `level`) while in `cooperative` mode. Completed clap batches (or Spoken Bond word pairs on the C++ path) send:

```json
{
  "type": "acoustic",
  "mode": "cooperative",
  "event": "coop_clap",
  "azimuth_cw_deg": 73.4,
  "elevation_deg": -3.1,
  "dir": [0.9569, 0.2853, -0.0541],
  "speed": 0.88,
  "stop": false,
  "contributors": [
    {"player_id": "p1", "player": 1, "rms": 0.019, "confidence": 0.89},
    {"player_id": "p2", "player": 2, "rms": 0.012, "confidence": 0.84}
  ],
  "candidates": []
}
```

### `competitive` keyword frame

Default player words in `config/multiplayer_config.json` are `snake` (P1), `rocket` (P2), `banana` (P3), and `tiger` (P4). Background windows omit steering fields so one player's voice does not nudge another player's snake:

```json
{
  "type": "acoustic",
  "mode": "competitive",
  "event": "keyword",
  "player": 2,
  "player_id": "p2",
  "keyword": "rocket",
  "confidence": 0.91,
  "azimuth_cw_deg": 243.0,
  "elevation_deg": 6.0,
  "dir": [-0.8861, -0.4515, 0.1045],
  "speed": 0.7,
  "stop": false,
  "candidates": []
}
```

### `status` frame (sent on connect and after commands)

```json
{
  "type": "status",
  "mode": "solo",
  "calibrated": true,
  "offset_samples": 0.267,
  "boards": [true, true],
  "ready": true,
  "clap_available": true,
  "speech_available": true,
  "registered_count": 0,
  "needs_registration": false,
  "keywords": {"p1": "snake", "p2": "rocket", "p3": "banana", "p4": "tiger"}
}
```
