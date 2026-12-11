# `algorithms/native/xvf_core`: C++ Device Pipeline

`xvf_core` replaces the Python capture and localization loop at run time when the C++ pipeline is selected. `backend/app.py` keeps the HTTP and WebSocket servers, stops the Python capture thread (releasing serial, `/dev/spidev0.0`, and the handshake GPIO), launches `xvf_core`, and forwards its UDP JSON packets to connected WebSocket clients.

| Stage | Python (`hardware/transport/stream.py`, `algorithms/localization/*`, `hardware/speech/*`) | C++ (`xvf_core.cpp`) |
| --- | --- | --- |
| ESP32 init | serial `DIAG`, `CONTROL`, `START`, `SPIAUDIO 16` | same serial commands via `termios` |
| SPI read | `spidev` + `libgpiod` in a Python thread | `spidev` ioctl + GPIO chardev events in a C++ thread |
| Window | 4096 samples, hop 2048 (128 ms) | 4096 samples, hop 1024 (64 ms, `--hop`) |
| GCC-PHAT + SRP | NumPy | identical math, checked against Python by `parity_check.py` |
| Keyword | wait for 256 ms of silence, then decode the segment | streaming Vosk partial results (`--kws-engine vosk`, default) or sherpa-onnx (`--kws-engine sherpa`) |

HTTP serving, WebSocket broadcasting, and Spoken Bond vector combining stay in Python (`backend/app.py` and `backend/multiplayer/`). Solo `"snake"`, Duel with two-talker separation, Spoken Bond keyword events, and vertical calibration votes all run inside `xvf_core`.

## Building on the Jetson

Run from `src/`:

```bash
cd algorithms/native
V=$PWD/../../.venv/lib/python3.10/site-packages
cmake -S . -B build -DSHERPA_LIB_DIR=$V/sherpa_onnx/lib -DVOSK_LIB_DIR=$V/vosk
cmake --build build -j4 --clean-first
../../.venv/bin/python parity_check.py build/xvf_core
```

`third_party/c-api.h` matches `sherpa-onnx` v2.0.3 in `.venv`. Use `--clean-first` after rebooting the Jetson because the board has no battery-backed RTC and its clock can come up behind an older build timestamp.

## Switching pipelines

Send `{"type": "set_pipeline", "pipeline": "cpp"}` (or `"python"`) on the WebSocket, or click **Python** or **C++** in the game's sound panel. If `xvf_core` exits unexpectedly, `app.py` falls back to the Python capture loop.

## UDP output packets (`127.0.0.1:--udp`)

- `{"t":"win", "source", "level_dbfs", "noise_floor_dbfs", "candidates", "direction"?, "lat":{"proc_ms","age_ms","hop_ms","window_ms"}}`
- `{"t":"event", "event":"speech", "keyword", "direction"|null, "windows", "lat":{"keyword_ms","decode_ms"}}`
- `{"t":"status", "boards", "gaps", "skips", "windows", "spi_crc_errors", "spi_queue_drops", ...}` every 250 ms
- `{"t":"log" ...}` and `{"t":"fatal" ...}`

Latency numbers reported in both pipelines: `proc_ms` is per-window compute time, `age_ms` is time from reading the last SPI packet of the window to publishing, and `keyword_ms` is time from the end of the spoken word to the emitted event.

## Why streaming Vosk partials are the default

Measured on the Orin Nano using the KWS test clips (ground-truth word ends from forced Vosk alignment):

| Engine | Delay after word end | CPU per 64 ms hop |
| --- | --- | --- |
| sherpa-onnx KWS (zipformer, chunk 16) | 410-560 ms | ~5 ms |
| Vosk small-en, full vocabulary, partial result | 28-206 ms | a few ms |
| Vosk restricted to a keyword-only grammar | fast, but maps unrelated speech onto the keywords | - |

The sherpa-onnx delay comes from its streaming chunk size plus required trailing blanks, so a faster C++ loop cannot shrink it.

