"""Local browser interface for the dual XVF3800 array."""
import argparse
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import math
import os
from pathlib import Path
import sys
import threading
import time
from urllib.parse import parse_qs, urlsplit
import webbrowser

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from hardware.transport.acoustic_ws import AcousticFeedServer, build_acoustic_frame, resolve_mode
from algorithms.localization.localize import Localizer, RATE
from hardware.transport.mic_preview import RecentAudio, preview_pair
from algorithms.localization.sound_events import ClapMonitor, Yamnet, pcm_levels
from hardware.speech.speech_events import KEYWORD_MODEL_NAME, MODEL_NAME, SnakeRecognizer, SpeechTrigger
from hardware.transport.stream import prepare_esp, prepare_esp_spi, receive, receive_spi
from hardware.transport.native_pipeline import NativeRunner, native_available

# spoken Bond (C++ pipeline): both players say the same word; words within 0.5 s add up; same speaker = within
# 35 deg; cancel below 25% of the forces. The same word on the other separated output within 0.6 s at under 35% of
# the louder one's level is that talker leaking through, not a second player.
BOND_WORD, BOND_WINDOW_S, BOND_SAME_DEG, BOND_CANCEL = "snake", 0.5, 35., .25
LEAK_WINDOW_S, LEAK_RATIO = .6, .35
# Duel: the same keyword again within 0.6 s is the same player (or their voice leaking into the other output)
DUEL_COOLDOWN_S = .6
# Bond registration: up to 4 players each say the word alone once; separation then aims at those directions only
BOND_MAX_PLAYERS, BOND_REGISTER_S = 4, 8.


def _unit_cw(azimuth, elevation):
    """Array axes [front, right, up]; azimuth clockwise from front, like the frames sent to the game."""
    az, el = math.radians(azimuth), math.radians(elevation)
    return np.array([math.cos(el) * math.cos(az), math.cos(el) * math.sin(az), math.sin(el)])
from algorithms.localization.tracking import DirectionTracker, SoundActivity

WEAK_CLAP_SCORE = .36
CLAP_MIN_INTERVAL = .075


def load_calibration(path):
    """Return a validated saved cross-board offset in samples, or None."""
    target = Path(path)
    if not target.is_file():
        return None
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    value = data.get("offset_samples")
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    value = float(value)
    if not math.isfinite(value) or not -15.0 <= value <= 15.0:
        return None
    return value


def save_calibration(path, offset, gap_cm):
    """Atomically write the latest verified cross-board offset to disk."""
    target = Path(path)
    payload = {
        "offset_samples": round(float(offset), 6),
        "gap_cm": float(gap_cm),
        "saved_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
    }
    tmp = target.with_name(f".{target.name}.{os.getpid()}.tmp")
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp, target)
    except OSError as exc:
        print(f"Warning: could not save calibration to {target}: {exc}", flush=True)
        try:
            if tmp.exists():
                tmp.unlink()
        except OSError:
            pass


