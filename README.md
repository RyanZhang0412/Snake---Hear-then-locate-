# Hear, then Locate — Acoustic Snake

**English** | [简体中文](README.zh-CN.md)

An EECS 452 project that uses a dual-board microphone array to control Snake in a LiDAR-derived 3D room. This branch adds **two multiplayer modes**: cooperative control of one snake using clap-strength vectors, and keyword competition between independent snakes in the same room.

The microphone array supplies sound direction and received signal strength. The imported LiDAR map supplies the room geometry, obstacles, and food objects. The new playable interface is [snake3d/multiplayer.html](snake3d/multiplayer.html), served by the multiplayer runner at `/multiplayer`. It uses the existing 3D game engine; the original array/calibration page and original clap-contest page remain available.

| Start here | Documentation |
| --- | --- |
| Run and understand the two new modes / 新模式玩法与启动 | This README |
| 中文完整说明：文件改动、算法、玩法与启动 | [README.zh-CN.md](README.zh-CN.md) |
| Detailed algorithm, API, configuration, and replay / 算法与接口 | [MULTIPLAYER.md](MULTIPLAYER.md) |
| Original dual-board setup and calibration / 原版接线与校准 | [README-original-main.md](README-original-main.md) |
| Existing LiDAR room and game engine / 原版 3D 场景 | [snake3d/README.md](snake3d/README.md) |
| ESP32 firmware and microphone wiring | [firmware/esp32/README.md](firmware/esp32/README.md) |

## 1. What this branch contains

The integration combines three existing sources and adds a small entry-point connection:

