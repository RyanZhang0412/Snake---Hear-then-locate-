# native/xvf_core: the C++ device pipeline

A C++ counterpart of the Python capture chain, selectable at run time. `app.py` keeps the HTTP/WebSocket side;
switching the pipeline stops the Python capture thread (freeing the serial port, `/dev/spidev0.0` and the handshake
GPIO), starts `xvf_core`, and relays its output into the same WebSocket, so the game and the calibration page work
unchanged.

| Stage | Python (`audio/stream.py`, `audio/localize.py`, `audio/tracking.py`, `audio/speech_events.py`) | C++ (`xvf_core.cpp`) |
| --- | --- | --- |
| ESP32 start | serial DIAG / CONTROL / START, `SPIAUDIO 16` | same commands over termios |
| SPI receive | spidev + libgpiod, Python thread | spidev ioctl + GPIO chardev events, native thread |
| Window | 4096 samples, hop 2048 (128 ms) | 4096 samples, hop 1024 (64 ms), `--hop` |
| GCC-PHAT + SRP | numpy | same arithmetic; `native/parity_check.py` checks they agree |
| Keyword | wait for 256 ms of quiet, then decode the phrase (Vosk / sherpa) | streaming Vosk, fires when the word shows up in the partial result (`--kws-engine vosk`, default) or the streaming sherpa-onnx spotter (`--kws-engine sherpa`) |

Clap detection (YAMNet), the clap version of Bond and the multiplayer bookkeeping stay in Python. With the C++
pipeline: solo "snake", Duel keywords with two-talker separation, spoken Bond (optionally with registered players)
and the vertical calibration votes all come from xvf_core; see the sections below.

## Build (on the Jetson)

```bash
cd native
V=$PWD/../.venv/lib/python3.10/site-packages
cmake -S . -B build -DSHERPA_LIB_DIR=$V/sherpa_onnx/lib -DVOSK_LIB_DIR=$V/vosk
cmake --build build -j4
../.venv/bin/python parity_check.py build/xvf_core     # C++ vs Python on synthetic directions
```

`third_party/c-api.h` is sherpa-onnx's C API header for the installed version (v2.0.3); it must match the library.

## Switching

WebSocket: `{"type": "set_pipeline", "pipeline": "cpp" | "python"}`, or the Python / C++ buttons in the game's
sound panel. If `xvf_core` stops (e.g. it cannot start the ESP32), the engine falls back to Python.

## Messages (one JSON object per UDP datagram to 127.0.0.1:`--udp`)

- `{"t":"win", "source", "level_dbfs", "noise_floor_dbfs", "candidates", "direction"?, "lat":{"proc_ms","age_ms","hop_ms","window_ms"}}`
- `{"t":"event", "event":"speech", "keyword", "direction"|null, "windows", "lat":{"keyword_ms","decode_ms"}}`
- `{"t":"status", "boards", "gaps", "skips", "windows", "spi_crc_errors", "spi_queue_drops", ...}` every 250 ms
- `{"t":"log"|"fatal", ...}`

Latency fields, both pipelines: `proc_ms` = window processing time, `age_ms` = SPI read of the last packet in the
window to publication, `keyword_ms` = end of the keyword audio to the published event (Python: last active window
before the phrase was decoded; C++: the chunk that triggered the spotter).

## Why Vosk partials for the keyword

