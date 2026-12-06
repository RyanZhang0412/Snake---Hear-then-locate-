# Acoustic Snake — multiplayer extension

This reference covers the two new multiplayer modes, their DSP/control path,
and optional recorded-audio replay. Start with [README.md](../README.md) for the
project overview, gameplay, complete 26-file extension map, and integration
provenance. The extension reuses the original capture/localization modules and
the complete unchanged 50-file `snake3d/` subtree from Ryan's `lidar-snake-3d` branch.

On the multiplayer branch, `app.py --multiplayer` delegates to the new runner.
The original calibration page gains a link only when the running server
advertises multiplayer support. The original root README is archived exactly
as [docs/README-original-main.md](README-original-main.md). Existing firmware and
imported level/engine files are reused without edits.

## Modes

| Mode | Players and ownership | Control |
| --- | --- | --- |
| Cooperative | Up to 10 registered people, one shared snake | Sum fixed direction vectors weighted by received clap RMS |
| Keyword competition | Four independent snakes in the same LiDAR room by default | Dragon, Rocket, Banana and Tiger identify players; each utterance's acoustic direction steers its snake |

The CLI/config values remain `cooperative` and `competitive`, respectively.
The existing **Original clap contest** is still available at `/snake` or with
`python app.py --game`; it is separate from these two new modes.

Keyword competition has no room sectors. A player's keyword keeps the same snake
identity after the player moves. Snakes share food and pellets and pass through
other players' snakes. Original self-collision remains enabled. Highest score
wins when the room's food-object completion condition is reached; ties are shown.

## Quick start / 快速启动

Run from the repository root with Python 3.10 or newer:

~~~bash
python -m pip install numpy
python app.py --multiplayer
~~~

Open http://127.0.0.1:8000/multiplayer if it does not open
automatically. On Windows, windows/Multiplayer-Demo.cmd runs the same command.
If port 8000 is occupied, use --port 0 and open the URL printed in the terminal.
Existing level files under snake3d/levels/hall_0807 must be present.

The page labels simulated input **DEMO · SIMULATED**. No microphone, speech model
or clap classifier is required. The demo supplies ten directions spaced 36°
apart. Select players, adjust their strength sliders and press **Send selected
claps**. **Equal opposites** verifies cancellation. Increase one opposing
player's strength to move toward that player.

Select **Keyword competition**, choose a keyword and direction, and send
the simulated command. Only that keyword's snake turns. To start in this mode:

~~~bash
python app.py --multiplayer --mode competitive
~~~

Demo controls pass through the same bridge, vector rules, event endpoint and
game control code as live input. They bypass sound classification and spatial
estimation; a successful demo is not a microphone separation measurement.

## Optional recorded-audio replay / 录音回放

Use a mono/stereo recording to test how recorded transient strength changes the
shared snake's speed. This is a Cooperative input/testing option, not a third
new game mode. It assigns one player's direction; it does not
estimate direction or identify ten people from a phone recording.

~~~bash
python app.py --multiplayer --audio-file "recording.wav" --replay-azimuth 90
~~~

The separate replay page opens automatically. Select **Play recording** to hear
the file and run the game together. **Pause** holds the sound and snake;
**Restart** resets the room and recording, then waits for Play again. On Windows,
drag a PCM WAV file onto **windows/Multiplayer-Replay.cmd**. WAV replay needs only NumPy;
M4A/MP3 and other compressed inputs also require FFmpeg and FFprobe on PATH and
browser support for the chosen media format. A portable PCM WAV is recommended.

Azimuth 0° is forward, 90° is right, 180° is backward and −90° is left;
`--replay-elevation` sets the assigned vertical angle. The default replay
direction is 90° right at elevation 0°. The live ten-player registration
configuration is not changed by replay.

