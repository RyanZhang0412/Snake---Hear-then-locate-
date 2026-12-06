# Module Architecture & Team Ownership Map

This repository is organized into **5 core technical pillars** under `src/` (while preserving the top-level EECS 452 submission layout), mapped across all 4 Team 3 members:

| Pillar | Directory | Primary Owner |
| --- | --- | --- |
| **1. Low-Level Hardware, Comms & Speech Models** | `src/hardware/`, `design/`, `src/backend/app.py`, `src/config/array.json`, `src/config/snake_keywords.txt`, `src/docs/ACOUSTIC_PROTOCOL.md` | **Ruiyang Zhang (`zhryan@umich.edu`)** |
| **2. Acoustic Localization & DSP Algorithms** | `src/algorithms/`, `data/two_speaker_eval/` | **Boyu Jin (`boyujin@umich.edu`)** |
| **3. Game Back End (Runtime & Multiplayer)** | `src/backend/` (`app.py` = Ruiyang; `multiplayer_app.py`, `multiplayer/` = Boyu) | **Ruiyang Zhang & Boyu Jin** |
| **4. Game Front End & Visuals** | `src/frontend/` (main 3D game & visuals = Zhebin; `multiplayer.*` = Boyu) | **Zhebin Jin (`zhebin@umich.edu`)** (+ Boyu multiplayer UI) |
| **5. LiDAR / SLAM Mapping** | `src/mapping/` | **Yiduo Liu (`liuyiduo@umich.edu`)** |

---

## Per-Member Commit Ownership Breakdown

### 1. Ruiyang Zhang (`zhryan@umich.edu`) — Low-Level Hardware, Hardware-Software Comms, Speech Models & Deployment
- **Hardware design**: `design/` (`wiring.txt`, `parts_list.txt`, `jetson_esp32_spi_pinout.png`, `audio_hardware.png`, `audio_pipeline.png`, `system_overview.png`, `README.txt`)
- **ESP32 firmware**: `src/hardware/firmware/esp32/` (`main.c`, `wire_codec.h`, `CMakeLists.txt`, `sdkconfig.defaults`, `README.md`)
- **Hardware ↔ software transport**: `src/hardware/transport/` (`stream.py`, `acoustic_ws.py`, `native_pipeline.py`, `windows_wifi.py`, `mic_preview.py`)
- **Speech / keyword model testing & integration**: `src/hardware/speech/speech_events.py`, `src/config/snake_keywords.txt`
- **Main runtime server & calibration persistence**: `src/backend/app.py`, `src/app.py`, `src/config/array.json`, `src/requirements.txt`
- **Array calibration/diagnostic UI**: `src/hardware/web/` (`index.html`, `ui.js`, `sphere.js`, `style.css`)
- **Deployment & protocol docs**: `src/hardware/scripts/`, `src/hardware/windows/`, `src/docs/ACOUSTIC_PROTOCOL.md`
- **Unit tests & latency figure**: `src/tests/test_spi_transport.py`, `src/tests/test_wifi_format.py`, `src/tests/test_linux_port.py`, `src/tests/test_calibration_persistence.py`, `src/tests/test_acoustic_feed.py`, `src/tests/test_audio_preview.py`, `data/report_figures/fig_latency.png`

### 2. Boyu Jin (`boyujin@umich.edu`) — Top-Level Acoustic Algorithms (GCC-PHAT / SRP / Separation) & Multiplayer Back End
- **Python localization & DSP**: `src/algorithms/localization/` (`localize.py`, `tracking.py`, `spatial_claps.py`, `sound_events.py`, `yamnet.tflite`, `LICENSE-yamnet.txt`)
- **C++ fast DSP & multi-source separation**: `src/algorithms/native/` (`xvf_core.cpp`, `CMakeLists.txt`, `README.md`, `multi_sim.py`, `parity_check.py`, `third_party/c-api.h`)
- **Multiplayer back end & configs**: `src/backend/multiplayer/`, `src/backend/multiplayer_app.py`, `src/multiplayer_app.py`, `src/config/multiplayer_config.json`, `src/config/multiplayer_config_competitive.json`, `src/docs/MULTIPLAYER.md`, `src/requirements-multiplayer.txt`
- **Multiplayer UI & rules**: `src/frontend/multiplayer.html`, `src/frontend/multiplayer.js`, `src/frontend/multiplayer.css`, `src/frontend/multiplayer_rules.mjs`, `src/frontend/tests/test_multiplayer_rules.mjs`
- **Evaluation & algorithm tests**: `data/two_speaker_eval/`, `data/report_figures/fig_gcc_phat.png`, `fig_srp_map.png`, `fig_srp_detections.png`, `fig_tf_votes_two_talkers.png`, `fig_elevation_accuracy.png`, `fig_calibration.png`, `src/tests/test_multiplayer_bridge.py`, `src/tests/test_multiplayer_core.py`, `src/tests/test_multiplayer_http.py`, `src/tests/test_multiplayer_speech.py`, `src/tests/test_multiplayer_timing.py`, `src/tests/test_clap_echoes.py`, `src/tests/test_audio_file.py`, `src/tests/test_audio_replay.py`

### 3. Zhebin Jin (`zhebin@umich.edu`) — 3D Game Front End & Visuals
- **3D Snake browser game & visuals**: `src/frontend/game.html`, `src/frontend/snake3d.js`, `src/frontend/school.html`, `src/frontend/test.html`, `src/frontend/index.html`, `src/frontend/hand3d.html`, `src/frontend/hand_tracker.js`, `src/frontend/hand_direction.js`, `src/frontend/run.sh`, `src/frontend/AUDIO_API.md`, `src/frontend/README.md`, `src/frontend/.gitignore`, `src/frontend/docs/`, `src/frontend/tools/`, `src/frontend/vendor/`, `src/frontend/tests/test_snake3d.mjs`, `src/frontend/tests/test_hand_direction.mjs`
- **Game & camera UI figures**: `data/report_figures/fig_game.png`, `data/report_figures/fig_bond_sphere_panel.png`, `data/report_figures/fig_finger_calibration.png`

### 4. Yiduo Liu (`liuyiduo@umich.edu`) — LiDAR / SLAM Mapping & Level Generation
- **LiDAR / SLAM mapping pipeline**: `src/mapping/map/` (`export_scene.py`, `export_level3d.py`, `floor.py`)
- **Exported 3D levels**: `src/mapping/levels/hall_0807/`, `src/mapping/levels/scene_1202/`
- **Raw LiDAR point cloud**: `src/mapping/data/scene_0807_20-40s.pcd`
- **Mapping report figures**: `data/report_figures/fig_lidar_dynamic_removal.png`, `data/report_figures/fig_map_preview.png`

### Shared Course Deliverable Root Files
- `README.txt`, `COPYRIGHT.txt`, `videos/VIDEO_LINKS.txt`, `data/README.txt`, `src/README.md`, `src/OVERVIEW.txt`, `src/INSTALL.txt`, `src/USAGE.txt`, `src/docs/CONTRIBUTION_MAP.md`, `.gitignore`, `.gitattributes`, `src/backend/__init__.py`