class Engine:
    def __init__(self, mode, model, speech_model=None, keyword_model=None, calibration_path=None):
        self.model = model
        self.mode = mode
        self.calibration_path = Path(calibration_path) if calibration_path is not None else None
        saved_offset = load_calibration(self.calibration_path) if mode == "live" and self.calibration_path is not None else None
        self.stop = threading.Event()
        self.lock = threading.Lock()
        self.last_direction = 0.
        self.offset = saved_offset
        self.previous_offset = None
        self.previous_calibration_saved = False
        self.deadline = 0.
        self.votes = []
        self.undo_offset = None       # the offset a fresh calibration replaced, for "calibrate_undo"
        self.activity = SoundActivity()
        self.tracker = DirectionTracker()
        self.noise_spectrum = None
        self.monitor = None
        self.clap_until = 0.
        self.clap_direction = None
        self.last_audio = 0.
        self.game_until = 0.
        self.game_cursor = 0
        self.game_events = deque(maxlen=48)
        self.speech = None
        self.speech_context = None
        self.speech_until = 0.
        self.speech_direction = None
        self.speech_matched = False
        self.acoustic_feed = None
        # Pipeline switching (Python capture <-> native/xvf_core) and latency telemetry.
        self.capture_stop = threading.Event()   # stops only the Python capture thread
        self.capture_thread = None
        self.live_args = None
        self.native = None
        self.pipeline_lock = threading.Lock()
        self.window_started = self.window_arrival = self.voice_last_active = None
        self.native_latency = {}
        self.duel_last = {}
        self.bond_words = []
        self.bond_reg = {}            # slot -> {"azimuth", "elevation"}: registered Bond players
        self.bond_arm = None          # (slot, deadline) while a player is registering
        threading.Thread(target=self._stop_capture_on_shutdown, name="capture-shutdown", daemon=True).start()
        self.recent_audio = RecentAudio() if mode == "live" else None
        if mode == "live":
            try:
                self.monitor = ClapMonitor(Yamnet(ROOT / "algorithms" / "localization" / "yamnet.tflite"))
            except (ImportError, OSError, RuntimeError, ValueError) as exc:
                print("Clap recognition unavailable:", exc, flush=True)
            if speech_model is not None:
                try:
                    self.speech = SpeechTrigger(SnakeRecognizer(speech_model, keyword_model), model.positions)
                except (ImportError, OSError, RuntimeError, ValueError) as exc:
                    print("Speech recognition unavailable:", exc, flush=True)
        self.state = {
            "mode": mode, "azimuth": None, "elevation": None, "score": None, "candidates": [],
            "boards": [False, False], "gaps": 0, "skips": 0, "windows": 0,
            "gap_cm": model.gap_cm, "status": "Starting both boards",
            "calibration": "calibrated" if saved_offset is not None else "ready",
            "offset_samples": round(saved_offset, 3) if saved_offset is not None else None,
            "calibration_saved": saved_offset is not None,
            "source": "learning", "level_dbfs": None, "noise_floor_dbfs": None, "software_gain_db": 12,
            "sensitivity": "high", "clap_available": self.monitor is not None,
            "clap_count": 0, "transient_count": 0, "clap_kind": None,
            "speech_available": self.speech is not None, "speech_count": 0, "speech_attempts": 0,
            "keyword_model": KEYWORD_MODEL_NAME if self.speech and keyword_model else None,
            "trigger_input": "speech" if self.speech else "clap", "denoise": True,
            "transport_format": "pcm16", "format_available": False, "format_active": None,
            "acoustic_mode": "solo", "ws_port": None,
            "pipeline": "python", "native_available": mode == "live" and native_available(), "latency": None,
            "multi_source": True, "mic_sensitivity": 1,
        }

    def set_acoustic_feed(self, feed):
        with self.lock:
            self.acoustic_feed = feed
            self.state["ws_port"] = feed.port if feed is not None else None
        if feed is not None:
            feed.set_callbacks(on_message=self.handle_ws_command, on_connect=self.ws_status)

    def _telemetry_only_windows(self):
        return False

    def _force_clap_monitor(self):
        return False

    def set_acoustic_mode(self, request):
        resolved = resolve_mode(request)
        if resolved != "solo":
            raise ValueError("cooperative/competitive modes require starting with --multiplayer")
        with self.lock:
            self.state["acoustic_mode"] = "solo"
        self._sync_native_multi()
        return self.ws_status()

    def _sync_native_multi(self):
        """Two-talker separation in xvf_core: Duel and spoken Bond, where two players can speak at once."""
        native = self.native
        if native is not None:
            mode = self.state.get("acoustic_mode")
            on = mode in ("competitive", "cooperative") and self.state.get("multi_source", True)
            native.command(f"multi {1 if on else 0}")
            # registered Bond players: aim at their directions instead of searching (not while someone registers)
            dirs = [self.bond_reg[k] for k in sorted(self.bond_reg)] if mode == "cooperative" and self.bond_arm is None else []
            native.command("fixed " + (";".join(f"{d['azimuth']:.1f},{d['elevation']:.1f}" for d in dirs) or "none"))

    def ws_status(self):
        snap = self.snapshot()
        return {
            "type": "status",
            "mode": snap.get("acoustic_mode", "solo"),
            "input_mode": snap["mode"],
            "calibrated": snap["calibration"] == "calibrated",
            "calibration": snap["calibration"],
            "offset_samples": snap["offset_samples"],
            "boards": snap["boards"],
            "ready": snap["mode"] == "demo" or all(snap["boards"]),
            "clap_available": snap["clap_available"],
            "speech_available": snap["speech_available"],
            "trigger_input": snap["trigger_input"],
            "sensitivity": snap["sensitivity"],
            "denoise": snap["denoise"],
            "ws_port": snap["ws_port"],
            "status": snap["status"],
            "pipeline": snap.get("pipeline", "python"),
            "native_available": snap.get("native_available", False),
            "multi_source": snap.get("multi_source", True),
            "mic_sensitivity": snap.get("mic_sensitivity", 1),
        }

    def handle_ws_command(self, request):
        cmd = str(request.get("type", "")).strip().lower()
        if cmd in ("set_mode", "mode", "config") or (not cmd and ("mode" in request or "players" in request)):
            status = self.set_acoustic_mode(request)
            return {**status, "_broadcast": True}
        if cmd == "set_audio":
            changed = False
            for field in ("trigger_input", "sensitivity", "denoise", "software_gain_db", "transport_format"):
                if field in request:
                    if not self.set_audio(field, request[field]):
                        raise ValueError(f"invalid audio setting {field}={request[field]!r}")
                    changed = True
            return {**self.ws_status(), "changed": changed, "_broadcast": True}
        if cmd == "set_multi_source":
            with self.lock:
                self.state["multi_source"] = bool(request.get("enabled", True))
            self._sync_native_multi()
            return {**self.ws_status(), "_broadcast": True}
        if cmd == "set_mic_sensitivity":
            level = int(request.get("level", 1))
            if level not in (0, 1, 2):
                raise ValueError("level must be 0 (normal), 1 (high) or 2 (max)")
            with self.lock:
                self.state["mic_sensitivity"] = level
            if self.native is not None:
                self.native.command(f"sens {level}")
            return {**self.ws_status(), "_broadcast": True}
        if cmd == "restart_mic":
            self.restart_mic_async()
            return {**self.ws_status(), "restarting": True, "_broadcast": True}
        if cmd == "calibrate":
            started = self.start_reference()
            return {**self.ws_status(), "started": started, "_broadcast": True}
        if cmd == "bond_register":
            slot = int(request.get("slot", 0))
            if not 0 <= slot < BOND_MAX_PLAYERS:
                raise ValueError("slot must be 0..3")
            if self.native is None:
                raise ValueError("registering by voice needs the C++ pipeline")
            with self.lock:
                self.bond_arm = (slot, time.monotonic() + BOND_REGISTER_S)
            self._sync_native_multi()       # blind search while registering: the new player has no beam yet
            return {**self.ws_status(), "_broadcast": True}
        if cmd == "bond_clear":
            with self.lock:
                self.bond_reg, self.bond_arm = {}, None
            self._sync_native_multi()
            return {**self.ws_status(), "_broadcast": True}
        if cmd == "calibrate_undo":
            undone = self.undo_calibration()
            return {**self.ws_status(), "undone": undone, "_broadcast": True}
        if cmd == "reset":
            with self.lock:
                self.tracker = DirectionTracker()
                self.last_direction = 0.
                self.clap_direction = None
                self.speech_until = 0.
            return {**self.ws_status(), "_broadcast": True}
        if cmd in ("set_pipeline", "pipeline"):
            self.set_pipeline(str(request.get("pipeline", "")).strip().lower())
            return {**self.ws_status(), "_broadcast": True}
        if cmd in ("get_state", "status", "ping"):
            return self.ws_status()
        raise ValueError(f"unsupported command type: {cmd!r}")

    def acoustic_snapshot(self):
        return build_acoustic_frame(self.snapshot(), telemetry_only=self._telemetry_only_windows())

    def _publish_acoustic(self, *, direction=None, candidates=None, player=None,
                          event=None, speed=None, telemetry_only=None, extra=None):
        feed = self.acoustic_feed
        if feed is None:
            return
        if telemetry_only is None:
            telemetry_only = self._telemetry_only_windows() and direction is None and event is None
        latency = self._latency_fields(event)
        tagged = {"pipeline": self.state.get("pipeline", "python"), "latency": latency,
                  "calibration": self.state.get("calibration"), "calibration_votes": len(self.votes),
                  "offset_samples": self.state.get("offset_samples"),
                  "undo_offset": None if self.undo_offset is None else round(self.undo_offset, 3),
                  "bond": self._bond_state()}
        if extra:
            tagged.update(extra)
        frame = build_acoustic_frame(
            self.snapshot(), direction=direction, candidates=candidates,
            player=player, event=event, speed=speed,
            telemetry_only=telemetry_only, extra=tagged)
        feed.publish(frame, cache=event is None)

    def update(self, **values):
        with self.lock:
            self.state.update(values)

    def snapshot(self):
        with self.lock:
            now = time.monotonic()
            direction_old = now - self.last_direction > self.tracker.expiry
            if self.deadline and now > self.deadline:
                self.finish_reference()
            view = dict(self.state)
            view["candidates"] = list(self.state.get("candidates", ()))
            if direction_old:
                view.update(azimuth=None, elevation=None, score=None)
            view["clap_active"] = now < self.clap_until
            view["clap_direction_valid"] = self.clap_direction is not None
            speech_recent = view["trigger_input"] == "speech" and now < self.speech_until and all(view["boards"])
            speech_active = speech_recent and self.speech_matched
            view.update(speech_active=speech_active,
                        speech_missed=speech_recent and not self.speech_matched,
                        speech_direction=self.speech_direction if speech_active else None)
            view["preview_ready"] = bool(self.recent_audio and self.recent_audio.chunks
                                         and now - self.last_audio <= 4.)
            if not view["boards"][0] or not view["boards"][1] or now - self.last_audio > .8:
                view.update(level_dbfs=None, noise_floor_dbfs=None, candidates=[])
            elif view["trigger_input"] == "clap" and view["clap_active"] and self.clap_direction is not None:
                view.update(self.clap_direction)
            return view

    def capture_preview(self):
        with self.lock:
            if self.recent_audio is None or time.monotonic() - self.last_audio > 4.:
                return None
            clip = self.recent_audio.snapshot()
            if clip is None:
                return None
            direction = None
            if time.monotonic() - self.last_direction <= 4.:
                direction = {key: self.state[key] for key in ("azimuth", "elevation")}
            noise = self.noise_spectrum
        return preview_pair(*clip, self.model.positions, direction, noise)

    def set_audio(self, field, value):
        allowed = {"software_gain_db": (0, 6, 12), "sensitivity": ("standard", "high"),
                   "trigger_input": ("speech", "clap"), "transport_format": ("original", "pcm16")}
        if field == "denoise":
            if type(value) is not bool:
                return False
        elif field not in allowed or type(value) not in (str, int) or value not in allowed[field]:
            return False
        with self.lock:
            if field == "transport_format" and not self.state["format_available"]:
                return False
            if field == "trigger_input" and value == "speech" and not self.state["speech_available"]:
                return False
            self.state[field] = value
            if field in ("trigger_input", "denoise"):
                self.speech_until = self.clap_until = 0.
                self.game_events.clear()
        if field == "denoise" and self.native is not None:
            self.native.command(f"denoise {1 if value else 0}")      # the C++ chain only learns it on stdin
        return True

    def game_input(self, after):
        with self.lock:
            now = time.monotonic()
            self.game_until = now + 2.
            return {
                "cursor": self.game_cursor,
                "mode": self.mode,
                "ready": bool(self.monitor and self.state["trigger_input"] == "clap"
                              and all(self.state["boards"]) and not self.deadline),
                "calibrated": self.offset is not None,
                "events": [event for event in self.game_events
                           if after is not None and event["id"] > after and now - event["received"] < 2.]
            }

    def publish_clap(self, impulse, estimate, sample, now, tracker):
        # One verified onset contributes one direction. Distinct onsets can
        # contribute to the same round without counting residual peaks as people.
        at = sample / RATE
        with self.lock:
            if self.deadline or self.tracker is not tracker:
                return
            if self.game_events and 0 <= at - self.game_events[-1]["at"] < CLAP_MIN_INTERVAL:
                return
            dbfs, _ = pcm_levels(impulse)
            self.game_cursor += 1
            self.game_events.append({
                "id": self.game_cursor, "at": at, "received": now,
                "groups": [{"azimuth": estimate["azimuth"], "elevation": estimate["elevation"],
                            "rms": 10 ** (dbfs / 20)}],
            })

    def start_reference(self):
        with self.lock:
            if (self.mode != "live" or not all(self.state["boards"])
                    or self.deadline
                    # the C++ pipeline runs its own activity detector; the Python one isn't fed then
                    or (self.native is None and self.activity.floor is None)
                    or len(self.model.calibration_pairs) < 3):
                return False
            self.previous_offset = self.offset
            self.previous_calibration_saved = bool(self.state.get("calibration_saved", False))
            self.deadline = time.monotonic() + 5
            self.votes = []
            self.offset = None
            self.last_direction = 0.
            self.tracker = DirectionTracker()
            self.clap_direction = None
            self.speech_until = 0.
            self.state.update(calibration="sampling", offset_samples=None, calibration_saved=False)
            if self.native is not None:
                # xvf_core samples the middle-plane votes for 5 s; finish_reference() decides like in Python
                self.native.command("offset none")
                self.native.command("calibrate")
            return True

    def finish_reference(self):
        self.deadline = 0.
        if len(self.votes) >= 6:
            median = float(np.median(self.votes))
            support = [v for v in self.votes if abs(v - median) <= .22]
            if len(support) >= max(6, .72 * len(self.votes)):
                self.undo_offset = self.previous_offset
                self.offset = float(np.median(support))
                self.previous_offset = None
                self.previous_calibration_saved = False
                self.state["calibration"] = "calibrated"
                self.state["offset_samples"] = round(self.offset, 3)
                self.state["calibration_saved"] = False
                self.tracker = DirectionTracker()
                self.last_direction = 0.
                self.votes = []
                if self.calibration_path is not None:
                    save_calibration(self.calibration_path, self.offset, self.model.gap_cm)
                self._push_native_offset()
                return
        if self.previous_offset is not None:
            self.offset = self.previous_offset
            self.state["offset_samples"] = round(self.offset, 3)
            self.state["calibration_saved"] = self.previous_calibration_saved
        self.previous_offset = None
        self.previous_calibration_saved = False
        self.state["calibration"] = "retry"
        self._push_native_offset()

    def undo_calibration(self):
        """Put back the offset the last calibration replaced (a calibration done without a source at board height)."""
        with self.lock:
            if self.deadline or self.undo_offset is None:
                return False
            self.offset, self.undo_offset = self.undo_offset, None
            self.state.update(calibration="calibrated", offset_samples=round(self.offset, 3), calibration_saved=False)
            self.tracker = DirectionTracker()
            if self.calibration_path is not None:
                save_calibration(self.calibration_path, self.offset, self.model.gap_cm)
            self._push_native_offset()
            return True

    def _push_native_offset(self):
        if self.native is not None:
            self.native.command("offset none" if self.offset is None else f"offset {self.offset:.6f}")

    def on_window(self, window):
        audio, phase, origin = window
        self.window_started = time.monotonic()
        arrival = self.window_arrival or self.window_started
        with self.lock:
            use_denoise = self.state["denoise"]
            noise = self.noise_spectrum if use_denoise and not self.deadline else None
        corr, levels, profile = self.model.measure(audio, noise)
        now = time.monotonic()
        level, quiet_level = pcm_levels(audio)
        with self.lock:
            self.state["windows"] += 1
            if self.recent_audio is not None:
                self.recent_audio.append(origin, audio)
            previous_level = self.state["level_dbfs"]
            if previous_level is not None:
                level = max(level, previous_level - 26 * (now - self.last_audio))
            self.state["level_dbfs"] = round(level, 1)
            floor = self.state["noise_floor_dbfs"]
            if floor is None or now - self.last_audio > 2:
                floor = quiet_level
            else:
                # Fast enough to follow a quieter room, slow enough to ignore a clap.
                floor += float(np.clip(.12 * (quiet_level - floor), -.9, .15))
            self.state["noise_floor_dbfs"] = floor
            self.last_audio = now
            if self.deadline and now >= self.deadline:
                self.finish_reference()
            sensitivity = self.state["sensitivity"]
            trigger_input = self.state["trigger_input"]
            active = self.activity.update(
                levels, learn=not self.deadline,
                continuing=now - self.last_direction < self.tracker.expiry,
                sensitive=sensitivity == "high" or trigger_input == "speech",
            )
            self.state["source"] = active
            if active == "active":
                self.voice_last_active = arrival
            if active in ("learning", "quiet") and not self.deadline:
                self.noise_spectrum = (profile if self.noise_spectrum is None else
                                       .91 * self.noise_spectrum + .09 * profile)
            if active != "active" or corr is None:
                self.tracker.update(None, now)
                self.state["candidates"] = []
                if active == "active":
                    self.state["source"] = "uncertain"
            elif self.deadline and now <= self.deadline - .45:
                vote = self.model.reference_offset(corr, phase)
                if vote is not None:
                    self.votes.append(vote)
            offset = self.offset
            tracker = self.tracker
            voice = (self.speech is not None and trigger_input == "speech"
                     and not self.deadline and not self._telemetry_only_windows())
            play = now <= self.game_until and not self.deadline
        if self.monitor is not None and (trigger_input == "clap" or self._force_clap_monitor()):
            # Multiple independently localized onsets can arrive during a display alert.
            events = self.monitor.process(audio, origin, sensitivity, collect_game=play)
            estimates = {}
            for kind, impulse, rise, sample in events:
                if sample not in estimates:
                    estimates[sample] = self.model.clap_direction(impulse, phase, offset, noise)
                estimate = estimates[sample]
                if kind in ("game", "weak_game"):
                    if estimate is not None and (kind == "game" or estimate["score"] >= WEAK_CLAP_SCORE):
                        self.publish_clap(impulse, estimate, sample, now, tracker)
                    continue
                with self.lock:
                    if kind == "transient":
                        # Display a raw trigger in high mode so misses can be separated
                        # from classification. A spatially unreliable trigger gets no angle.
                        self.state["transient_count"] += 1
                    if kind == "confirmed":
                        self.state["clap_count"] += 1
                    self.state["clap_kind"] = kind
                    self.state["clap_rise_db"] = round(rise, 1)
                    self.clap_until = now + 1.2
                    self.clap_direction = estimate if tracker is self.tracker else None
                if kind == "confirmed" and estimate is not None and not self._telemetry_only_windows():
                    self._publish_acoustic(
                        direction=estimate, candidates=estimate.get("candidates", []),
                        event="clap")
        estimate = None
        if active == "active" and corr is not None:
            estimate = self.model.direction(corr, phase, offset)
            with self.lock:
                if tracker is self.tracker:
                    self.state["candidates"] = list(estimate.get("candidates", ()))
                    direction = tracker.update(estimate, now)
                    self.state["source"] = "tracking" if direction else "uncertain"
                    if direction is not None:
                        self.state.update(direction)
                        self.last_direction = now

        if not self.deadline:
            self._publish_acoustic()

        context = (tracker, use_denoise, offset) if voice else None
        if self.speech is not None and self.speech_context != context:
            self.speech.pause()
            self.speech_context = context
        if voice:
            self.process_voice(audio, origin, active == "active", estimate, noise, context)

    def process_voice(self, audio, origin, active, estimate, noise, context):
        try:
            result = self.speech.process(audio, origin, active, estimate, noise)
        except (RuntimeError, ValueError) as exc:
            print("Speech recognition stopped:", exc, flush=True)
            self.speech.close()
            self.speech = None
            self.update(speech_available=False, trigger_input="clap")
            return
        if result is not None:
            with self.lock:
                if (self.state["trigger_input"] == "speech" and not self.deadline
                        and context == (self.tracker, self.state["denoise"], self.offset)):
                    self.speech_matched, self.speech_direction = result
                    self.state["speech_attempts"] += 1
                    if self.speech_matched:
                        self.state["speech_count"] += 1
                    self.speech_until = time.monotonic() + 1.8
                    matched = self.speech_matched
                    direction = self.speech_direction
                else:
                    matched = False
                    direction = None
            if matched and direction is not None and not self._telemetry_only_windows():
                self._publish_acoustic(
                    direction=direction, candidates=direction.get("candidates", []),
                    event="speech")

    def signal_status(self, boards, gaps, skips, transport):
        status = "Receiving audio from both boards" if all(boards) else "Waiting for data from both boards"
        self.update(boards=boards, gaps=gaps, skips=skips, status=status, **transport)

    def reset_reference(self):
        with self.lock:
            self.offset = None
            self.previous_offset = None
            self.previous_calibration_saved = False
            self.deadline = 0.
            self.votes = []
            self.state.update(calibration="ready", offset_samples=None, calibration_saved=False)
            self.tracker = DirectionTracker()
            self.last_direction = 0.
            self.clap_direction = None
            self.speech_until = 0.

    # ------------------------------------------------------------------ pipeline switching + latency
    def _note_arrival(self, instant):
        self.window_arrival = instant

    def _stop_capture_on_shutdown(self):
        self.stop.wait()
        self.capture_stop.set()
        with self.pipeline_lock:
            if self.native is not None:
                self.native.close()
                self.native = None

    def _latency_fields(self, event=None):
        now = time.monotonic()
        if self.state.get("pipeline") == "cpp":
            latency = dict(self.native_latency)
        else:
            latency = {"hop_ms": 128.0, "window_ms": 256.0}
            if self.window_started is not None:
                latency["proc_ms"] = round((now - self.window_started) * 1000, 2)
            if self.window_arrival is not None:
                latency["age_ms"] = round((now - self.window_arrival) * 1000, 2)
            if event == "speech" and self.voice_last_active is not None:
                latency["keyword_ms"] = round((now - self.voice_last_active) * 1000, 2)
        self.state["latency"] = latency
        return latency

    def set_pipeline(self, name):
        """Switch between the Python capture chain and native/xvf_core (C++). Blocks for a few seconds."""
        if name in ("c++", "native"):
            name = "cpp"
        if name not in ("python", "cpp"):
            raise ValueError("pipeline must be 'python' or 'cpp'")
        if self.mode != "live" or self.live_args is None:
            raise ValueError("the pipeline can only be switched during live capture")
        if name == "cpp" and not native_available():
            raise ValueError("algorithms/native/build/xvf_core is not built on this machine")
        with self.pipeline_lock:
            if name == self.state["pipeline"]:
                return
            self.update(status=f"switching to the {'C++' if name == 'cpp' else 'Python'} pipeline", boards=[False, False])
            self._stop_capture()
            self._start_capture(name)

    def _stop_capture(self):
        """Stop whichever chain is running; frees the serial port, the SPI device and the handshake GPIO."""
        if self.native is not None:
            self.native.close()
            self.native = None
        self.capture_stop.set()
        if self.capture_thread is not None and self.capture_thread.is_alive():
            self.capture_thread.join(timeout=6)
        self._reset_live_state()

    def _start_capture(self, name):
        """Start a chain from scratch. Both reset the ESP32 (RTS pulse), check both boards' firmware (DIAG), route
        the microphones (CONTROL) and start streaming (START)."""
        if name == "cpp":
            args = self.live_args
            self.native = NativeRunner(
                self._on_native, serial=getattr(args, "serial", None),
                spi_device=getattr(args, "spi_device", "/dev/spidev0.0"),
                spi_speed=getattr(args, "spi_speed", 8_000_000),
                gpiochip=getattr(args, "spi_gpiochip", "/dev/gpiochip0"),
                handshake_line=getattr(args, "spi_handshake_line", 105),
                array=getattr(args, "array", None), offset=self.offset, denoise=self.state["denoise"])
            self.update(pipeline="cpp")
            self.native.command(f"sens {self.state.get('mic_sensitivity', 1)}")
            self._sync_native_multi()
        else:
            self.update(pipeline="python")
            self.capture_stop.clear()
            threading.Thread(target=self.start_live, args=(self.live_args,), name="capture", daemon=True).start()

    def restart_mic(self):
        """One-click microphone restart: stop the capture, reset the ESP32 and both boards, and start the same
        pipeline again. Mode, two-talker separation, calibration and Bond registrations are kept. Blocks for a few
        seconds; callers run it on a thread."""
        if self.mode != "live" or self.live_args is None:
            raise ValueError("the microphones can only be restarted during live capture")
        with self.pipeline_lock:
            name = self.state["pipeline"]
            print("Restarting the microphones on the", name, "pipeline", flush=True)
            self.update(status="restarting the microphones (ESP32 reset, both boards re-initialised)", boards=[False, False])
            self._stop_capture()
            self._start_capture(name)

    def restart_mic_async(self):
        if self.mode != "live" or self.live_args is None:
            raise ValueError("the microphones can only be restarted during live capture")
        def run():
            try:
                self.restart_mic()
            except Exception as exc:                 # report instead of killing the thread silently
                print("Microphone restart failed:", exc, flush=True)
                self.update(status=f"microphone restart failed: {exc}", error=True)
        threading.Thread(target=run, name="restart-mic", daemon=True).start()

    def _reset_live_state(self):
        with self.lock:
            self.tracker = DirectionTracker()
            self.activity = SoundActivity()
            self.noise_spectrum = None
            self.last_direction = 0.
            self.speech_until = 0.
            self.window_started = self.window_arrival = self.voice_last_active = None
            self.native_latency = {}
            self.state.update(azimuth=None, elevation=None, score=None, candidates=[], source="learning",
                              level_dbfs=None, noise_floor_dbfs=None, latency=None)

    def _on_native(self, message, received):
        kind = message.get("t")
        if kind == "win":
            latency = dict(message.get("lat") or {})
            with self.lock:
                self.state["windows"] += 1
                self.state["level_dbfs"] = message.get("level_dbfs")
                self.state["noise_floor_dbfs"] = message.get("noise_floor_dbfs")
                self.state["source"] = message.get("source", "quiet")
                self.state["candidates"] = list(message.get("candidates") or [])
                direction = message.get("direction")
                if direction:
                    self.state.update(azimuth=direction.get("azimuth"), elevation=direction.get("elevation"),
                                      score=direction.get("score"))
                    self.last_direction = received
                self.last_audio = received
                self.native_latency = latency
            beams = message.get("beams")
            if self.bond_arm is not None and received > self.bond_arm[1]:
                with self.lock:
                    self.bond_arm = None      # nobody spoke in time: back to the registered directions
                self._sync_native_multi()
            self._publish_acoustic(extra={"beams": beams} if beams else None)
        elif kind == "vote":
            with self.lock:
                if self.deadline and isinstance(message.get("offset"), (int, float)):
                    self.votes.append(float(message["offset"]))
        elif kind == "event" and message.get("event") == "speech":
            direction = message.get("direction")
            keyword = message.get("keyword") or "snake"
            if self.state.get("acoustic_mode") == "competitive":
                self._native_duel_keyword(keyword, direction, message)
                return
            if self.state.get("acoustic_mode") == "cooperative":
                self._native_bond_word(keyword, direction, message)
                return
            if keyword != "snake":
                return
            with self.lock:
                if self.state["trigger_input"] != "speech" or self.deadline:
                    return
                self.state["speech_attempts"] += 1
                self.speech_matched = direction is not None
                self.speech_direction = direction
                if direction is not None:
                    self.state["speech_count"] += 1
                self.speech_until = time.monotonic() + 1.8
                self.native_latency = {**self.native_latency, **(message.get("lat") or {})}
            if direction is not None and not self._telemetry_only_windows():
                self._publish_acoustic(direction=direction, candidates=[], event="speech")
        elif kind == "status":
            if "boards" in message:
                transport = {k: message[k] for k in ("spi_crc_errors", "spi_queue_drops", "wifi_mbps", "wifi_bytes",
                                                     "wifi_datagrams", "wifi_records", "wifi_missing", "spi_speed_hz")
                             if k in message}
                self.signal_status(message["boards"], message.get("gaps", 0), message.get("skips", 0),
                                   dict(transport, transport="spi-native", format_available=True, format_active="pcm16"))
            elif message.get("status"):
                self.update(status=message["status"])
        elif kind in ("fatal", "exit"):
            error = message.get("error") or f"xvf_core exited ({message.get('code')})"
            print("Native pipeline:", error, flush=True)
            self.update(status=f"C++ pipeline stopped: {error}. Back to Python.", error=True)
            # fall back to the Python chain so the array keeps working
            threading.Thread(target=self._native_fallback, daemon=True).start()
        elif kind == "log":
            print("xvf_core:", message.get("msg"), flush=True)

    def _keyword_players(self):
        """keyword -> (player_id, player number) for the competitive mode; the plain engine has no roster."""
        return {}

    def _native_duel_keyword(self, keyword, direction, message):
        player = self._keyword_players().get(keyword)
        if player is None or direction is None:
            return
        pid, number = player
        now = time.monotonic()
        with self.lock:
            if now - self.duel_last.get(pid, -1e9) < DUEL_COOLDOWN_S:
                return
            self.duel_last[pid] = now
            self.native_latency = {**self.native_latency, **(message.get("lat") or {})}
        self._publish_acoustic(direction=direction, candidates=[], player=number, event="keyword",
                               telemetry_only=False,
                               extra={"player_id": pid, "keyword": keyword, "event_source": "native",
                                      "beam": message.get("beam"), "beams": message.get("beams")})

    def _native_bond_word(self, keyword, direction, message):
        """Spoken Bond: both players say the same word; every one heard in the last second pulls the snake.

        Each separated talker is a force along their direction, weighted by how loud the word was (RMS of the
        separated output, the same idea as the clap version). A talker repeating the word within 35 degrees replaces
        their own earlier force. Near-cancelling forces leave the heading alone; the snake keeps going.
        """
        if keyword != BOND_WORD or direction is None or direction.get("azimuth") is None:
            return
        now = time.monotonic()
        az, el = float(direction["azimuth"]), float(direction.get("elevation") or 0.)
        if self.bond_arm is not None:
            self._bond_register_word(az, el, now)
            return
        weight = max(float(message.get("rms") or 0.), 1e-6)
        with self.lock:
            words = [w for w in self.bond_words if now - w["t"] < BOND_WINDOW_S
                     and abs((w["azimuth"] - az + 180) % 360 - 180) >= BOND_SAME_DEG]
            # one loud talker heard on both separated outputs: keep the real one, drop the faint copy
            fresh = [w for w in words if now - w["t"] < LEAK_WINDOW_S]
            if any(weight < LEAK_RATIO * w["weight"] for w in fresh):
                return
            words = [w for w in words if not (now - w["t"] < LEAK_WINDOW_S and w["weight"] < LEAK_RATIO * weight)]
            words.append({"t": now, "azimuth": az, "elevation": el, "weight": weight, "keyword": keyword})
            self.bond_words = words
            self.native_latency = {**self.native_latency, **(message.get("lat") or {})}
        total = sum(w["weight"] for w in words)
        vector = sum(w["weight"] * _unit_cw(w["azimuth"], w["elevation"]) for w in words)
        magnitude = float(np.linalg.norm(vector))
        contributors = [{"keyword": w["keyword"], "azimuth": round(w["azimuth"], 1), "elevation": round(w["elevation"], 1),
                         "share": round(w["weight"] / total, 3)} for w in words]
        cancelled = magnitude <= BOND_CANCEL * total
        resultant = None
        if not cancelled:
            x, y, z = vector / magnitude
            resultant = {"azimuth": round(math.degrees(math.atan2(y, x)) % 360, 1),
                         "elevation": round(math.degrees(math.asin(max(-1., min(1., z)))), 1)}
        self._publish_acoustic(direction=resultant, candidates=[], event="coop_word", telemetry_only=False,
                               extra={"keyword": keyword, "contributors": contributors, "cancelled": cancelled,
                                      "event_source": "native"})

    def _bond_register_word(self, az, el, now):
        """The registering player said the word alone: keep its direction for their slot."""
        with self.lock:
            slot, deadline = self.bond_arm
            clash = None
            if now > deadline:
                self.bond_arm = None
            else:
                clash = next((k for k, d in self.bond_reg.items()
                              if k != slot and abs((d["azimuth"] - az + 180) % 360 - 180) < BOND_SAME_DEG), None)
                if clash is None:
                    self.bond_reg[slot] = {"azimuth": round(az, 1), "elevation": round(el, 1)}
                    self.bond_arm = None
        if now <= deadline:
            error = None if clash is None else f"too close to P{clash + 1}: stand at least {BOND_SAME_DEG:.0f} deg apart"
            self._publish_acoustic(direction=None, candidates=[], event="bond_register", telemetry_only=False,
                                   extra={"slot": slot, "azimuth": round(az, 1), "elevation": round(el, 1),
                                          "error": error})
        self._sync_native_multi()

    def _bond_state(self):
        if self.state.get("acoustic_mode") != "cooperative":
            return None
        arm = self.bond_arm
        return {"registered": {f"p{k + 1}": d for k, d in sorted(self.bond_reg.items())},
                "registering": None if arm is None else f"p{arm[0] + 1}"}

    def _native_fallback(self):
        try:
            if self.state["pipeline"] == "cpp" and not self.stop.is_set():
                self.set_pipeline("python")
        except ValueError as exc:
            print("Native fallback:", exc, flush=True)

    def start_live(self, args):
        link = None
        self.live_args = args
        self.capture_thread = threading.current_thread()
        try:
            if getattr(args, "spi", False):
                link = prepare_esp_spi(
                    args.serial, lambda status: self.update(status=status), self.capture_stop,
                    compact=self.state["transport_format"] == "pcm16",
                )
                self.update(status="Waiting for ESP32 SPI audio")
                receive_spi(
                    link, self.capture_stop, self.on_window, self.signal_status, self.reset_reference,
                    lambda: self.state["transport_format"],
                    device=getattr(args, "spi_device", "/dev/spidev0.0"),
                    speed_hz=getattr(args, "spi_speed", 8_000_000),
                    handshake_chip=getattr(args, "spi_gpiochip", "/dev/gpiochip0"),
                    handshake_line=getattr(args, "spi_handshake_line", 105),
                    on_arrival=self._note_arrival,
                )
                return
            host = args.host
            if host is None:
                link, host = prepare_esp(
                    args.serial, lambda status: self.update(status=status), self.capture_stop,
                    wifi_ssid=getattr(args, "wifi_ssid", None),
                    wifi_password=getattr(args, "wifi_password", None),
                )
            self.update(status="Waiting for ESP32 audio")
            receive(host, self.capture_stop, self.on_window, self.signal_status, self.reset_reference,
                    lambda: self.state["transport_format"])
        except InterruptedError:
            pass
        except Exception as exc:
            print("Live capture:", exc, flush=True)
            self.update(status=str(exc), boards=[False, False], error=True)
        finally:
            if link is not None:
                try:
                    link.write(b"\nPAUSE\n")
                finally:
                    link.close()