The numeric detector uses RMS attacks, decay, broadband energy and spectral
flatness to find **transient candidates**. It does not run the live ML clap
classifier. Each candidate contributes its received RMS to the ordinary
cooperative bridge, with the same 350 ms grouping and strongest-event-per-player
rule. The default replay reference RMS is 0.12 (one player's 1 m/s contribution)
and can be changed with `--replay-reference-rms`. Relative event levels are
preserved; if decoding produces a peak above full scale, one global gain is
applied to the entire recording.

Between events the snake keeps its last heading and speed. Silence is not a
stop command. Obstacles can stop actual movement while the requested speed is
still positive. End of recording stops the snake. Keep the replay tab visible;
hidden tabs or media buffering pause playback. After a connection interruption,
use Restart to synchronize the sound and game. Use a single replay tab.

For a numerical analysis or a portable conversion without launching the game:

~~~bash
python -m multiplayer.mp_audio_file "recording.m4a" --analyze
python -m multiplayer.mp_audio_file "recording.m4a" --output replay_plan.json --write-wav recording.wav
~~~

These tools read local files only. Audio files and generated replay plans are
not part of the source-code update. The file replay tests the input-to-control
and game path; the eight-channel array, source separation and measured direction
still require synchronized hardware recordings or a live test.

## Live input / 实物运行

~~~bash
python -m pip install -r requirements-multiplayer.txt
python app.py --multiplayer --live --mode cooperative
~~~

windows/Multiplayer-Live.cmd is the Windows shortcut. Original ESP32 serial setup and
microphone wiring are reused. Explicit alternatives are:

~~~bash
python app.py --multiplayer --live --serial COM5
python app.py --multiplayer --live --host 192.168.1.100
~~~

Replace these example port/IP values with the actual device. Use either --serial
or --host. The --host option assumes capture was already started on that device.

For live keyword recognition, provide a local Vosk English model directory:

~~~bash
python app.py --multiplayer --live --mode competitive --speech-model models/vosk-model-small-en-us-0.15
~~~

That default model directory is detected automatically when present. Models are
not downloaded by this extension; installing Vosk alone does not install the
model. Missing dependency/model messages appear in the console and UI. New
keywords use Vosk; the original optional Snake Zipformer path stays unchanged.

`python multiplayer_app.py` remains supported as a direct entry point.
`multiplayer_app.main(argv=None)` also accepts the arguments forwarded by
`app.py --multiplayer`. Without that flag, `app.py` follows its original path.

### Cooperative registration

1. Open **array calibration** and wait for both microphone boards. Follow the
   original middle-plane reference calibration procedure.
2. Return to Cooperative mode and select **Register** for one player.
3. After listening begins, that player claps alone. A reliable localized clap
   stores the direction. Other players stay quiet.
4. Repeat for up to ten players. Fewer registered players can also play.
5. Keep the microphone assembly and players fixed during play. Re-register
   after moving. Directions too close to distinguish are rejected.
6. Clap together or within the configured 350 ms group. The vector sum sets
   heading and speed.

Live slots start unregistered unless explicit directions were supplied in the
config. Simulated positions are never silently used in live mode. Before
cross-board timing calibration, fitting uses independent planar boards and
labels elevation uncalibrated. Finish calibration and registration before a
3D-control demonstration.

Registrations last for the running server session. **New round** keeps them;
restarting the server starts a fresh session. Live input rejects demo injection.

## Cooperative algorithm

The original `/snake` contest chooses the direction group with the highest
average received onset RMS after its contest interval. The new Cooperative
mode instead combines registered directions. `RegisteredClapEstimator.estimate()`
in [multiplayer/multiplayer_core.py](../multiplayer/multiplayer_core.py) estimates per-player levels;
`combine_vectors()` applies the vector rule below. `MultiplayerBridge.receive_claps()`
and `advance_audio()` in [multiplayer/mp_bridge.py](../multiplayer/mp_bridge.py) implement sample-time
grouping and the classification watermark.

Internal array coordinates are [front, right, up]. For registered azimuth θ_i
and elevation φ_i:

~~~text
u_i = [cos(φ_i) cos(θ_i), cos(φ_i) sin(θ_i), sin(φ_i)]
a_i = gain_i × received_RMS_i / rms_reference
v   = sum_i (a_i × u_i)
direction = v / ||v||
speed = min(max_speed, ||v||)
~~~

The bridge swaps the first two components for the browser's [right, front,
up] convention. Default gain is 1, reference RMS is 0.02 and maximum speed is
1.8 m/s. One contribution at RMS 0.02 gives speed 1 m/s before clipping; RMS
0.01 gives 0.5 m/s.

