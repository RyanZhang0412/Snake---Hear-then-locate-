# Code Layout and Team Split

`src/` is split into five folders matching how we divided the project across Team 3:

- `src/hardware/` and `design/` - Ruiyang Zhang (`zhryan@umich.edu`)
  ESP32 I2S-to-SPI and UDP firmware (`firmware/esp32/`), host SPI, serial, Wi-Fi, WebSocket, and C++ subprocess transport (`transport/`), Vosk and sherpa-onnx speech trigger integration (`speech/`), the calibration and diagnostics web page (`web/`), Jetson setup and Windows launch scripts (`scripts/`, `windows/`), wiring diagrams (`design/`), `config/array.json`, `config/snake_keywords.txt`, and `docs/ACOUSTIC_PROTOCOL.md`. Ruiyang also maintains the main server runtime in `backend/app.py` and the transport, calibration, and protocol unit tests (`test_spi_transport.py`, `test_wifi_format.py`, `test_linux_port.py`, `test_calibration_persistence.py`, `test_acoustic_feed.py`, `test_audio_preview.py`, plus `data/report_figures/fig_latency.png`).

- `src/algorithms/` and `src/backend/multiplayer/` - Boyu Jin (`boyujin@umich.edu`)
  GCC-PHAT and SRP 3D localization and direction tracking (`algorithms/localization/`), the C++ real-time pipeline and two-talker separation (`algorithms/native/` and `data/two_speaker_eval/`), and the multiplayer session engine, vector addition, and keyword routing (`backend/multiplayer/`, `backend/multiplayer_app.py`, `config/multiplayer_config*.json`, `docs/MULTIPLAYER.md`, `frontend/multiplayer_rules.mjs`). Also covers the localization and two-talker evaluation figures and multiplayer unit tests (`test_multiplayer_*.py`, `frontend/tests/test_multiplayer_rules.mjs`).

- `src/frontend/` (game) - Zhebin Jin (`zhebin@umich.edu`)
  The 3D Snake WebGL game (`game.html`), DOM-free game physics and collision rules (`snake3d.js`), standalone runner and mock sender (`run.sh`, `tools/fake_audio_server.py`), the game unit tests (`tests/test_snake3d.mjs`), and the game figure in `data/report_figures/`.

- `src/mapping/` and the camera hand-pointing input in `src/frontend/` - Yiduo Liu (`liuyiduo@umich.edu`)
  Livox Mid-360 + FAST-LIO point-cloud processing (`map/export_scene.py`, `map/export_level3d.py`, `map/floor.py`: RANSAC floor fit, moving-object removal, wall and food voxelization), the exported room levels (`levels/hall_0807/` and `levels/scene_1202/`), the raw scan (`data/scene_0807_20-40s.pcd`), and the LiDAR mapping figures (`fig_lidar_dynamic_removal.png`, `fig_map_preview.png`).
  MediaPipe hand pointing: 3D finger direction from hand keypoints (PCA line fit, One-Euro filter) and its region-wise calibration (`frontend/hand_tracker.js`, `frontend/hand_direction.js`, `frontend/hand3d.html`, `frontend/tools/calib_hand.py`), their unit tests (`frontend/tests/test_hand_direction.mjs`), and the finger-calibration figure (`fig_finger_calibration.png`).

Top-level deliverables (`README.txt`, `COPYRIGHT.txt`, `videos/VIDEO_LINKS.txt`, and `src/{README.md,OVERVIEW.txt,INSTALL.txt,USAGE.txt}`) are shared across the team.
