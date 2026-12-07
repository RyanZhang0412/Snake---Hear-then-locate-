# Acoustic Snake: Hear, then Locate

EECS 452 project, Team 3. Two stacked XVF3800 boards form an 8-microphone array. The system hears **what** a
player says (the keyword picks the snake) and **where** it came from (the 3D direction steers it), in a snake game
set in a LiDAR scan of a real room.

```
2x XVF3800 ──I2S──> hardware/firmware/esp32 ──SPI──> backend/app.py (HTTP :8000, WebSocket :8765)
                                                      ├─ Python: hardware/{transport,speech} + algorithms/localization
                                                      └─ C++:    algorithms/native/xvf_core
                                                    Browser: http://<jetson>:8000/snake3d/game.html (frontend/ + mapping/)
```

| Read | For |
| --- | --- |
| [OVERVIEW.txt](OVERVIEW.txt) | what every folder and file does, theory of operation |
| [INSTALL.txt](INSTALL.txt) | wiring, firmware, Jetson setup, build, models |
| [USAGE.txt](USAGE.txt) | how to play, keys, side-panel controls |
| [algorithms/native/README.md](algorithms/native/README.md) | C++ pipeline, two-talker separation, calibration |
| [docs/ACOUSTIC_PROTOCOL.md](docs/ACOUSTIC_PROTOCOL.md) | WebSocket messages between Jetson and game |
| [docs/MULTIPLAYER.md](docs/MULTIPLAYER.md) | multiplayer back end, keyword routing, Spoken Bond |
| [docs/CONTRIBUTION_MAP.md](docs/CONTRIBUTION_MAP.md) | module layout and team ownership breakdown |
| [frontend/README.md](frontend/README.md) | game and LiDAR map pipeline |

## Quick start

```bash
cd src
pip install numpy && python app.py --multiplayer      # no hardware: simulated players
```

On the Jetson (see INSTALL.txt): `python app.py --multiplayer --live --spi --bind 0.0.0.0 --no-browser`,
then open `http://192.168.137.234:8000/snake3d/game.html`, choose **Microphones**, select the **C++** pipeline
and calibrate the vertical angle once per venue.

## Troubleshooting

| Symptom | Fix |
| --- | --- |
| Cannot ping the Jetson | Laptop adapter must be on 192.168.137.x; disconnect VPNs |
| No readings from the boards | ESP32 stuck: press **↻ Mic** in the game, or run `bash hardware/scripts/restart_mic.sh`; else replug the ESP32 USB |
| Left/right or front/back swapped | Set "USB-C faces players" to match the array placement |
| Elevation wrong | Recalibrate the vertical angle; check `config/array.json` matches the mount |
| C++ change has no effect | Rebuild with `cmake --build build --clean-first` (the Jetson clock can jump back) |
| C++ button grey, or falls back to Python | `algorithms/native/build/xvf_core` missing, or SPI/serial busy; see the `Native pipeline:` log line |

## Status and limits

- Measured on the Jetson: C++ pipeline 10-20 ms per window, no false triggers in a quiet room, C++ and Python
  localizers agree exactly (`algorithms/native/parity_check.py`).
- Simulation only: two or three simultaneous talkers, Bond vector sum (see `../data/two_speaker_eval`).
- The array is about 9.4 cm wide: talkers closer than about 35° are not separated, a much quieter talker can be
  missed, and strong reflections can take the second beam; registering player directions avoids the last one.