## Two simultaneous talkers (Duel)

Standard GCC-PHAT collapses all frequencies into one correlation curve per mic pair, so a louder talker masks a quieter one. `MultiSource` works per STFT bin (32 ms Hann frame): most voiced bins are dominated by one talker, so each coherent bin votes on a 5-degree azimuth grid. Up to two histogram peaks at least 35 degrees apart become active beams, after subtracting a slow 10 s background histogram so steady fan noise does not pin a beam.

At each frequency bin, a ridge-regularized least-squares solve over both steering vectors keeps one talker and nulls the other. Each separated stream runs on its own Vosk thread, and when a new beam opens it replays the last 0.64 s of buffered audio so the start of a word is preserved.

Two-talker separation runs in the C++ pipeline during Duel (and Spoken Bond) once vertical calibration is loaded. `app.py` applies a 0.6 s per-player cooldown in Duel so a repeated partial or cross-beam echo does not trigger twice. Uncheck **separate two talkers** in the game panel or send `{"type":"set_multi_source","enabled":false}` to turn separation off (`multi 0` on `xvf_core` stdin).

Offline test from `src/` with two generated voice tracks and a wall reflection:

```bash
python algorithms/native/multi_sim.py a.wav 45,10 b.wav 200,0 --start-b 0.3 --offset 0.66 -o /tmp/m.raw
algorithms/native/build/xvf_core --multitest /tmp/m.raw --offset 0.66 \
    --vosk-model models/vosk-model-small-en-us-0.15 --words light,child
```

| Case | Raw 4-mic average | Separated |
| --- | --- | --- |
| 45 deg and 200 deg, equal level | garbled | both sentences readable, keywords on the right beams |
| 40 deg apart | garbled | both mostly right, second beam noisier |
| second talker 10 dB quieter | loud talker only | loud talker clean, quiet keyword still caught |
| single talker | clean | matches mono, second beam stays off |
| wall reflection at 0.8 gain | garbled | second beam can lock onto the reflection |

On the Orin Nano, separation adds about 6 ms per 64 ms hop (`~140%` CPU across threads in Duel with two decoders). Median window latency stays around 13 ms (under 20 ms max) because Vosk runs off the localization thread. Because the array is ~9.4 cm wide, steering vectors below ~700 Hz are nearly identical and talkers closer than ~35 degrees merge into one beam.

## Vertical calibration

Sending `calibrate` on `xvf_core` stdin emits `{"t":"vote","offset":x}` on each usable window for 5 s while a sound source is held halfway between the two boards. `app.py` applies the same median-and-support filter as Python, writes `config/calibration.json`, and pushes `offset <val>` back to `xvf_core`. `{"type":"calibrate_undo"}` reverts a bad calibration within 1 minute.

## Spoken Bond

In Spoken Bond on the C++ pipeline, both players say **"snake"** within 0.5 s. Each separated hit pushes along its speaker's beam weighted by peak pre-AGC RMS over the last 0.5 s, and a speaker repeating `"snake"` within 35 degrees replaces their own earlier entry. `app.py` combines the vectors and drops cross-beam leakage (a hit on the other output within 0.6 s below 35% of the louder stream's RMS). If the combined vector is under 25% of total weight, the two directions cancel and the snake keeps its current heading.

### Optional registered directions

Up to 4 players can click their `P1..P4` slot in the panel and say `"snake"` once from their spot (at least 35 degrees apart). `app.py` sends those angles to `xvf_core` (`fixed az,el;az,el`), replacing histogram voting with a fixed `K x K` ridge solve (`K <= 4`, ~1.6-2 ms per hop) that ignores strong wall reflections:

| Case | Blind voting | Fixed player angles |
| --- | --- | --- |
| 2 talkers, wall reflection 0.8 | second stream garbled | both streams readable |
| 3 talkers at 45, 165, 285 deg | capped at 2 beams | all 3 separated |
| 2 talkers, normal room | clean | same |
| player standing 15 deg off | - | slightly noisier, still usable |
