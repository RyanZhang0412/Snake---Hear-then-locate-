# Jetson Acoustic Sensor Box Protocol

The Jetson Orin Nano Super runs the dual-XVF3800 8-microphone array (ESP32 → SPI → Jetson) as a standalone Ethernet acoustic sensor appliance for the host PC running the 3D Snake game and LiDAR.

## 1. Ethernet Network Configuration

- **Jetson static IP**: `192.168.50.10/24` (deliberately outside Livox MID-360's `192.168.1.0/24` subnet).
- **Host PC Ethernet adapter**: set a static IP on `192.168.50.0/24`, e.g. `192.168.50.20`, subnet mask `255.255.255.0` (no gateway required).
- **Endpoints**:
  - **Real-time WebSocket (bidirectional)**: `ws://192.168.50.10:8765`
  - **HTTP API (CORS enabled)**: `http://192.168.50.10:8000`
    - `GET /api/acoustic` — latest acoustic telemetry snapshot
    - `GET /api/mode` / `POST /api/mode` — query or switch operating mode (POST requires header `X-Array-UI: local`)
    - `GET /api/state` — hardware diagnostics (boards, SPI drops, calibration)
    - `GET /` — calibration & diagnostics browser UI
    - `GET /snake3d/game.html?audio=ws://192.168.50.10:8765` — hosted game copy

Opening `snake3d/game.html` on the host PC:
```text
http://localhost:8000/game.html?input=audio&audio=ws://192.168.50.10:8765
```

---

## 2. Client → Jetson Commands (WebSocket JSON)

Send any JSON object as a WebSocket text frame to `ws://192.168.50.10:8765`. Jetson replies with a `{"type": "status", ...}` frame (or `{"type": "error", "error": "..."}`).

### Switch Operating Mode
```json
{"type": "set_mode", "mode": "solo"}
{"type": "set_mode", "mode": "cooperative"}
{"type": "set_mode", "mode": "competitive"}
```
`game.html` shorthand is also accepted natively (sent automatically on connect by `snake3d/game.html`):
```json
{"type": "set_mode", "players": 1}
{"type": "set_mode", "players": 2, "mp": "coop"}
{"type": "set_mode", "players": 2, "mp": "compete"}
```
Aliases: `"solo" | "single" | "continuous"`, `"cooperative" | "coop" | "bond"`, `"competitive" | "compete" | "duel"`.

### Register Players (for `cooperative` / Bond clap mode)
Clap-to-register (armed for 12 s; player claps once):
```json
{"type": "register", "player": 1, "action": "listen"}
```
Or direct angle placement (degrees clockwise from front, elevation `-90..90`):
```json
{"type": "register", "player": 1, "azimuth_cw_deg": 45.0, "elevation_deg": 0.0}
```

### Other Commands
- Query status: `{"type": "get_state"}`
- Start 5 s zero-elevation array calibration: `{"type": "calibrate"}`
- Audio tuning: `{"type": "set_audio", "trigger_input": "clap", "sensitivity": "high", "denoise": true}`
- Reset tracker & multiplayer state: `{"type": "reset"}`

---

## 3. Jetson → Client Messages (WebSocket JSON)

Coordinate frame matches `snake3d/AUDIO_API.md`:
- `azimuth_cw_deg`: `0°` = front (+Y into screen), clockwise seen from above (`90°` = right/+X, `180°` = back/-Y, `270°` = left/-X).
- `elevation_deg`: `0°` = level, `+90°` = straight up (+Z), `-90°` = straight down (-Z).
- `dir`: `[x_right, y_forward, z_up]` unit vector.

### A. `solo` mode (~8 Hz continuous + instant clap/speech)
```json
{
  "type": "acoustic",
  "mode": "solo",
  "timestamp": 1796027362.225,
  "source": "tracking",
  "calibrated": true,
  "azimuth_cw_deg": 30.0,
  "elevation_deg": 15.0,
  "dir": [0.483, 0.8365, 0.2588],
  "score": 0.62,
  "level": 0.54,
  "level_dbfs": -22.4,
  "noise_floor_dbfs": -41.5,
  "rms": 0.075858,
  "candidates": [
    {"azimuth_cw_deg": 30.0, "elevation_deg": 15.0, "dir": [0.483, 0.8365, 0.2588], "score": 0.62},
    {"azimuth_cw_deg": 210.0, "elevation_deg": 0.0, "dir": [-0.5, -0.866, 0.0], "score": 0.41}
  ]
}
```
When quiet or uncertain, `azimuth_cw_deg` and `dir` are omitted while `level`, `level_dbfs`, `rms`, and `candidates` continue streaming.

### B. `cooperative` mode (multi-player registered claps)
- Continuous background windows omit top-level steering fields (`dir`/`azimuth_cw_deg`/`level`) and carry raw telemetry (`level_dbfs`, `rms`, `candidates`).
- Verified registered-clap batches emit:
```json
{
  "type": "acoustic",
  "mode": "cooperative",
  "event": "coop_clap",
  "azimuth_cw_deg": 45.0,
  "elevation_deg": 0.0,
  "dir": [0.7071, 0.7071, 0.0],
  "speed": 0.92,
  "stop": false,
  "contributors": [
    {"player_id": "p1", "player": 1, "rms": 0.021, "confidence": 0.91},
    {"player_id": "p2", "player": 2, "rms": 0.014, "confidence": 0.88}
  ],
  "candidates": [...]
}
```

### C. `competitive` mode (keyword-owned 2–4 player snakes)
Default keywords (`config/multiplayer_config.json`): P1 = `snake`, P2 = `rocket`, P3 = `banana`, P4 = `tiger`.
- Continuous background windows omit steering fields so P2's voice never steers P1.
- Verified keyword hits emit directly with `"player": 1 | 2 | ...`:
```json
{
  "type": "acoustic",
  "mode": "competitive",
  "event": "keyword",
  "player": 2,
  "player_id": "p2",
  "keyword": "rocket",
  "confidence": 0.94,
  "azimuth_cw_deg": 270.0,
  "elevation_deg": 0.0,
  "dir": [-1.0, 0.0, 0.0],
  "speed": 0.7,
  "stop": false,
  "candidates": [...]
}
```

### D. `status` frame (sent on connect and after every control command)
```json
{
  "type": "status",
  "mode": "solo",
  "calibrated": true,
  "offset_samples": 1.066,
  "boards": [true, true],
  "ready": true,
  "clap_available": true,
  "speech_available": true,
  "registered_count": 0,
  "needs_registration": false,
  "keywords": {"p1": "snake", "p2": "rocket", "p3": "banana", "p4": "tiger"}
}
```
