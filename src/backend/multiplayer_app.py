"""Acoustic Snake multiplayer server, using the original capture and game files.

Demo: python multiplayer_app.py
Live: python multiplayer_app.py --live --speech-model models/vosk-model-small-en-us-0.15
"""
import argparse
import base64
import hashlib
from http.server import ThreadingHTTPServer
import json
import mimetypes
from pathlib import Path
import re
import sys
import threading
import time
from urllib.parse import parse_qs, unquote, urlsplit
import webbrowser

_SRC_ROOT = Path(__file__).resolve().parents[1]
if str(_SRC_ROOT) not in sys.path:
    sys.path.insert(0, str(_SRC_ROOT))

from hardware.transport.acoustic_ws import normalize_player_id, player_number, resolve_mode
from backend.app import Engine, ROOT, handler_for, start_acoustic_feed
from algorithms.localization.localize import Localizer
from backend.multiplayer.mp_bridge import MultiplayerBridge, load_config
from backend.multiplayer.multiplayer_core import RegisteredClapEstimator
from backend.multiplayer.multiplayer_speech import KeywordRecognizer, MultiplayerSpeechTrigger
from algorithms.localization.sound_events import MODEL_TAIL
from hardware.speech.speech_events import KEYWORD_MODEL_NAME, MODEL_NAME
from algorithms.localization.tracking import SoundActivity


class _ClapTap:
    """Observe original classified onsets without changing ClapMonitor behavior."""

    def __init__(self, monitor, callback):
        self.monitor = monitor
        self.callback = callback

    def process(self, *args, **kwargs):
        events = self.monitor.process(*args, **kwargs)
        for kind, impulse, rise, sample in events:
            if kind in ("game", "weak_game"):
                self.callback(kind, impulse, sample)
        return events