Measured on the Jetson with real speech (the keyword model's test recordings, word ends from a Vosk alignment):

| Engine | Delay after the word ends | CPU per 64 ms chunk |
| --- | --- | --- |
| sherpa-onnx KWS (zipformer, chunk 16) | 410-560 ms | ~5 ms |
| Vosk small-en, full vocabulary, partial result | 28-206 ms | a few ms |
| Vosk with a keyword-only grammar | fast, but other speech is forced onto the keyword | — |

The sherpa delay is the streaming model's chunk plus trailing blanks, so neither C++ nor a shorter hop removes it.

## Two talkers at once (Duel)

GCC-PHAT folds every frequency of a mic pair into one curve, so when two players speak together the louder one
hides the other. `MultiSource` works per time-frequency bin instead: in a 32 ms STFT frame most bins belong to a
single talker, so each coherent bin votes for one direction (5° azimuth grid). Up to two histogram peaks, at least
35° apart in azimuth, become beams. A slow 10 s copy of the histogram is subtracted so steady sources like fans
don't hold a beam. Per bin, a regularized least-squares fit of both steering vectors separates the talkers: each
output keeps its own direction and nulls the other one. Each output runs its own Vosk recognizer on the shared
model. The keyword picks the player and the beam gives the direction. When a beam first appears, the last 0.64 s
are replayed through it, so the first word isn't lost.

It's on only in the C++ pipeline, in Duel mode, with the cross-board calibration loaded. The game panel checkbox
"separate two talkers" or the WS command `{"type":"set_multi_source","enabled":false}` turns it off. xvf_core
takes `multi 0|1` on stdin; `win` messages then carry `beams`, and keyword events carry `beam`.

Offline check on two LibriSpeech clips placed with the array geometry plus a wall reflection:

    python native/multi_sim.py a.wav 45,10 b.wav 200,0 --start-b 0.3 --offset 0.66 -o /tmp/m.raw
    native/build/xvf_core --multitest /tmp/m.raw --offset 0.66 --vosk-model models/vosk-model-small-en-us-0.15 --words light,child

| case | mixture, one mic board | separated |
|---|---|---|
| 45° / 200°, same level | garbled | both sentences nearly word-perfect, keywords on the right beam |
| 40° apart | garbled | both mostly right; the second one degrades |
| one 10 dB quieter | the loud one only | loud one perfect, quiet one partly, its keyword still caught |
| one talker | fine | same as mono, second beam stays off |
| strong reflection, gain 0.8 | garbled | the second beam can lock onto the reflection |

Cost on the Orin Nano: about 6 ms of separation per 64 ms hop, plus the second recognizer. Every Vosk recognizer,
the mono one included, decodes on its own thread, so localization never waits for a slow result. Device latency
stays at about 13 ms median and under 20 ms max in solo, Duel and Duel with separation. xvf_core uses about 140% CPU
across its threads in Duel with separation. When it was all on one thread the backlog grew to 2.5 s. The array is only ~9.4 cm across, so below ~700 Hz both steering vectors are nearly
equal and the regularization leaves the mixture in both outputs. Talkers closer than ~35° in azimuth are one beam.

## Vertical angle calibration

The elevation depends on the boards' relative delay. With the source at the middle plane between the boards,
vertically matched mics are equidistant, so their GCC peak is that delay (`reference_offset`, same as
audio/localize.py; parity_check.py compares both). On stdin `calibrate`, xvf_core sends a `{"t":"vote","offset":x}` per
usable window for 5 s. The engine keeps the same median/support rule as the Python path, saves calibration.json,
and sends the new `offset` back. The game's sphere panel has the button. A fresh calibration can be undone for a
minute (`{"type":"calibrate_undo"}`), because one done without a source at board height silently ruins elevation.

## Spoken Bond (one snake, both players say the same word)

The cooperative mode needs no claps or registration on the C++ pipeline. Two-talker separation is on, and both
players say **"snake"** at the same time. Each separated "snake" is a force towards its speaker. The weight is how
loud the word was: the peak RMS of that separated output over the last 0.5 s before the AGC, sent as `rms` on the
event. app.py sums the words of the last second. A talker within 35° who repeats the word replaces their own earlier
force. It publishes `event: "coop_word"` with the resultant and the contributors with their shares. If the resultant
is under 25% of the total weight, the voices cancelled and the event has no direction, so the snake keeps its heading.

xvf_core doesn't de-duplicate words; the engine does, because only it knows the mode. In Duel the same keyword
again within 0.6 s is the same player, or their voice leaking into the other output. In Bond the same word on the
other output within 0.6 s at under 35% of the louder one's level is a leak, not a second player. The game switches
to the C++ pipeline by itself when Bond starts with microphones. The clap version still runs on the Python pipeline.

### Registered Bond players

Optional, up to 4 players: each one presses their P button in the panel and says "snake" alone. The blind search
finds that direction, and the engine keeps it, at least 35° from the others. xvf_core then gets
`fixed az,el;az,el;...`. Voting stops, and every frame is separated with one steering vector per registered
direction, with a K×K ridge least-squares per bin and K ≤ 4. Each output has its own recognizer thread.
`fixed none` and the Clear button go back to the blind search. While someone registers, the search is blind again,
since the new player has no beam yet. Offline, `--multitest ... --fixed "45,10;200,0"`:

| case | blind search | registered |
|---|---|---|
| 2 talkers, strong wall reflection 0.8 | second output mostly garbage | both mostly readable |
| 3 talkers, 45° / 165° / 285° | only 2 outputs | all three separated |
| 2 talkers, normal room | very good | same |
| registered 15° off | n/a | slightly worse, still usable |
| separation cost per 64 ms hop | ~7 ms | ~1.6–2 ms, no voting |

The Jetson has no RTC. After a reboot its clock can be behind the binary's mtime, and `cmake --build` then skips a
changed xvf_core.cpp. Deploy with `cmake --build native/build --clean-first`.