These are received digital amplitudes relative to int32 full scale, not
calibrated sound-pressure levels at the person's hands. There is no
normalization by the total player strength. Doubling RMS doubles that player's
vector. PHAT scores and global display gain do not determine the magnitude.

The audio pipeline reuses original onset/classification and echo rejection,
then analyzes the 512-sample, eight-channel onset frame at 16 kHz (32 ms):

- Construct steering responses for registered directions.
- For sparse, well explained mixtures, fit regularized complex amplitudes and
  convert spectral energy into RMS.
- For dense overlaps, fit nonnegative spatial-covariance powers across four
  frequency bands within 1–6.5 kHz. A diffuse component models incoherent noise.
- Use the original phase/offset convention for cross-board correction; omit
  cross-board phase until calibration is available.

Dense fitting estimates powers; it does not reconstruct ten arbitrary
waveforms from eight channels. It assumes independent broadband claps and
sufficient spatial/frequency diversity. Coherent signals, reflections,
nearby directions and large loudness differences can defeat attribution.
Estimator diagnostics are displayed.

### Grouping and stopping

Sample indices define the 350 ms group. Each player contributes their strongest
estimated RMS within the group. Duplicate onset delivery does not add force.
Live group completion waits for an audio-classification watermark, preventing
late-delivered onsets from splitting merely because the UI polls or the worker
is delayed.

A near-zero resultant stops. The default dead zone is the greater of 0.03 and
3% of total contribution magnitude. Dense-fit uncertainty survives the bridge;
a resultant within 1.5 times the combined uncertainty radius stops with
**Resultant uncertain**. This is a conservative heuristic, not a calibrated
probability. Explicitly ambiguous attribution also stops existing motion.

After a successful group, the snake retains its heading and speed until the
next group, a cancellation, reset or disconnection. Only the new page sets
the original engine's minSpeed option to zero, allowing true stops.

## Keyword competition algorithm

The exact configured keyword, optionally preceded by "hey", determines player
ownership. For example, Dragon always chooses p1, wherever the speaker stands.
Keywords are commands, not voice identity: any speaker saying Dragon can
control p1. Players are not assigned to sectors of the room.
Reliable direction estimates from that same utterance determine steering.
Extra words, multiple player keywords, conflicting cleaned/raw recognition,
or an unstable direction are rejected.

Each accepted command steers its snake at a configurable speed (0.7 m/s by
default). Other snakes keep their own controls. This recognizer processes one
utterance at a time; simultaneous overlapping voices are not separated.

## Configuration and file map

config/multiplayer_config.json defaults to cooperation;
config/multiplayer_config_competitive.json defaults to Keyword competition. Both contain both
rosters. Use --config to select a file.