class MultiplayerEngine(Engine):
    def __init__(self, mode, model, config, speech_model=None, keyword_model=None,
                 calibration_path=None):
        # The original keyword trigger remains in app.py. New keywords have
        # their own recognizer and do not mutate its global Snake grammar.
        super().__init__(mode, model, speech_model=speech_model,
                         keyword_model=keyword_model, calibration_path=calibration_path)
        self.mp = MultiplayerBridge(config, mode)
        self.mp_estimator = RegisteredClapEstimator(model.positions, config.get("estimator", {}))
        self.mp_speech = None
        self.mp_speech_error = None
        self.mp_speech_context = None
        self.mp_activity = SoundActivity()
        self.mp_phase = 0.
        self.mp_last_poll = 0.
        self.mp_frame_state = None
        self.mp_audio_context = None
        self.mp_completed_end = None
        self.mp_onset_floor = None
        self.mp_ws_cursor = self.mp.cursor
        self.replay = None
        if self.monitor is not None:
            self.monitor = _ClapTap(self.monitor, self._clap)
        if mode == "live" and speech_model is not None:
            try:
                recognizer = KeywordRecognizer(
                    speech_model, config["competitive"]["players"],
                    config["competitive"]["min_confidence"])
                self.mp_speech = MultiplayerSpeechTrigger(recognizer, model.positions)
            except (ImportError, OSError, RuntimeError, ValueError) as exc:
                self.mp_speech_error = str(exc)
                print("Multiplayer voice input unavailable:", exc, flush=True)
        elif mode == "live":
            self.mp_speech_error = "Provide a local Vosk model with --speech-model."

    def _is_mp_active(self):
        return (time.monotonic() - self.mp_last_poll <= 2.
                or self.state.get("acoustic_mode") in ("cooperative", "competitive"))

    def _telemetry_only_windows(self):
        return self.state.get("acoustic_mode") in ("cooperative", "competitive")

    def _force_clap_monitor(self):
        return (self._is_mp_active() and self.mp_frame_state is not None
                and self.mp_frame_state.get("mode") == "cooperative")

    def _flush_mp_to_ws(self):
        packet = self.mp.read_events(self.mp_ws_cursor)
        self.mp_ws_cursor = packet["cursor"]
        if self.acoustic_feed is None:
            return
        for ev in packet["events"]:
            direction = None if ev.get("stop") else {"dir": ev["dir"]}
            if ev.get("snake_id") == "shared" or packet.get("mode") == "cooperative":
                contributors = []
                for item in ev.get("contributors", ()):
                    entry = dict(item)
                    pnum = player_number(entry.get("player_id"))
                    if pnum is not None:
                        entry["player"] = pnum
                    contributors.append(entry)
                self._publish_acoustic(
                    direction=direction, speed=ev.get("speed"),
                    event="coop_clap", telemetry_only=False,
                    extra={
                        "stop": bool(ev.get("stop")),
                        "stop_reason": ev.get("stop_reason"),
                        "contributors": contributors,
                        "event_source": ev.get("source"),
                    },
                )
            else:
                snake_id = ev.get("snake_id")
                pnum = player_number(snake_id)
                self._publish_acoustic(
                    direction=direction, speed=ev.get("speed"),
                    player=pnum if pnum is not None else snake_id,
                    event="keyword", telemetry_only=False,
                    extra={
                        "player_id": snake_id,
                        "keyword": ev.get("keyword"),
                        "confidence": ev.get("confidence"),
                        "stop": bool(ev.get("stop")),
                        "event_source": ev.get("source"),
                    },
                )

    def _keyword_players(self):
        return {p["keyword"]: (p["id"], player_number(p["id"]) or i + 1)
                for i, p in enumerate(self.mp.rosters["competitive"]) if p.get("keyword")}

    def set_acoustic_mode(self, request):
        resolved = resolve_mode(request)
        with self.lock:
            self.state["acoustic_mode"] = resolved
        if resolved in ("cooperative", "competitive"):
            self.mp.set_mode(resolved)
            self.mp_ws_cursor = self.mp.cursor
        self._sync_native_multi()
        return self.ws_status()

    def ws_status(self):
        status = super().ws_status()
        mp = self.mp.snapshot()
        mode = status["mode"]
        status.update(
            players=mp["players"],
            registered_count=mp["registered_count"],
            registration=mp["registration"],
            epoch=mp["epoch"],
            mp_mode=mp["mode"],
            mp_status=mp["status"],
            mp_speech_available=self.mp_speech is not None,
            needs_registration=(mode == "cooperative" and mp["registered_count"] == 0),
            keywords={p["id"]: p["keyword"] for p in self.mp.rosters["competitive"]},
        )
        return status

    def handle_ws_command(self, request):
        cmd = str(request.get("type", "")).strip().lower()
        if cmd == "register":
            pid, _ = normalize_player_id(request.get("player_id", request.get("player")))
            if self.state.get("acoustic_mode") != "cooperative" or self.mp.mode != "cooperative":
                self.set_acoustic_mode("cooperative")
            if (request.get("action") == "listen"
                    or ("azimuth" not in request and "azimuth_cw_deg" not in request)):
                state = self.multiplayer_state()
                if not state["ready"] or not state["clap_available"]:
                    raise ValueError("Live clap input is not ready.")
                self.mp.arm_registration(pid)
            else:
                az = request.get("azimuth_cw_deg", request.get("azimuth"))
                el = request.get("elevation_deg", request.get("elevation", 0.))
                self.mp.register_manual(pid, az, el)
            return {**self.ws_status(), "_broadcast": True}
        if cmd == "reset":
            self.mp.reset()
            self.mp_ws_cursor = self.mp.cursor
            return super().handle_ws_command(request)
        if cmd == "demo":
            payload = request.get("payload") if isinstance(request.get("payload"), dict) else {
                k: v for k, v in request.items() if k != "type"
            }
            if "kind" in payload and "type" not in payload:
                payload = {**payload, "type": payload["kind"]}
            self.mp.demo(payload)
            self._flush_mp_to_ws()
            return {**self.ws_status(), "_broadcast": True}
        return super().handle_ws_command(request)

    def _clap(self, kind, impulse, sample):
        if not self._is_mp_active():
            return
        state = self.mp_frame_state
        if state is None or sample < self.mp_onset_floor:
            return
        current = self.mp.snapshot()
        if self._capture_context(current) != self._capture_context(state):
            return
        with self.lock:
            if self.deadline or not all(self.state["boards"]):
                return
            offset, phase = self.offset, self.mp_phase
            noise = self.noise_spectrum if self.state["denoise"] else None
        if state["mode"] != "cooperative":
            return
        if state["registration"] is not None:
            estimate = self.model.clap_direction(impulse, phase, offset, noise)
            # An armed slot is exclusively a registration; it never steers.
            self.mp.register_live_estimate(
                estimate, expected_epoch=state["epoch"],
                registration_token=state["registration"]["token"])
            return
        registered = self.mp.registrations()
        if not registered:
            self.mp.set_status("Register players individually before playing.")
            return
        try:
            result = self.mp_estimator.estimate(
                impulse, registered, phase=phase, offset=offset, noise=noise)
            contributions = result["contributions"]
            if kind == "weak_game":
                contributions = [item for item in contributions if item.get("confidence", 0) >= .55]
            # A UI mode/reset may happen while the fit is running.
            self.mp.receive_claps(contributions, sample, result.get("diagnostics"),
                                  expected_epoch=state["epoch"], wait_for_watermark=True)
        except (ValueError, RuntimeError) as exc:
            self.mp.set_status(f"Clap estimate rejected: {exc}")

    @staticmethod
    def _capture_context(state):
        registration = state["registration"]
        return state["epoch"], registration["token"] if registration is not None else None

    def on_window(self, window):
        audio, phase, origin = window
        # Capture ownership before any slow classifier work. A newly armed
        # registration must not claim an older onset waiting for MODEL_TAIL.
        state = self.mp.snapshot()
        context = self._capture_context(state)
        if context != self.mp_audio_context:
            self.mp_audio_context = context
            self.mp_onset_floor = (self.mp_completed_end if self.mp_completed_end is not None
                                   else origin + len(audio))
        self.mp_frame_state = state
        self.mp_phase = phase
        with self.lock:
            # Collect every verified onset, including mixtures whose strongest
            # single DOA is ambiguous, before the legacy one-peak publication.
            now = time.monotonic()
            if self._is_mp_active():
                self.game_until = now + 2.
        try:
            super().on_window(window)
        finally:
            self.mp_completed_end = origin + len(audio)
            self.mp_frame_state = None
        # ClapMonitor has emitted every eligible onset through this cutoff.
        # All callbacks run before advancing, so transport/compute jitter cannot
        # split two claps in the same 350 ms acquisition interval.
        self.mp.advance_audio(origin + len(audio) - MODEL_TAIL, expected_epoch=state["epoch"])
        self._flush_mp_to_ws()
        with self.lock:
            available = all(self.state["boards"]) and not self.deadline
            noise = self.noise_spectrum if self.state["denoise"] else None
            offset = self.offset
            context = (state["epoch"], self.tracker, offset, self.state["denoise"])
        voice = (state["mode"] == "competitive" and available and self.mp_speech is not None
                 and self._is_mp_active()
                 and origin >= self.mp_onset_floor)
        context = context if voice else None
        if self.mp_speech is not None and context != self.mp_speech_context:
            self.mp_speech.pause()
            self.mp_speech_context = context
        if voice:
            try:
                corr, levels, _ = self.model.measure(audio, noise)
                active = self.mp_activity.update(levels, sensitive=True) == "active"
                estimate = self.model.direction(corr, phase, offset) if corr is not None and active else None
                result = self.mp_speech.process(audio, origin, active, estimate, noise)
                if result is not None:
                    self.mp.receive_keyword(result, expected_epoch=state["epoch"])
                    self._flush_mp_to_ws()
            except (RuntimeError, ValueError) as exc:
                self.mp_speech_error = str(exc)
                self.mp_speech.close()
                self.mp_speech = None
                self.mp.stop_all("speech-error")
                self.mp.set_status(f"Voice input stopped: {exc}")

    def reset_reference(self):
        super().reset_reference()
        if hasattr(self, "mp"):
            self.mp.reset()
            self.mp_activity = SoundActivity()
            self.mp_completed_end = None
            self.mp_audio_context = None
            self.mp.set_status("Audio stream reset. Check calibration before continuing.")

    def start_reference(self):
        started = super().start_reference()
        if started:
            self.mp.reset()
            self.mp.set_status("Array calibration in progress. Keep player registration for later.")
        return started

    def multiplayer_state(self):
        self.mp_last_poll = time.monotonic()
        if self.replay is not None:
            replay = self.replay.poll()
            state = self.mp.snapshot()
            state.update(input_mode="replay", replay=replay, ready=True,
                         calibrated=False, boards=[False, False],
                         clap_available=False, speech_available=False,
                         status=replay["notice"], calibration="not_applicable",
                         diagnostics={"warnings": [
                             "Direction is assigned, not measured from this recording.",
                             "Detected transients are not ML-verified claps."]})
            return state
        original = self.snapshot()
        with self.lock:
            last_audio = self.last_audio
        ready = (self.mode == "demo" or all(original["boards"])
                 and time.monotonic() - last_audio <= 1. and original["calibration"] != "sampling")
        if self.mode == "live" and not ready:
            self.mp.stop_all("disconnect")
        state = self.mp.snapshot()
        state.update(
            ready=ready, calibrated=self.offset is not None,
            boards=original["boards"],
            clap_available=self.monitor is not None,
            speech_available=self.mp_speech is not None,
            speech_error=self.mp_speech_error,
            calibration=original["calibration"],
            array_status=original["status"],
        )
        if self.mode == "live":
            if not ready:
                state["status"] = "Waiting for both microphone boards and fresh audio."
            elif state["mode"] == "competitive" and self.mp_speech is None:
                state["status"] = self.mp_speech_error or "Voice recognizer unavailable."
            elif state["mode"] == "cooperative" and self.monitor is None:
                state["status"] = "Clap classifier unavailable. Check the live dependencies and yamnet.tflite."
        return state

    def snapshot(self):
        view = super().snapshot()
        # The unchanged legacy runner omits this capability, keeping the new
        # calibration-page link hidden when no multiplayer endpoints exist.
        view["multiplayer_url"] = "/multiplayer"
        return view

    def close_multiplayer(self):
        if self.mp_speech is not None:
            self.mp_speech.close()
        if self.speech is not None:
            self.speech.close()


