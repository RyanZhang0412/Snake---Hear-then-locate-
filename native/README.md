# native/xvf_core: the C++ device pipeline

A C++ counterpart of the Python capture chain, selectable at run time. `app.py` keeps the HTTP/WebSocket side;
switching the pipeline stops the Python capture thread (freeing the serial port, `/dev/spidev0.0` and the handshake
GPIO), starts `xvf_core`, and relays its output into the same WebSocket, so the game and the calibration page work
unchanged.

| Stage | Python (`stream.py`, `localize.py`, `tracking.py`, `speech_events.py`) | C++ (`xvf_core.cpp`) |
| --- | --- | --- |
| ESP32 start | serial DIAG / CONTROL / START, `SPIAUDIO 16` | same commands over termios |
| SPI receive | spidev + libgpiod, Python thread | spidev ioctl + GPIO chardev events, native thread |
| Window | 4096 samples, hop 2048 (128 ms) | 4096 samples, hop 1024 (64 ms), `--hop` |
| GCC-PHAT + SRP | numpy | same arithmetic; `native/parity_check.py` checks they agree |
| Keyword | wait for 256 ms of quiet, then decode the phrase (Vosk / sherpa) | streaming Vosk, fires when the word shows up in the partial result (`--kws-engine vosk`, default) or the streaming sherpa-onnx spotter (`--kws-engine sherpa`) |

Clap detection (YAMNet), calibration and the cooperative / competitive multiplayer logic stay in Python; with the
C++ pipeline the array runs in solo mode (continuous direction + "Snake").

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