| Source | Content and attribution |
| --- | --- |
| Ryan `main`, `b2d109b77cf7ad5765ec19eb6c50e36a2bda72ea` | Base array capture, localization, calibration UI, and original shared-snake clap contest. |
| Ryan `lidar-snake-3d`, `4eb2776f30641d5b62f3a3a0b2a96a335ca2b7ac` | The complete original `snake3d/` subtree: 50 files imported unchanged, including the engine, level assets, tools, and original documentation. This is existing team work, not new multiplayer authorship. |
| Boyu multiplayer extension, `1d2837f` | 26 extension files covering multiplayer DSP, control, WebGL UI, tests, launchers, and optional recorded-audio replay. They are itemized in [Section 7](#7-file-and-code-change-map). |
| This integration | Optional `app.py --multiplayer` dispatch, a capability-gated calibration-page link, matching launchers and mode names, and this documentation. |

These changes belong on the **multiplayer branch**. They do not require updating the source `main` or `lidar-snake-3d` branches. The original root README is preserved byte-for-byte as [README-original-main.md](README-original-main.md). [BRANCH_CHANGES.md](BRANCH_CHANGES.md) provides the exact integration manifest.

### Yiduo visual integration

The multiplayer page adopts Yiduo's brown-and-gold card menu, floating controls, and stylized 3D presentation. The visual source is `YiduoL/Acoustic-Snake`, published `game.html` at commit `b03da67a961ee16cec85731a83d50ca03dd84542`. [Yiduo's source page](https://github.com/YiduoL/Acoustic-Snake/blob/b03da67a961ee16cec85731a83d50ca03dd84542/game.html)

The entry point is `snake3d/multiplayer.html`. Choose **Cooperative** or **Keyword competition** in the card menu, then enter the game. Opening the menu holds movement, and the floating controls panel can be collapsed. `multiplayer.js` continues to use the existing HTTP state, event, registration, and mode APIs. The new `multiplayer_renderer.js` provides visual rendering through `reset()` and `render()`.

The existing Python DSP algorithms, source LiDAR map, and base game engine are reused as-is. Cooperative play supports up to ten registered player directions steering one shared snake through clap-vector synthesis. Keyword competition defaults to four independent snakes in one common room, with shared food and no room partitions. Self-collision ends a snake's run, and different snakes pass through one another. Yiduo's Duel tail-biting and swallowing rules are excluded from this visual integration.

| Run from the repository root | Command |
| --- | --- |
| Simulated demo | `python app.py --multiplayer` |
| Live cooperative play | `python app.py --multiplayer --live --mode cooperative` |

The online demo requires account access and uses explicitly labeled simulated inputs. Live microphone capture and DSP run on the local computer connected to the hardware. [Open the simulated online demo](https://acoustic-snake-multiplayer-boyu.boyujin747348.chatgpt.site)

Yiduo's existing GitHub Pages site has a separate publishing step. Updating this Ryan `multiplayer` branch does not automatically update that site.

Visual integration checks: the existing engine and multiplayer-rule checks pass, along with 9 HTTP tests and 8 audio-replay tests. Browser checks verified the real Python demo API, single-player clap steering, opposing-clap cancellation, keyword ownership, mode switching, pause, and collapsible controls. These checks use simulated inputs; physical-array accuracy and Raspberry Pi performance still require a hardware run.

## 2. Quick start

### Hardware-free demo

From the repository root, use Python 3.10 or newer:

```bash
python -m pip install numpy
python app.py --multiplayer
```

The browser opens the new 3D multiplayer page. The default address is `http://127.0.0.1:8000/multiplayer`; the terminal also prints the full page URL. If port 8000 is occupied, add `--port 0` and use the printed address. On Windows, double-click [Multiplayer-Demo.cmd](Multiplayer-Demo.cmd).

The demo is labeled **DEMO · SIMULATED**. It needs no microphone or speech model. Cooperative demo players have ten simulated directions spaced 36° apart; select players, adjust their strength sliders, and send a clap group. Try equal opposing strengths to stop the snake, then increase one side to move toward it. Switch to **Keyword competition** to simulate a keyword and its sound direction.

The demo exercises the control bridge, game rules, and rendering. It bypasses audio classification and source estimation, so it does not measure live microphone performance. The imported `snake3d/levels/hall_0807/` assets must be present.

### Live cooperative mode

```bash
python -m pip install -r requirements-multiplayer.txt
python app.py --multiplayer --live --mode cooperative
```

For an explicit device, add either `--serial COM5` or `--host 192.168.1.100`, replacing the example with the actual device. `--host` assumes capture has already started. The Windows shortcut is [Multiplayer-Live.cmd](Multiplayer-Live.cmd). Complete array calibration and individual player registration before playing; see [Section 5](#5-live-hardware-calibration-and-coordinates).

### Live keyword competition

Install the live dependencies above, then provide an extracted local Vosk model directory:

```bash
python app.py --multiplayer --live --mode competitive --speech-model models/vosk-model-small-en-us-0.15
```

The model is detected automatically at that default path when present. Installing the Python package does not install its model. Missing model/dependency messages appear in the console and UI.

Direct execution remains supported:

```bash
python multiplayer_app.py
python multiplayer_app.py --live --mode cooperative
python app.py --multiplayer --help
```

### Original entry points

```bash
python app.py
python app.py --live
python app.py --game
python app.py --live --game
```

Without `--multiplayer`, `app.py` retains its original capture/calibration/game path and flags. `/snake` is the **original shared-snake clap contest**, also linked from the new page. A Multiplayer link appears on the calibration page only when the running server advertises `multiplayer_url: "/multiplayer"`. The standalone original `snake3d/index.html` is an imported application; the new microphone-to-multiplayer connection is implemented in `snake3d/multiplayer.html`.

## 3. The two new modes

| Rule | Cooperative | Keyword competition |
| --- | --- | --- |
| CLI/config mode | `cooperative` | `competitive` |
| Players | Up to 10 registered directions | 4 players by default |
| Snakes | One shared snake | One independent snake per player |
| Player ownership | Registered acoustic direction | Spoken keyword: Dragon, Rocket, Banana, or Tiger |
| Heading | Sum of registered direction vectors weighted by estimated received clap RMS | Direction of the utterance that contains the keyword |
| Speed | Magnitude of the vector sum, capped at 1.8 m/s by default | Fixed 0.7 m/s by default |
| Room | One common LiDAR room | One common LiDAR room, shared food and pellets |
| Simultaneous input | Group claps within 350 ms; overlapping-source estimates are conditional | One utterance at a time; overlapping voices are not separated |

### Cooperative: combine the players' contributions

1. Calibrate the array, then register each player's direction using a solo clap.
2. Keep the array and players at their registered positions. Fewer than ten players can participate.
3. Players clap within a 350 ms group. The strongest estimated clap for each player contributes once to that group.
4. The shared snake moves along the resulting vector. Stronger received claps contribute more; opposing contributions can partially or completely cancel.
5. Collect food while coordinating turns, vertical motion, and speed. A successful command remains active until the next group, cancellation, reset, or connection loss; silence alone is not a stop command.

For example, equal front and right contributions produce a diagonal heading. Equal front and back contributions stop the snake. A front contribution twice as strong as the back contribution produces a forward resultant. Repeating one player's clap within the same group replaces their previous contribution only if it is stronger; it does not accumulate extra force.

### Keyword competition: one word chooses one snake

The default assignment is:

| Player | Say | Controlled snake |
| --- | --- | --- |
| p1 | **Dragon** or **Hey Dragon** | Dragon |
| p2 | **Rocket** or **Hey Rocket** | Rocket |
| p3 | **Banana** or **Hey Banana** | Banana |
| p4 | **Tiger** or **Hey Tiger** | Tiger |

Speak the assigned word from the direction in which that snake should move. The recognized keyword determines ownership, while the same utterance's acoustic direction determines steering. A player can move around the array without changing which snake their keyword controls. **There are no room sectors.** This is keyword-based ownership, not speaker authentication: anyone saying Dragon can command the Dragon snake.

All snakes compete for the same room's food and pellets. They pass through other players' snakes, while self-collision still ends that player's run. Each snake keeps its own heading, speed, and score. The highest score wins when the room's food-object completion condition is reached; ties are displayed. Speak in turns: the recognizer accepts one utterance at a time and rejects ambiguous keywords or unstable directions.

## 4. What changed from the original clap contest

The original `/snake` game selects one direction after comparing received clap levels. Cooperative control combines all accepted player contributions. Keyword competition gives different players independent snakes.

| Behavior | Original shared-snake clap contest | New cooperative mode |
| --- | --- | --- |
| Direction groups | Up to 4 per contest | Up to 10 registered players |
| Short grouping interval | About 340 ms | 350 ms, using audio sample indices |
| Multiple participants | Slow to 0.2× for a 1.8 s contest | Form one weighted vector from the group |
| Level rule | Average onset RMS within each direction group; highest average wins | Keep each player's strongest estimated RMS, then sum their weighted direction vectors |
| Opposing equal input | The original close-level tie rule keeps the previous direction | Near-zero resultant stops the shared snake |
| Motion strength | Existing contest speed rules | Resultant magnitude sets speed, with a cap and uncertainty stop |

In both systems, **RMS measures received audio amplitude**. A GCC-PHAT localization score is evidence for a direction, not a player's loudness. The software level-meter display gain also does not determine force.

### Cooperative DSP and control

`RegisteredClapEstimator.estimate()` in [multiplayer_core.py](multiplayer_core.py) analyzes the original pipeline's classified eight-channel onset frame. It constructs steering responses for the registered directions, estimates per-player signal levels, and passes those levels to `combine_vectors()`:

```text
u_i = [cos(elevation_i) cos(azimuth_i),
       cos(elevation_i) sin(azimuth_i),
       sin(elevation_i)]
a_i = player_gain_i * received_RMS_i / rms_reference
v   = sum(a_i * u_i)
heading = v / length(v)
speed   = min(max_speed, length(v))
```

The default reference RMS is 0.02, player gain is 1, and maximum speed is 1.8 m/s. One player at received RMS 0.02 contributes 1 m/s before clipping. Contributions are not normalized by their total strength. Received digital RMS is not calibrated sound pressure at a player's hands; distance and room acoustics affect it.

Sparse, well-explained mixtures use a regularized complex-amplitude fit. Dense overlaps use nonnegative spatial-covariance power fitting over four frequency bands within 1–6.5 kHz, with a diffuse-noise component. The dense estimator estimates source powers under an independent broadband-source model; it does not reconstruct ten arbitrary waveforms from eight microphones.

`MultiplayerBridge.receive_claps()` and `advance_audio()` in [mp_bridge.py](mp_bridge.py) group onsets by sample time and wait for the classification watermark. `combine_vectors()` stops for near-cancellation or excessive resultant uncertainty. Explicitly ambiguous attribution also stops motion. These conservative decisions are part of the control behavior, not a guarantee of ten-person separation in a real room.

## 5. Live hardware, calibration, and coordinates

The multiplayer extension reuses the current dual-board capture hardware and firmware. It adds no new hardware requirement. The existing setup delivers eight microphone channels at 16 kHz to the computer: USB serial starts/configures the ESP32, and Wi-Fi UDP carries the audio. The 3D game uses the imported LiDAR-derived room assets; this multiplayer path does not require a live LiDAR stream during play.

The current [array.json](array.json) specifies a **6.0 cm vertical separation** between microphone planes, a 66.6 mm microphone square, and aligned board orientations. Confirm that this matches the physical assembly and channel mapping. Use the [original setup instructions](README-original-main.md) and [firmware wiring guide](firmware/esp32/README.md) for the existing hardware procedure.

1. Start the live multiplayer runner and open **Array calibration** from the multiplayer page.
2. Wait for both boards and fresh audio. Allow the background estimate to settle.
3. Place a broadband sound source at the midpoint height between the boards. Run the original elevation-zero calibration for about five seconds.
4. Check front/mid-height, upper, and lower directions. Calibration is required before a reliable 3D-control demonstration.
5. For Cooperative mode, return to the multiplayer page, select **Register** for one player, wait for listening to begin, and have only that player clap. Repeat for the remaining players.
6. Keep players and array fixed afterward; re-register after movement. Directions closer than the configured minimum separation are rejected.

Live player directions begin unregistered unless explicitly supplied in the config; simulated positions are not silently reused. Calibration provides the cross-board timing correction. Before calibration, the estimator uses independent planar-board information and marks elevation uncalibrated. The localization path uses 12 within-board pairs before calibration and all 28 pairs after adding the 16 cross-board pairs. Calibration and reliable stream alignment remain necessary even when both boards are physically connected.

Registrations survive **New round** within a server session. Restarting capture requires checking calibration again; restarting the server starts a fresh registration session unless directions are configured explicitly.

| Convention | Values |
| --- | --- |
| Array/DSP vector | `[front, right, up]` |
| Browser/game control vector | `[right, front, up]` |
| Azimuth | 0° front, 90° right, 180° back, −90° left; clockwise seen from above |
| Elevation | Positive up, negative down |
| Conversion | `MultiplayerBridge._combine()` and `receive_keyword()` swap the first two components |

## 6. Honest limits and validation status

**Ten registered players is the supported roster size, not a measured guarantee that ten fully overlapping claps can always be attributed.** The estimator relies on distinct registered directions, sufficient spatial/frequency diversity, broadband events, and usable signal-to-noise ratio. Strong reflections, coherent signals, neighboring directions, large level differences, or incorrect geometry/calibration can make the result unreliable. Diagnostics and uncertainty stops are shown in the UI.

Keyword competition processes one utterance at a time. It does not separate overlapping speakers or infer personal identity from a voice. Neither demo inputs nor mono/stereo audio replay validate eight-channel localization.

The assembled integration passed **93 Python tests** with `python -m unittest discover -s tests -q` (5.953 s). All three Node suites listed below passed, along with syntax checks of `ui.js` and `snake3d/multiplayer.js`. Actual CLI/HTTP smoke checks passed for the original app, original `--game`, new Cooperative entry point, and new Keyword competition entry point. These checks cover control logic, source-fitting models, timing, registration, keyword routing, HTTP compatibility, replay, and game rules.

A working browser was not available for this integration, so WebGL rendering and interactive browser behavior remain unverified. Physical eight-channel microphone-array tests and a local Vosk-model trial have not been performed. Successful syntax, unit, and HTTP checks do not establish real-room acoustic performance.

Reproducible checks:

```bash
python -m unittest discover -s tests -v
node snake3d/tests/test_snake3d.mjs
node snake3d/tests/test_hand_direction.mjs
node snake3d/tests/test_multiplayer_rules.mjs
node --check ui.js
node --check snake3d/multiplayer.js
```

For live acceptance, check direction registration, a single clap's level-to-speed response, opposing-player cancellation, two-source attribution, background noise/reflections, and stream-loss stops. Increase concurrent players only after measuring the smaller cases. For keywords, check each word, the same word from multiple directions, rejected ambiguous phrases, and that only the intended snake turns.

## 7. File and code change map

### Existing root files modified by this integration

| File | Code or content changed | Result |
| --- | --- | --- |
| [app.py](app.py) | `main()` recognizes optional `--multiplayer` and delegates remaining arguments to `multiplayer_app.main(argv)` | One familiar entry point; the original path remains the default. |
| [index.html](index.html) | Adds an initially hidden Multiplayer link | Navigation from calibration when multiplayer is available. |
| [ui.js](ui.js) | Reads `snapshot.multiplayer_url` and reveals the link only for `/multiplayer` | The original runner does not advertise a dead multiplayer link. |
| [README.md](README.md) | Replaced with this project/integration guide | Explicit mode rules, provenance, launch commands, file map, and limits. |

[README-original-main.md](README-original-main.md) is a new exact archive of the original root README. Existing firmware, capture/localization modules, original `snake.js` contest, and the 50 imported `snake3d/` files are reused. The extension supplies separate adapters and UI files rather than rewriting the imported game engine.

### All 26 imported extension files

These files originate from the Boyu extension. During integration, the new runner accepts forwarded CLI arguments and advertises the multiplayer URL; the new Windows launchers use `app.py --multiplayer`; user-facing mode labels and this documentation use descriptive names.

| # | File | Key code / purpose |
| --- | --- | --- |
| 1 | [multiplayer_app.py](multiplayer_app.py) | `MultiplayerEngine.on_window()`, `_clap()`, `multiplayer_state()`, and `snapshot()` integrate capture; `multiplayer_handler_for()` serves local APIs; `main(argv=None)` runs demo/live/replay. |
| 2 | [multiplayer_core.py](multiplayer_core.py) | `RegisteredClapEstimator.estimate()`, `_sparse()`, and `_power()` estimate registered-source levels; `direction_vector()` and `combine_vectors()` implement the cooperative control law. |
| 3 | [mp_bridge.py](mp_bridge.py) | `MultiplayerBridge` manages registration, `receive_claps()`, `advance_audio()`, `receive_keyword()`, reset/session epochs, and event publication. |
| 4 | [multiplayer_speech.py](multiplayer_speech.py) | `KeywordRouter.match_result()`, `KeywordRecognizer.recognize()`, and `MultiplayerSpeechTrigger.recognize()` associate a whole keyword and its utterance direction. |
| 5 | [mp_demo_sender.py](mp_demo_sender.py) | `post()` and `main()` send simulated clap or keyword commands to a running demo server. |
| 6 | [mp_audio_file.py](mp_audio_file.py) | `decode_audio()`, `detect_transients()`, `build_replay_plan()`, and `write_pcm16_wav()` prepare optional local recording replay. |
| 7 | [mp_replay.py](mp_replay.py) | `replay_config()`, `compile_controls()`, `AudioReplay`, and `byte_range()` synchronize recording playback and cooperative controls. |
| 8 | [multiplayer_config.json](multiplayer_config.json) | Default Cooperative mode; both rosters, grouping, gains, speed limits, registration, and recognition thresholds. |
| 9 | [multiplayer_config_competitive.json](multiplayer_config_competitive.json) | Same configuration structure, with Keyword competition selected initially. |
| 10 | [requirements-multiplayer.txt](requirements-multiplayer.txt) | Includes the original live requirements and Vosk. Demo needs only NumPy. |
| 11 | [Multiplayer-Demo.cmd](Multiplayer-Demo.cmd) | Windows launcher for `python app.py --multiplayer`. |
| 12 | [Multiplayer-Live.cmd](Multiplayer-Live.cmd) | Windows launcher for `python app.py --multiplayer --live`. |
| 13 | [Multiplayer-Replay.cmd](Multiplayer-Replay.cmd) | Windows recording launcher; accepts a dropped audio path and assigns a replay direction. |
| 14 | [MULTIPLAYER.md](MULTIPLAYER.md) | Detailed operation, algorithms, API, configuration, and replay reference. |
| 15 | [snake3d/multiplayer.html](snake3d/multiplayer.html) | Playable page with the brown-and-gold card menu, floating controls, roster, registration, scores, diagnostics, demo, and replay controls. |
| 16 | [snake3d/multiplayer.css](snake3d/multiplayer.css) | Brown-and-gold styling, card menu, floating panels, responsive layout, and collapsed controls. |
| 17 | [snake3d/multiplayer.js](snake3d/multiplayer.js) | `updateState()`, `poll()`, and `frame()` connect the existing HTTP/mode APIs and game controls, manage menu movement holds and panel collapse, and call the separate renderer. |
| 18 | [snake3d/multiplayer_rules.mjs](snake3d/multiplayer_rules.mjs) | `findStarts()`, `makeMultiplayerWorld()`, `applyControl()`, `ControlCursor`, and `winners()` adapt the unchanged 3D engine. |
| 19 | [tests/test_multiplayer_core.py](tests/test_multiplayer_core.py) | Vector algebra, amplitude fitting, uncertainty, noise, calibration, and synthetic mixtures. |
| 20 | [tests/test_multiplayer_bridge.py](tests/test_multiplayer_bridge.py) | Registration, grouping, ownership, modes, reset, and event behavior. |
| 21 | [tests/test_multiplayer_timing.py](tests/test_multiplayer_timing.py) | Acquisition-time grouping, delayed classification, and registration/session races. |
| 22 | [tests/test_multiplayer_speech.py](tests/test_multiplayer_speech.py) | Whole-keyword matching, confidence rejection, phrase ambiguity, and utterance direction. |
| 23 | [tests/test_multiplayer_http.py](tests/test_multiplayer_http.py) | Endpoints, request validation, original-route compatibility, and original 3D HTML/CSP preservation. Static asset checks cover the game engine, controller, multiplayer rules, and new renderer with byte and JavaScript MIME verification. |
| 24 | [tests/test_audio_file.py](tests/test_audio_file.py) | Audio decoding, transient candidates, level preservation, and replay-plan creation. |
| 25 | [tests/test_audio_replay.py](tests/test_audio_replay.py) | Recording/control timing, pause/restart behavior, and media range serving. |
| 26 | [snake3d/tests/test_multiplayer_rules.mjs](snake3d/tests/test_multiplayer_rules.mjs) | Multi-snake world rules, controls, event cursors, stopping, and diagnostics. |

### File added for the visual integration

| File | Purpose |
| --- | --- |
| [snake3d/multiplayer_renderer.js](snake3d/multiplayer_renderer.js) | `createRenderer()`, `reset()`, and `render()` draw the LiDAR room, stylized snakes, food, and visual effects for the existing game world. Physics and input processing stay in the controller and game engine. |

In the new runner, `MultiplayerHandler.send_content()` computes exact SHA-256 Content Security Policy allowances for the unchanged inline scripts/styles in the original `/snake3d/index.html` and `hand3d.html`, accounting for browser line-ending normalization. It also permits their local WebSocket audio connection. The default policy for other pages is preserved. The static handler supplies the appropriate MIME types for `.wasm` and `.task` files when the original optional MediaPipe assets are installed. This serves the imported original HTML without rewriting its contents; it does not claim that the original standalone audio page is connected to the new multiplayer controls.

### Original code reused by the extension

`MultiplayerEngine` subclasses `Engine` from [app.py](app.py). The extension reuses [stream.py](stream.py) for acquisition, [localize.py](localize.py) for array geometry/localization, [sound_events.py](sound_events.py) for clap events, and [speech_events.py](speech_events.py) for utterance processing. [snake3d/multiplayer_rules.mjs](snake3d/multiplayer_rules.mjs) calls `createWorld()`, `addSnake()`, `setTarget()`, and `setSpeed()` from the imported [snake3d/snake3d.js](snake3d/snake3d.js).

The pre-existing 3D room/game files and all associated assets/tools remain credited to their original source. See [snake3d/README.md](snake3d/README.md) for their map construction and standalone game workflow.

## 8. Optional recorded-audio replay

Replay is an **input/testing option for Cooperative mode**, not a third new game mode. It can demonstrate how a local recording's transient strengths affect a snake, but mono/stereo recordings do not contain the eight synchronized array channels needed for the live direction estimator.

```bash
python app.py --multiplayer --audio-file "recording.wav" --replay-azimuth 90
```

The replay page starts sound and game together, with Play, Pause, and Restart controls. It detects transient candidates, assigns them to one configured direction, and applies the ordinary cooperative grouping/vector rules. Direction is assigned, not measured; the live clap classifier is not used. The default replay reference RMS is 0.12, distinct from the live reference of 0.02.

PCM WAV replay requires NumPy. Compressed formats also require FFmpeg/FFprobe on PATH and browser support; a PCM WAV is the most portable test input. For conversion or numerical analysis:

```bash
python mp_audio_file.py "recording.m4a" --analyze
python mp_audio_file.py "recording.m4a" --output replay_plan.json --write-wav recording.wav
```

Use a single visible replay tab. Silence retains the previous command; the recording's end stops the snake. Obstacles may stop actual movement even when the requested speed is nonzero. After a connection interruption, restart replay to synchronize sound and game. Full replay details and the local API are in [MULTIPLAYER.md](MULTIPLAYER.md).
