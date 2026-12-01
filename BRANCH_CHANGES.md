# Multiplayer branch change manifest

This manifest compares the integration against Ryan's `main` at `b2d109b77cf7ad5765ec19eb6c50e36a2bda72ea`. It describes this branch's file changes; the `main` and `lidar-snake-3d` branch references are not updated.

## Summary

| Status relative to the base | Count |
| --- | ---: |
| Existing files modified | 4 |
| New extension files | 27 |
| Existing team 3D files imported unchanged | 50 |
| Added Chinese README, README archive, and this manifest | 3 |
| Existing files deleted | 0 |

The 50 3D files are existing Ryan/team work from `lidar-snake-3d` commit `4eb2776f30641d5b62f3a3a0b2a96a335ca2b7ac`. Importing them makes the room and engine available alongside the newer audio code. Their Git blob identities are listed below so they are distinguishable from the new multiplayer work.

The original 26 extension files originated in Boyu's `multiplayer-prototype` at `1d2837f4a8a19757797057e8f8fe88022a7a567f`. The visual integration adds `snake3d/multiplayer_renderer.js` as the 27th. See the [README code map](README.md#7-file-and-code-change-map) for the functions in each file.

## Yiduo visuals with Boyu's multiplayer controls

The visual source is [Yiduo's published game.html](https://github.com/YiduoL/Acoustic-Snake/blob/b03da67a961ee16cec85731a83d50ca03dd84542/game.html). Its warm point cloud, stone floor, cartoon lighting, outlines, and gems are adapted to the existing multiplayer world. The card menu and floating controls use the same brown-and-gold visual direction. Existing DSP, source maps, and the base `snake3d.js` engine retain their prior contents.

| File changed in this update | Concrete change |
| --- | --- |
| `snake3d/multiplayer_renderer.js` (new) | Independent WebGL2 renderer for the existing world; supports all current snake IDs, reset and resource disposal; uses the engine's object IDs for collected-object visuals. |
| `snake3d/multiplayer.html` | Card mode menu, floating HUD and controls, preserving registration, simulated inputs, recording replay, and original-game links. |
| `snake3d/multiplayer.css` | Brown-and-gold theme, full-window arena, responsive overlays, and foldable controls. |
| `snake3d/multiplayer.js` | Imports the renderer; connects both menus to the existing mode API; holds movement during menus and pending actions. An actual failed poll triggers the existing reconnect protection, so successful slow actions are not discarded as stale controls. |
| `tests/test_multiplayer_http.py` | Verifies all four JavaScript modules, including the new renderer, are served with matching content and JavaScript MIME. |
| `README.md`, `README.zh-CN.md`, `BRANCH_CHANGES.md` | Visual provenance, exact changed files, entry point, gameplay, and deployment distinction. |

Cooperative mode still combines up to ten registered clap directions into one shared snake. Keyword competition still routes a recognized word to its independent snake in the common room. The visual port does not add Duel tail-biting, swallowing, or room partitions. The separately published Yiduo GitHub Pages site is not changed by this branch update.

## Modified existing files

| File | Modification |
| --- | --- |
| [app.py](app.py) | main(): optional --multiplayer delegation; original path remains default. |
| [index.html](index.html) | One hidden navigation link from array calibration to the multiplayer page. |
| [ui.js](ui.js) | refresh(): show/hide that link based on the exact multiplayer_url capability. |
| [README.md](README.md) | Branch-specific file/code explanation, setup, gameplay, provenance, and verification. |

## Added extension files

| File | Origin |
| --- | --- |
| [mp_audio_file.py](mp_audio_file.py) | Boyu multiplayer extension; see README for its functions. |
| [mp_bridge.py](mp_bridge.py) | Boyu multiplayer extension; see README for its functions. |
| [mp_demo_sender.py](mp_demo_sender.py) | Boyu multiplayer extension; see README for its functions. |
| [mp_replay.py](mp_replay.py) | Boyu multiplayer extension; see README for its functions. |
| [multiplayer_app.py](multiplayer_app.py) | Boyu multiplayer extension; see README for its functions. |
| [multiplayer_config_competitive.json](multiplayer_config_competitive.json) | Boyu multiplayer extension; see README for its functions. |
| [multiplayer_config.json](multiplayer_config.json) | Boyu multiplayer extension; see README for its functions. |
| [multiplayer_core.py](multiplayer_core.py) | Boyu multiplayer extension; see README for its functions. |
| [multiplayer_speech.py](multiplayer_speech.py) | Boyu multiplayer extension; see README for its functions. |
| [Multiplayer-Demo.cmd](Multiplayer-Demo.cmd) | Boyu multiplayer extension; see README for its functions. |
| [Multiplayer-Live.cmd](Multiplayer-Live.cmd) | Boyu multiplayer extension; see README for its functions. |
| [Multiplayer-Replay.cmd](Multiplayer-Replay.cmd) | Boyu multiplayer extension; see README for its functions. |
| [MULTIPLAYER.md](MULTIPLAYER.md) | Boyu multiplayer extension; see README for its functions. |
| [requirements-multiplayer.txt](requirements-multiplayer.txt) | Boyu multiplayer extension; see README for its functions. |
| [snake3d/multiplayer_rules.mjs](snake3d/multiplayer_rules.mjs) | Boyu multiplayer extension; see README for its functions. |
| [snake3d/multiplayer.css](snake3d/multiplayer.css) | Boyu multiplayer extension; see README for its functions. |
| [snake3d/multiplayer.html](snake3d/multiplayer.html) | Boyu multiplayer extension; see README for its functions. |
| [snake3d/multiplayer.js](snake3d/multiplayer.js) | Boyu multiplayer extension; see README for its functions. |
| [snake3d/multiplayer_renderer.js](snake3d/multiplayer_renderer.js) | Visual adaptation of Yiduo's game.html to Boyu's existing multiplayer world. |
| [snake3d/tests/test_multiplayer_rules.mjs](snake3d/tests/test_multiplayer_rules.mjs) | Boyu multiplayer extension; see README for its functions. |
| [tests/test_audio_file.py](tests/test_audio_file.py) | Boyu multiplayer extension; see README for its functions. |
| [tests/test_audio_replay.py](tests/test_audio_replay.py) | Boyu multiplayer extension; see README for its functions. |
| [tests/test_multiplayer_bridge.py](tests/test_multiplayer_bridge.py) | Boyu multiplayer extension; see README for its functions. |
| [tests/test_multiplayer_core.py](tests/test_multiplayer_core.py) | Boyu multiplayer extension; see README for its functions. |
| [tests/test_multiplayer_http.py](tests/test_multiplayer_http.py) | Boyu multiplayer extension; see README for its functions. |
| [tests/test_multiplayer_speech.py](tests/test_multiplayer_speech.py) | Boyu multiplayer extension; see README for its functions. |
| [tests/test_multiplayer_timing.py](tests/test_multiplayer_timing.py) | Boyu multiplayer extension; see README for its functions. |

## Added documentation

| File | Purpose |
| --- | --- |
| [README.zh-CN.md](README.zh-CN.md) | Complete Chinese guide to the branch's setup, algorithms, two modes, file/code changes, and validation status; linked from the English README. |
| [README-original-main.md](README-original-main.md) | Exact archive of Ryan's base README; its Git blob remains `c5f4e7b75e43c481ed7a1bc8c197a6e256a1c6af`. |
| [BRANCH_CHANGES.md](BRANCH_CHANGES.md) | This complete branch manifest. |

## Existing 3D subtree imported unchanged

All paths below are additions relative to `main`, but are byte-identical to the corresponding source files in `lidar-snake-3d`. This includes the binary point cloud and collision voxels. No personal recording or generated demo video is included.

| Existing team file | Original Git blob SHA |
| --- | --- |
| [snake3d/.gitignore](snake3d/.gitignore) | `3b17eee6690d7b8270e671a7767242f96e0d934f` |
| [snake3d/AUDIO_API.md](snake3d/AUDIO_API.md) | `2e01a66fe1282e079c5b277bbc3c55804474bd0b` |
| [snake3d/data/scene_0807_20-40s.pcd](snake3d/data/scene_0807_20-40s.pcd) | `cf06060b66a128d4a1a362259d64db0f93d1d149` |
| [snake3d/docs/game_screenshot.png](snake3d/docs/game_screenshot.png) | `f9b55071cf1e8dd92eba21a3ab21048c267ee4aa` |
| [snake3d/docs/level_preview.png](snake3d/docs/level_preview.png) | `f4791d78f702b14d989f77294527ab5b276c2f11` |
| [snake3d/docs/scene_dynamic_removal.png](snake3d/docs/scene_dynamic_removal.png) | `5402871b4230830352e8044998c72ce9c05a31f3` |
| [snake3d/docs/slides/audio_gcc.png](snake3d/docs/slides/audio_gcc.png) | `5205d427de706a57b54b762aa163ddb552108c83` |
| [snake3d/docs/slides/audio_hw.png](snake3d/docs/slides/audio_hw.png) | `09118129381702deb316b35606d3e402eca0ebef` |
| [snake3d/docs/slides/audio_pipeline.png](snake3d/docs/slides/audio_pipeline.png) | `acbac43a2debb1c4d1c97df77617c1e8767438cc` |
| [snake3d/docs/slides/audio_pipeline.svg](snake3d/docs/slides/audio_pipeline.svg) | `bacb3cc7663647ca51966dfcfcc9a0e315212e14` |
| [snake3d/docs/slides/audio_srp.png](snake3d/docs/slides/audio_srp.png) | `7452524fde6df7796e9b87f10db1b46914cdbb7e` |
| [snake3d/docs/slides/calib_step1.png](snake3d/docs/slides/calib_step1.png) | `b5c509f713def50547cfaa1d554e71f0e013a02e` |
| [snake3d/docs/slides/calib_step2.png](snake3d/docs/slides/calib_step2.png) | `2f3ec33c9d314cacbd12eeba4da6a8134f68f757` |
| [snake3d/docs/slides/calib_step3.png](snake3d/docs/slides/calib_step3.png) | `e723168f6fd67a8cde5dfd9acdd9ce9dd1314575` |
| [snake3d/docs/slides/cam_bench.png](snake3d/docs/slides/cam_bench.png) | `92771cb83dc51af27bfe7502df7de8b0753000bb` |
| [snake3d/docs/slides/cam_calib.json](snake3d/docs/slides/cam_calib.json) | `21b5c68aa957e2a5cfed57ff75e4fc990971ae39` |
| [snake3d/docs/slides/cam_calib.png](snake3d/docs/slides/cam_calib.png) | `cec245d0217c87f9d79200e1276672472ee5efb9` |
| [snake3d/docs/slides/cam_game.png](snake3d/docs/slides/cam_game.png) | `8b7d91ee9d86caca9e18cb2b34c0b777829b82b9` |
| [snake3d/docs/slides/fig_dynamic.png](snake3d/docs/slides/fig_dynamic.png) | `ff2968bdc45c7cbc89a5aa54cf95690d6ef7d648` |
| [snake3d/docs/slides/fig_finger_fit.png](snake3d/docs/slides/fig_finger_fit.png) | `d05d0fa553ae3ab739c8ebaef4df0e89b2c27cbb` |
| [snake3d/docs/slides/fig_ground.png](snake3d/docs/slides/fig_ground.png) | `34d1e3f8d1b2c41fe6466904c03c82955435b67f` |
| [snake3d/docs/slides/fig_overview.png](snake3d/docs/slides/fig_overview.png) | `8383b3c70f89844ebbd80a2c15d9a641641acb19` |
| [snake3d/docs/slides/fig_overview.svg](snake3d/docs/slides/fig_overview.svg) | `f041721ea84567bcfb22c3085ad284729c93df6a` |
| [snake3d/docs/slides/fig_persistence.png](snake3d/docs/slides/fig_persistence.png) | `06dbb707aefb602ee3e3c0731bcf6d8a7896c84a` |
| [snake3d/docs/slides/fig_ransac.png](snake3d/docs/slides/fig_ransac.png) | `0041329af3d3fed209cf5581a2f8b59589d62f74` |
| [snake3d/hand_direction.js](snake3d/hand_direction.js) | `f6ac4fdf180b7a7a582b33d6814a5774e8e7dedc` |
| [snake3d/hand_tracker.js](snake3d/hand_tracker.js) | `6a53390962556a756f3ac190cd07ca63e922626d` |
| [snake3d/hand3d.html](snake3d/hand3d.html) | `457a330560e7e26b79a31ba1141289f987e0e679` |
| [snake3d/index.html](snake3d/index.html) | `dc3c800948b3bcf5cc55d529f47d88df836457f9` |
| [snake3d/levels/hall_0807/level3d.json](snake3d/levels/hall_0807/level3d.json) | `da6993c0ca2a50c50821ef0a1a7160bd2c89f7e4` |
| [snake3d/levels/hall_0807/points.bin](snake3d/levels/hall_0807/points.bin) | `fb4fcd94335b2e7503096771c83bb22c5fecd29b` |
| [snake3d/levels/hall_0807/preview.png](snake3d/levels/hall_0807/preview.png) | `f4791d78f702b14d989f77294527ab5b276c2f11` |
| [snake3d/levels/hall_0807/voxels.bin](snake3d/levels/hall_0807/voxels.bin) | `c197bd6aa53006752057b9aa1dd7e3b7b3d70709` |
| [snake3d/map/export_level3d.py](snake3d/map/export_level3d.py) | `a9b56aee0a87f05b8955da6f29c4e5dc2d6d87d6` |
| [snake3d/map/export_scene.py](snake3d/map/export_scene.py) | `9c898a67df2bdb8e22220d4eed51a8cc7245d31d` |
| [snake3d/map/floor.py](snake3d/map/floor.py) | `831884a6d84fd706355f3532960b1a50eff6255c` |
| [snake3d/map/make_slide_figures.py](snake3d/map/make_slide_figures.py) | `6a5215ec23d2bda798f717941614abae82233b4a` |
| [snake3d/README.md](snake3d/README.md) | `36e38005decb0c28bbd3a1f5e02408201b206fa5` |
| [snake3d/run.sh](snake3d/run.sh) | `288aef082b6f7e4e2aceaf6a4c702560c0ae9fa4` |
| [snake3d/snake3d.js](snake3d/snake3d.js) | `9d8fd41b79c08be08f01a8470471ebcd46f95c9c` |
| [snake3d/tests/test_hand_direction.mjs](snake3d/tests/test_hand_direction.mjs) | `d17d4461ba44e63ea7fc74b55ef9797668fbcd97` |
| [snake3d/tests/test_snake3d.mjs](snake3d/tests/test_snake3d.mjs) | `d347dae848b6c439de76eec4654b08075be1898f` |
| [snake3d/tools/calib_hand.py](snake3d/tools/calib_hand.py) | `ee3495c1fce5d29eff54aa426eefacd6ade19e2d` |
| [snake3d/tools/fake_audio_server.py](snake3d/tools/fake_audio_server.py) | `06df1fa0d8988bcd2a79f75ece840022783aa713` |
| [snake3d/tools/fetch_vendor.sh](snake3d/tools/fetch_vendor.sh) | `bd3209a9b48654d345b5cd408fbb81753da856d2` |
| [snake3d/tools/make_audio_figs.py](snake3d/tools/make_audio_figs.py) | `2e34a6df6ea7961dfd3d1b1bd247d5651fa87e16` |
| [snake3d/tools/make_calib_figs.py](snake3d/tools/make_calib_figs.py) | `d4a14208ee1c777e607f0f582ea9c97d4d48e18d` |
| [snake3d/tools/make_finger_fit_fig.py](snake3d/tools/make_finger_fit_fig.py) | `baa62ffd3296ce2e4b925406cf16ee9d4372c1ff` |
| [snake3d/tools/make_overview.py](snake3d/tools/make_overview.py) | `a9ceb3d4c130ddea9e736cd6ea7d2d13209e00f5` |
| [snake3d/vendor/mediapipe/SHA256SUMS](snake3d/vendor/mediapipe/SHA256SUMS) | `abc5f38f71da8a919bcdbc4db31326b3566ce8a3` |

## Source code boundaries

All other base files are retained, including ESP32 firmware, microphone geometry, audio transport, localization, event detection, original clap-contest rules, and the original launchers. The new `--multiplayer` entry creates the extension engine; it does not replace the default legacy path.

The cooperative control is `sum(weight_i * direction_i)` after per-player RMS estimation. It does not replace the original PHAT direction search with a scalar sum or use PHAT peak values as loudness. The keyword mode assigns each accepted utterance to one snake using its keyword and measured direction. The full rules and limitations are in the [README](README.md).