def multiplayer_handler_for(engine):
    base = handler_for(engine)

    class MultiplayerHandler(base):
        def send_content(self, data, media, code=200):
            # These unchanged original 3D pages contain inline modules/styles.
            # Authorize only their exact trusted file contents, without making
            # the default policy for the calibration/multiplayer pages weaker.
            original_pages = {"/snake3d/index.html", "/snake3d/hand3d.html", "/snake3d/game.html"}
            if urlsplit(self.path).path not in original_pages or "text/html" not in media:
                return super().send_content(data, media, code)
            allowed = {"script": [], "style": []}
            html = data.decode("utf-8").replace("\r\n", "\n").replace("\r", "\n")
            for match in re.finditer(r"<(script|style)\b([^>]*)>(.*?)</\1\s*>",
                                     html, re.I | re.S):
                kind, attributes, body = match.groups()
                if kind.lower() == "script" and re.search(r"\bsrc\s*=", attributes, re.I):
                    continue
                digest = base64.b64encode(hashlib.sha256(body.encode("utf-8")).digest()).decode()
                allowed[kind.lower()].append("'sha256-" + digest + "'")
            connect_sources = ["'self'", "ws://localhost:*", "ws://127.0.0.1:*"]
            host_header = (self.headers.get("Host") or "").strip()
            host_only = host_header.rsplit(":", 1)[0] if ":" in host_header and not host_header.endswith("]") else host_header
            if host_only and host_only not in ("localhost", "127.0.0.1") and re.fullmatch(r"[A-Za-z0-9.\-\[\]:]+", host_only):
                connect_sources.append(f"ws://{host_only}:*")
            policy = ("default-src 'self'; img-src 'self' data:; media-src 'self' blob:; "
                      "frame-ancestors 'none'; worker-src 'self' blob:; "
                      "connect-src " + " ".join(connect_sources) + "; "
                      "script-src 'self' 'wasm-unsafe-eval' " + " ".join(allowed["script"]) +
                      "; style-src 'self' " + " ".join(allowed["style"]))
            self.send_response(code)
            self.send_header("Content-Type", media)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_cors_headers()
            self.send_header("Content-Security-Policy", policy)
            self.end_headers()
            self.wfile.write(data)

        def send_json(self, value, code=200):
            self.send_content(json.dumps(value, allow_nan=False).encode("utf-8"),
                              "application/json; charset=utf-8", code)

        def do_GET(self):
            url = urlsplit(self.path)
            if url.path == "/api/mp/replay-audio":
                if engine.replay is None:
                    self.send_error(404)
                    return
                from backend.multiplayer.mp_replay import byte_range
                path = engine.replay.audio_path
                size = path.stat().st_size
                requested = self.headers.get("Range")
                try:
                    start, end = byte_range(requested, size)
                except ValueError:
                    self.send_response(416)
                    self.send_header("Content-Range", f"bytes */{size}")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                self.send_response(206 if requested else 200)
                media = {".m4a": "audio/mp4", ".wav": "audio/wav", ".mp3": "audio/mpeg"}.get(
                    path.suffix.lower(), mimetypes.guess_type(path.name)[0] or "application/octet-stream")
                self.send_header("Content-Type", media)
                self.send_header("Content-Length", str(end - start + 1))
                self.send_header("Accept-Ranges", "bytes")
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                if requested:
                    self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
                self.end_headers()
                with path.open("rb") as source:
                    source.seek(start)
                    remaining = end - start + 1
                    while remaining:
                        chunk = source.read(min(65536, remaining))
                        if not chunk:
                            break
                        try:
                            self.wfile.write(chunk)
                        except (BrokenPipeError, ConnectionResetError):
                            break
                        remaining -= len(chunk)
                return
            if url.path == "/api/mp/state":
                self.send_json(engine.multiplayer_state())
                return
            if url.path == "/api/mp/events":
                try:
                    value = parse_qs(url.query).get("after", [None])[0]
                    after = None if value is None else int(value)
                    state = engine.multiplayer_state()
                    packet = engine.mp.read_events(after)
                    if "replay" in state:
                        packet["replay"] = state["replay"]
                    self.send_json(packet)
                except ValueError as exc:
                    self.send_json({"error": str(exc)}, 400)
                return
            if url.path in ("/multiplayer", "/multiplayer/"):
                self.send_response(302)
                self.send_header("Location", "/snake3d/multiplayer.html")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            if url.path in ("/game", "/game/"):
                self.send_response(302)
                self.send_header("Location", "/snake3d/game.html")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            if url.path.startswith("/snake3d/"):
                # Serve game frontend from src/frontend/ and LiDAR levels from src/mapping/levels/.
                # Source Python, arbitrary filesystem paths, and dotfiles remain outside these routes.
                subpath = unquote(url.path)[len("/snake3d/"):]
                if subpath.startswith("levels/"):
                    asset_root = (ROOT / "mapping" / "levels").resolve()
                    rel = subpath[len("levels/"):]
                else:
                    asset_root = (ROOT / "frontend").resolve()
                    rel = subpath
                path = (asset_root / rel).resolve()
                allowed = {".html", ".js", ".mjs", ".css", ".json", ".bin", ".png", ".wasm", ".task"}
                if (not path.is_relative_to(asset_root)
                        or any(part.startswith(".") for part in Path(rel).parts)
                        or path.suffix not in allowed or not path.is_file()):
                    self.send_error(404)
                    return
                media = {".js": "application/javascript", ".mjs": "application/javascript",
                         ".bin": "application/octet-stream", ".wasm": "application/wasm",
                         ".task": "application/octet-stream"}.get(path.suffix)
                media = media or mimetypes.guess_type(path.name)[0] or "application/octet-stream"
                self.send_content(path.read_bytes(), media)
                return
            super().do_GET()

        def do_POST(self):
            if not urlsplit(self.path).path.startswith("/api/mp/"):
                super().do_POST()
                return
            if self.headers.get("X-Array-UI") != "local":
                self.send_error(404)
                return
            try:
                size = int(self.headers.get("Content-Length", "0"))
                if not 1 <= size <= 16384:
                    raise ValueError("expected a JSON object of at most 16 KB")
                request = json.loads(self.rfile.read(size))
                if not isinstance(request, dict):
                    raise ValueError("expected a JSON object")
                path = urlsplit(self.path).path
                if path == "/api/mp/replay":
                    if engine.replay is None:
                        raise ValueError("Start the server with --audio-file to use replay")
                    engine.replay.action(request.get("action"))
                elif engine.replay is not None:
                    if path == "/api/mp/reset":
                        engine.replay.action("restart")
                    else:
                        raise ValueError("Audio replay owns the controls; use Start, Pause or Restart")
                elif path == "/api/mp/mode":
                    engine.mp.set_mode(request.get("mode"))
                elif path == "/api/mp/reset":
                    engine.mp.reset()
                elif path == "/api/mp/register":
                    if request.get("action") == "listen":
                        state = engine.multiplayer_state()
                        if not state["ready"] or not state["clap_available"]:
                            self.send_json({"error": "Live clap input is not ready."}, 409)
                            return
                        engine.mp.arm_registration(request.get("player_id"))
                    else:
                        engine.mp.register_demo(request.get("player_id"),
                                                request.get("azimuth"), request.get("elevation", 0.))
                elif path == "/api/mp/demo":
                    engine.mp.demo(request)
                    engine._flush_mp_to_ws()
                else:
                    self.send_error(404)
                    return
                if path == "/api/mp/mode":
                    with engine.lock:
                        engine.state["acoustic_mode"] = engine.mp.mode
                if engine.acoustic_feed is not None:
                    engine.acoustic_feed.publish(engine.ws_status(), cache=False)
                self.send_json(engine.multiplayer_state())
            except (TypeError, ValueError, KeyError) as exc:
                self.send_json({"error": str(exc)}, 400)

    return MultiplayerHandler


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", help="use the real dual-board stream")
    parser.add_argument("--host", help="ESP32 IP with capture already started")
    parser.add_argument("--serial", help="serial port to start ESP32 capture")
    parser.add_argument("--port", type=int, default=8000, help="HTTP port (0 finds a free port)")
    parser.add_argument("--bind", default="127.0.0.1", help="HTTP/WS listen address, e.g. 0.0.0.0 for LAN/SSH access")
    parser.add_argument("--ws-port", type=int, default=None,
                        help="WebSocket port for real-time acoustic telemetry (default 8765, 0 picks a free port)")
    parser.add_argument("--no-ws", action="store_true", help="disable the WebSocket acoustic telemetry server")
    parser.add_argument("--spi", action="store_true", help="receive audio directly from ESP32 over SPI instead of Wi-Fi UDP")
    parser.add_argument("--spi-device", default="/dev/spidev0.0", help="Linux spidev path for --spi")
    parser.add_argument("--spi-speed", type=int, default=8_000_000, help="SPI clock frequency in Hz for --spi")
    parser.add_argument("--spi-gpiochip", default="/dev/gpiochip0", help="Linux gpiochip path for SPI handshake")
    parser.add_argument("--spi-handshake-line", type=int, default=105, help="GPIO line offset for SPI data-ready handshake (Pin 29 = PQ.05 = 105)")
    parser.add_argument("--wifi-ssid", help="2.4 GHz Wi-Fi SSID for ESP32 (or set XVF_WIFI_SSID)")
    parser.add_argument("--wifi-password", help="2.4 GHz Wi-Fi password for ESP32 (or set XVF_WIFI_PASSWORD)")
    parser.add_argument("--array", type=Path, default=ROOT / "config" / "array.json")
    parser.add_argument("--calibration", type=Path, help="saved zero-elevation calibration file; defaults to calibration.json beside --array")
    parser.add_argument("--config", type=Path, default=ROOT / "config" / "multiplayer_config.json")
    parser.add_argument("--mode", choices=("cooperative", "competitive"))
    parser.add_argument("--speech-model", type=Path)
    parser.add_argument("--keyword-model", type=Path, help="local English sherpa-onnx GigaSpeech keyword model directory")
    parser.add_argument("--audio-file", type=Path, help="replay mono/stereo recorded transients with assigned direction")
    parser.add_argument("--replay-azimuth", type=float, default=90., help="assigned replay direction, degrees clockwise from front")
    parser.add_argument("--replay-elevation", type=float, default=0.)
    parser.add_argument("--replay-reference-rms", type=float, default=.12, help="recorded RMS corresponding to 1 m/s before speed clipping")
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args(argv)
    if (args.host or args.serial or args.spi) and not args.live:
        parser.error("--host, --serial, and --spi require --live")
    if args.host and (args.serial or args.spi):
        parser.error("Cannot combine --host with --serial or --spi")
    if args.audio_file and (args.live or args.mode == "competitive"):
        parser.error("--audio-file is a separate cooperative transient replay; omit --live/competitive")
    if not 0 <= args.port <= 65535:
        parser.error("--port must be from 0 to 65535")
    if args.ws_port is not None and not 0 <= args.ws_port <= 65535:
        parser.error("--ws-port must be from 0 to 65535")
    try:
        config = load_config(args.config)
        if args.mode is not None:
            config["mode"] = args.mode
        model = Localizer(args.array)
        plan = None
        if args.audio_file:
            from backend.multiplayer.mp_audio_file import build_replay_plan
            from backend.multiplayer.mp_replay import replay_config
            plan = build_replay_plan(args.audio_file, azimuth=args.replay_azimuth,
                                     elevation=args.replay_elevation,
                                     reference_rms=args.replay_reference_rms)
            config = replay_config(config, plan)
    except (OSError, TypeError, ValueError, KeyError, RuntimeError) as exc:
        parser.error(str(exc))
    default_model = ROOT / "models" / MODEL_NAME
    default_keyword_model = ROOT / "models" / KEYWORD_MODEL_NAME
    speech_model = args.speech_model or (default_model if default_model.is_dir() else None)
    keyword_model = args.keyword_model or (default_keyword_model if default_keyword_model.is_dir() else None)
    calibration_path = args.calibration or args.array.with_name("calibration.json")
    engine = MultiplayerEngine(
        "live" if args.live else "demo", model, config, speech_model,
        keyword_model=keyword_model, calibration_path=calibration_path)
    if plan is not None:
        from backend.multiplayer.mp_replay import AudioReplay, compile_controls
        engine.replay = AudioReplay(engine.mp, plan, compile_controls(plan, config), args.audio_file)
    try:
        server = ThreadingHTTPServer((args.bind, args.port), multiplayer_handler_for(engine))
    except OSError as exc:
        engine.close_multiplayer()
        parser.error(f"Cannot open the local server: {exc}. Try --port 0.")
    with server:
        feed = None
        try:
            feed = start_acoustic_feed(args.bind, args.ws_port, server.server_port, disabled=args.no_ws)
        except OSError as exc:
            engine.close_multiplayer()
            parser.error(f"Cannot open WebSocket port: {exc}")
        engine.set_acoustic_feed(feed)
        worker = None
        if args.live:
            worker = threading.Thread(target=engine.start_live, args=(args,), daemon=True)
            worker.start()
        display_host = "127.0.0.1" if args.bind == "0.0.0.0" else args.bind
        url = f"http://{display_host}:{server.server_port}/snake3d/multiplayer.html"
        game_url = f"http://{display_host}:{server.server_port}/snake3d/game.html"
        ws_note = f" | WS ws://{display_host}:{feed.port}" if feed is not None else ""
        label = "AUDIO REPLAY (assigned direction)" if plan else ("LIVE" if args.live else "DEMO (simulated inputs)")
        print(f"Open {url} | Game {game_url}{ws_note} | {label} | Ctrl+C to stop",
              flush=True)
        if not args.no_browser:
            webbrowser.open(url)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            engine.stop.set()
            if worker is not None:
                worker.join(timeout=3)
            if feed is not None:
                feed.close()
            engine.close_multiplayer()


if __name__ == "__main__":
    main()