def handler_for(engine):
    class Handler(BaseHTTPRequestHandler):
        files = {
            "/": ("hardware/web/index.html", "text/html; charset=utf-8"),
            "/style.css": ("hardware/web/style.css", "text/css; charset=utf-8"),
            "/sphere.js": ("hardware/web/sphere.js", "application/javascript; charset=utf-8"),
            "/ui.js": ("hardware/web/ui.js", "application/javascript; charset=utf-8"),
        }

        def send_cors_headers(self):
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type, X-Array-UI")

        def send_content(self, data, media, code=200):
            self.send_response(code)
            self.send_header("Content-Type", media)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_cors_headers()
            self.send_header("Content-Security-Policy",
                             "default-src 'self'; img-src 'self' data:; media-src 'self' blob:; frame-ancestors 'none'")
            self.end_headers()
            self.wfile.write(data)

        def send_json(self, value, code=200):
            self.send_content(json.dumps(value).encode(), "application/json", code)

        def do_OPTIONS(self):
            self.send_response(204)
            self.send_cors_headers()
            self.send_header("Content-Length", "0")
            self.end_headers()

        def do_GET(self):
            url = urlsplit(self.path)
            path = url.path
            if path == "/api/state":
                self.send_json(engine.snapshot())
            elif path == "/api/acoustic":
                self.send_json(engine.acoustic_snapshot())
            elif path == "/api/mode":
                self.send_json(engine.ws_status())
            elif path == "/api/claps":
                value = parse_qs(url.query).get("after", [None])[0]
                try:
                    after = None if value is None else int(value)
                except ValueError:
                    self.send_json({"error": "invalid event cursor"}, 400)
                    return
                self.send_json(engine.game_input(after))
            elif path in self.files:
                file, media = self.files[path]
                self.send_content((ROOT / file).read_bytes(), media)
            else:
                self.send_error(404)

        def do_POST(self):
            if self.headers.get("X-Array-UI") != "local":
                self.send_error(404)
                return
            if self.path == "/api/calibrate":
                started = engine.start_reference()
                self.send_json({"started": started}, 200 if started else 409)
            elif self.path == "/api/restart_mic":
                try:
                    engine.restart_mic_async()
                except ValueError as exc:
                    self.send_json({"error": str(exc)}, 409)
                    return
                self.send_json({"restarting": True}, 202)
            elif self.path == "/api/audio-preview":
                clip = engine.capture_preview()
                if clip is None:
                    self.send_json({"error": "no recent audio"}, 409)
                else:
                    self.send_json(clip)
            elif self.path == "/api/mode":
                try:
                    size = int(self.headers.get("Content-Length", "0"))
                    if not 1 <= size <= 4096:
                        raise ValueError("invalid request size")
                    request = json.loads(self.rfile.read(size))
                    status = engine.set_acoustic_mode(request)
                except (TypeError, ValueError, json.JSONDecodeError) as exc:
                    self.send_json({"error": str(exc)}, 400)
                    return
                if engine.acoustic_feed is not None:
                    engine.acoustic_feed.publish(status, cache=False)
                self.send_json(status)
            elif self.path == "/api/audio-settings":
                try:
                    size = int(self.headers.get("Content-Length", "0"))
                    if not 1 <= size <= 128:
                        raise ValueError("invalid request size")
                    request = json.loads(self.rfile.read(size))
                    if not isinstance(request, dict):
                        raise ValueError("expected object")
                    changed = engine.set_audio(request.get("field"), request.get("value"))
                except (TypeError, ValueError):
                    changed = False
                self.send_json({"changed": changed}, 200 if changed else 400)
            else:
                self.send_error(404)

        def log_message(self, *args):
            pass

    return Handler