The exact 26-file extension list, modified original files, function-level
changes, and imported `snake3d/` provenance are in
[README.md](../README.md#7-file-and-code-change-map). The table below is a compact
reference by responsibility.

| New files | Purpose |
| --- | --- |
| multiplayer_app.py | Runner, capture hooks, local HTTP, capability snapshot and unchanged original-page serving |
| multiplayer/multiplayer_core.py | Registered-direction power/RMS fit and vector sum |
| multiplayer/multiplayer_speech.py | Keyword ownership and utterance-specific direction |
| multiplayer/mp_bridge.py | Registration, grouping, modes, cursors and sessions |
| multiplayer/mp_demo_sender.py | Hardware-free event sender |
| multiplayer/mp_audio_file.py | Local audio decoding, transient candidates and portable WAV conversion |
| multiplayer/mp_replay.py | Grouped recording timeline, playback state and HTTP byte ranges |
| multiplayer_config*.json | Rosters, keywords and thresholds |
| snake3d/multiplayer.html, .css, .js | New interface and multi-snake rendering |
| snake3d/multiplayer_rules.mjs | Snake control and event lifecycle |
| windows/Multiplayer-Demo.cmd, windows/Multiplayer-Live.cmd, windows/Multiplayer-Replay.cmd | Windows launchers |
| requirements-multiplayer.txt | Original live dependencies plus Vosk |
| tests/test_multiplayer*.py | DSP, speech, bridge, timing and HTTP regressions |
| tests/test_audio_file.py, tests/test_audio_replay.py | File decoding, transient detection, replay timing and media serving |
| snake3d/tests/test_multiplayer_rules.mjs | Frontend/game regressions |

No new firmware or hardware is needed.

`MultiplayerEngine.snapshot()` advertises `multiplayer_url: "/multiplayer"`
only on the new runner. Its `MultiplayerHandler.send_content()` adds exact
SHA-256 CSP allowances for inline scripts/styles in the unchanged original
`snake3d/index.html` and `hand3d.html`, plus their local WebSocket connection.
Line-ending normalization is included, and the static handler supplies the
appropriate MIME types for optional MediaPipe `.wasm` and `.task` assets.
Other pages keep the default policy. The new playable multiplayer interface
is `snake3d/multiplayer.html`; serving the original standalone page does not
connect its separate audio input to the multiplayer control bridge.

## Local API and command-line demo

The server binds to 127.0.0.1. POST requests take JSON and the header
X-Array-UI: local.

| Endpoint | Purpose |
| --- | --- |
| GET /api/mp/state | Roster, mode, enrollment, readiness and diagnostics |
| GET /api/mp/events?after=N | Ordered controls, cursor and session epoch |
| POST /api/mp/mode | Set cooperative or competitive |
| POST /api/mp/reset | Restart the round, retain directions |
| POST /api/mp/register | Arm one live player, or set a demo direction |
| POST /api/mp/demo | Demo-only clap batch or keyword |
| POST /api/mp/replay | File-replay start, pause or restart |
| GET /api/mp/replay-audio | The selected recording, with HTTP byte-range support |

Mode changes/resets create a new epoch. Old audio/recognition results cannot
enter a new session or newly armed registration. Stream loss sends stop
controls. The browser holds motion during an outage and rejects stale replay.
The extra multiplayer DSP is gated by an active multiplayer-page heartbeat.

With the server already in the appropriate mode:

~~~bash
python -m multiplayer.mp_demo_sender claps p1=.02 p6=.02
python -m multiplayer.mp_demo_sender claps p1=.03 p6=.01
python -m multiplayer.mp_demo_sender keyword snake --azimuth 90 --elevation 0
python -m multiplayer.mp_demo_sender reset
~~~

For another port, put --url http://127.0.0.1:PORT before the subcommand.

## Validation and limits

~~~bash
python -m unittest discover -s tests -v
node snake3d/tests/test_snake3d.mjs
node snake3d/tests/test_hand_direction.mjs
node snake3d/tests/test_multiplayer_rules.mjs
node --check web/ui.js
node --check snake3d/multiplayer.js
~~~

The test suite includes original behavior, linear amplitude scaling,
two-source fits, clock offsets, independent boards, dense ten-source mixtures,
noise, cancellation, uncertainty, duplicate onsets, timing, enrollment races,
keyword ownership, HTTP behavior, original HTML/CSP compatibility, and event
replay. Synthetic tests check their specified signal models; they do not
establish ten-person separation performance in a physical room.

The assembled integration passed **93 Python tests** with
`python -m unittest discover -s tests -q` (5.953 s). All three Node suites above
passed, as did syntax checks of `web/ui.js` and `snake3d/multiplayer.js`. Actual
CLI/HTTP smoke checks passed for the original app, original `--game`, new
Cooperative entry point, and new Keyword competition entry point.

A working browser was not available, so WebGL rendering and interactive
browser behavior remain unverified. Physical eight-channel microphone-array
tests and a local Vosk-model trial have not been performed. JavaScript syntax,
unit-test, and HTTP success do not establish real-room acoustic performance.