def start_acoustic_feed(bind, requested_port, http_port, *, disabled=False):
    if disabled:
        return None
    target = (8765 if http_port != 8765 else 8766) if requested_port is None else requested_port
    try:
        return AcousticFeedServer(bind, target).start()
    except OSError:
        if requested_port is not None:
            raise
        feed = AcousticFeedServer(bind, 0).start()
        print(f"WebSocket port {target} busy; using ws://{bind}:{feed.port}", flush=True)
        return feed


def main():
    # Keep the original capture/calibration/game path as the default.  The new
    # flag delegates all remaining arguments to Boyu's multiplayer runner.
    if "--multiplayer" in sys.argv[1:]:
        from backend.multiplayer_app import main as multiplayer_main
        multiplayer_main([arg for arg in sys.argv[1:] if arg != "--multiplayer"])
        return
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--multiplayer", action="store_true",
                        help="open cooperative/keyword modes; use --multiplayer --help for their options")
    parser.add_argument("--live", action="store_true", help="start dual-board capture")
    parser.add_argument("--host", help="ESP32 IP with Wi-Fi and capture already started")
    parser.add_argument("--serial", help="serial override when starting the ESP32")
    parser.add_argument("--port", type=int, default=0, help="HTTP port; default finds a free port")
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
    parser.add_argument("--array", type=Path, default=ROOT / "config" / "array.json", help="microphone geometry file")
    parser.add_argument("--calibration", type=Path, help="saved zero-elevation calibration file; defaults to calibration.json beside --array")
    parser.add_argument("--speech-model", type=Path, help="local Vosk English model directory")
    parser.add_argument("--keyword-model", type=Path, help="local English sherpa-onnx GigaSpeech keyword model directory")
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--game", action="store_true", help="open the Snake page directly")
    args = parser.parse_args()
    if (args.host or args.serial or args.spi) and not args.live:
        parser.error("--host, --serial, and --spi require --live")
    if args.host and (args.serial or args.spi):
        parser.error("Cannot combine --host with --serial or --spi")
    if args.ws_port is not None and not 0 <= args.ws_port <= 65535:
        parser.error("--ws-port must be from 0 to 65535")
    mode = "live" if args.live else "demo"
    speech_model = ROOT / "models" / MODEL_NAME
    keyword_model = ROOT / "models" / KEYWORD_MODEL_NAME
    calibration_path = args.calibration or args.array.with_name("calibration.json")
    engine = Engine(mode, Localizer(args.array), args.speech_model or (speech_model if speech_model.is_dir() else None),
                    args.keyword_model or (keyword_model if keyword_model.is_dir() else None),
                    calibration_path=calibration_path)
    if args.game:
        engine.set_audio("trigger_input", "clap")
    with ThreadingHTTPServer((args.bind, args.port), handler_for(engine)) as server:
        feed = None
        try:
            feed = start_acoustic_feed(args.bind, args.ws_port, server.server_port, disabled=args.no_ws)
        except OSError as exc:
            parser.error(f"Cannot open WebSocket port: {exc}")
        engine.set_acoustic_feed(feed)
        worker = None
        if args.live:
            worker = threading.Thread(target=engine.start_live, args=(args,), daemon=True)
            worker.start()
        display_host = "127.0.0.1" if args.bind == "0.0.0.0" else args.bind
        url = f"http://{display_host}:{server.server_port}/" + ("snake" if args.game else "")
        ws_note = f"   |   WS ws://{display_host}:{feed.port}" if feed is not None else ""
        print(f"Open {url}{ws_note}   |   Ctrl+C to stop", flush=True)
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
            if engine.speech is not None:
                engine.speech.close()


if __name__ == "__main__":
    main()
