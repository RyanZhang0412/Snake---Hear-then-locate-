"""Thread-safe event bridge for registered claps and keyword-owned snakes.

The bridge is independent of capture and HTTP. It never treats a PHAT score as
loudness. Audio sample indices group live clap onsets. Live capture advances a
classified-audio watermark to finish batches; direct callers can use a clock.
"""
from collections import deque
from copy import deepcopy
import json
import math
from pathlib import Path
import re
import threading
import time
import uuid

from algorithms.localization.localize import RATE
from backend.multiplayer.multiplayer_core import combine_vectors, direction_vector
from backend.multiplayer.multiplayer_speech import KeywordRouter

MODES = ("cooperative", "competitive")


def number(value, name, minimum, maximum):
    if (isinstance(value, bool) or not isinstance(value, (int, float))
            or not math.isfinite(value) or not minimum <= value <= maximum):
        raise ValueError(f"{name} must be a finite number from {minimum} to {maximum}")
    return float(value)


def angles(azimuth, elevation):
    azimuth = number(azimuth, "azimuth", -36000, 36000) % 360
    elevation = None if elevation is None else number(elevation, "elevation", -90, 90)
    return azimuth, elevation


def load_config(path):
    value = json.loads(Path(path).read_text(encoding="utf-8"))
    return validate_config(value)


def validate_config(value):
    if not isinstance(value, dict) or value.get("version") != 1:
        raise ValueError("multiplayer config requires version 1")
    config = deepcopy(value)
    if config.get("mode") not in MODES:
        raise ValueError("mode must be cooperative or competitive")
    for mode, maximum in (("cooperative", 10), ("competitive", 4)):
        section = config.get(mode)
        if not isinstance(section, dict):
            raise ValueError(f"missing {mode} configuration")
        players = section.get("players")
        if not isinstance(players, list) or not 1 <= len(players) <= maximum:
            raise ValueError(f"{mode} requires 1 to {maximum} players")
        seen = set()
        for player in players:
            if not isinstance(player, dict):
                raise ValueError("players must be objects")
            key = player.get("id")
            if (not isinstance(key, str) or not re.fullmatch(r"[a-zA-Z0-9_-]{1,32}", key)
                    or key in seen):
                raise ValueError("player IDs must be unique simple identifiers")
            seen.add(key)
            if not isinstance(player.get("name"), str) or not 1 <= len(player["name"]) <= 60:
                raise ValueError("player names must contain 1 to 60 characters")
            if not re.fullmatch(r"#[0-9a-fA-F]{6}", player.get("color", "")):
                raise ValueError("player colors must be six-digit hex colors")
            if mode == "cooperative":
                player["gain"] = number(player.get("gain", 1.), "gain", .01, 100)
                if player.get("azimuth") is not None:
                    player["azimuth"], player["elevation"] = angles(
                        player["azimuth"], player.get("elevation"))
                elif player.get("elevation") is not None:
                    raise ValueError("a registration needs azimuth as well as elevation")
    coop = config["cooperative"]
    for key, default, lo, hi in (
        ("batch_ms", 350, 50, 1500), ("rms_reference", .02, 1e-6, 1),
        ("max_speed", 1.8, .05, 1.8), ("dead_zone", .03, .0001, .5),
        ("registration_seconds", 12, 3, 60), ("minimum_separation_deg", 12, 1, 90),
    ):
        coop[key] = number(coop.get(key, default), key, lo, hi)
    comp = config["competitive"]
    for key, default, lo, hi in (
        ("speed", .7, .05, 1.8), ("min_confidence", .65, 0, 1),
        ("cooldown_ms", 350, 0, 3000),
    ):
        comp[key] = number(comp.get(key, default), key, lo, hi)
    KeywordRouter(comp["players"], comp["min_confidence"])
    if not isinstance(config.get("estimator", {}), dict):
        raise ValueError("estimator settings must be an object")
    return config


class MultiplayerBridge:
    """Own one game session, fixed registrations and a bounded event stream."""

    def __init__(self, config, input_mode="demo", clock=time.monotonic):
        if input_mode not in ("demo", "live"):
            raise ValueError("input_mode must be demo or live")
        self.config = validate_config(config)
        self.input_mode = input_mode
        self.clock = clock
        self.lock = threading.RLock()
        self.mode = self.config["mode"]
        self.rosters = {mode: deepcopy(self.config[mode]["players"]) for mode in MODES}
        if input_mode == "demo":
            # These are visibly labelled simulation positions, not measured data.
            players = self.rosters["cooperative"]
            for index, player in enumerate(players):
                if player.get("azimuth") is None:
                    player.update(azimuth=360 * index / len(players), elevation=0.)
                player["registration_source"] = "demo"
        else:
            for player in self.rosters["cooperative"]:
                if player.get("azimuth") is not None:
                    player["registration_source"] = "config"
        self.router = KeywordRouter(self.rosters["competitive"],
                                    self.config["competitive"]["min_confidence"])
        self.cursor = 0
        self.events = deque(maxlen=256)
        self.controls = {}
        self.pending = {}
        self.pending_sample = None
        self.pending_deadline = None
        self.registration = None
        self.last_clap_sample = None
        self.last_keyword = {}
        self.diagnostics = {}
        self.status = "Demo input ready." if input_mode == "demo" else "Waiting for live audio."
        self.epoch = uuid.uuid4().hex

    def registrations(self):
        with self.lock:
            return deepcopy([p for p in self.rosters["cooperative"]
                             if p.get("azimuth") is not None])

    def _player(self, player_id):
        for player in self.rosters["cooperative"]:
            if player["id"] == player_id:
                return player
        raise ValueError("unknown cooperative player")

    def _publish(self, snake_id, direction, speed, *, stop=False, source, **extra):
        self.cursor += 1
        event = {
            "id": self.cursor, "epoch": self.epoch, "type": "control",
            "snake_id": snake_id, "dir": [float(v) for v in direction],
            "speed": float(speed), "stop": bool(stop), "source": source, **extra,
        }
        self.events.append(event)
        self.controls[snake_id] = event
        return event

    def _new_session(self):
        self.epoch = uuid.uuid4().hex
        self.events.clear()
        self.controls.clear()
        self.pending.clear()
        self.pending_sample = self.pending_deadline = None
        self.registration = None
        self.last_clap_sample = None
        self.last_keyword.clear()
        self.diagnostics = {}
        ids = ["shared"] if self.mode == "cooperative" else [
            player["id"] for player in self.rosters["competitive"]]
        for snake_id in ids:
            self._publish(snake_id, [0, 0, 0], 0, stop=True, source="reset")

    def reset(self):
        with self.lock:
            self._new_session()
            self.status = "Round reset. Registered directions retained."

    def set_mode(self, mode):
        if mode not in MODES:
            raise ValueError("mode must be cooperative or competitive")
        with self.lock:
            self.mode = mode
            self._new_session()
            self.status = ("Clap along registered directions." if mode == "cooperative"
                           else "Say your own keyword, one player at a time.")

    def arm_registration(self, player_id):
        with self.lock:
            if self.input_mode != "live" or self.mode != "cooperative":
                raise ValueError("live registration is available in cooperative live mode")
            self._player(player_id)
            self.stop_all("registration")
            self.registration = {
                "player_id": player_id,
                "deadline": self.clock() + self.config["cooperative"]["registration_seconds"],
                "token": uuid.uuid4().hex,
            }
            self.status = f"{player_id}: clap once by yourself to register."

    def _register(self, player_id, azimuth, elevation, source):
        player = self._player(player_id)
        azimuth, elevation = angles(azimuth, elevation)
        vector = direction_vector(azimuth, elevation or 0.)
        separation = self.config["cooperative"]["minimum_separation_deg"]
        for other in self.rosters["cooperative"]:
            if other["id"] == player_id or other.get("azimuth") is None:
                continue
            other_vector = direction_vector(other["azimuth"], other.get("elevation") or 0.)
            cosine = sum(float(a) * float(b) for a, b in zip(vector, other_vector))
            if cosine > math.cos(math.radians(separation)):
                raise ValueError(f"Direction too close to {other['id']}; stand farther apart.")
        player.update(azimuth=azimuth, elevation=elevation, registration_source=source)
        self.registration = None
        self.pending.clear()
        self.pending_sample = self.pending_deadline = None
        self.status = f"{player_id} registered at {azimuth:.0f} degrees."

    def register_demo(self, player_id, azimuth, elevation=0.):
        with self.lock:
            if self.input_mode != "demo":
                raise ValueError("manual simulated registration is disabled in live mode")
            self._register(player_id, azimuth, elevation, "demo")

    def register_manual(self, player_id, azimuth, elevation=0.):
        """Register a player's known physical direction over the control protocol."""
        with self.lock:
            self._register(player_id, azimuth, elevation, "manual")

    def register_live_estimate(self, estimate, *, expected_epoch=None, registration_token=None):
        with self.lock:
            self.tick()
            if expected_epoch is not None and self.epoch != expected_epoch:
                return False
            if self.registration is None:
                return False
            if registration_token is not None and self.registration["token"] != registration_token:
                return False
            if (not isinstance(estimate, dict) or estimate.get("azimuth") is None
                    or estimate.get("score", 0) < .28):
                self.status = "Registration uncertain. One person should clap again."
                return False
            try:
                self._register(self.registration["player_id"], estimate["azimuth"],
                               estimate.get("elevation"), "clap")
            except ValueError as exc:
                self.status = str(exc)
                return False
            return True

    def _checked_contributions(self, contributions):
        if not isinstance(contributions, list) or len(contributions) > 10:
            raise ValueError("claps must be a list of up to ten player contributions")
        registered = {player["id"] for player in self.registrations()}
        checked = []
        for item in contributions:
            if not isinstance(item, dict) or item.get("player_id") not in registered:
                raise ValueError("clap contribution needs a registered player_id")
            rms = number(item.get("rms"), "rms", 0, 1)
            contribution = {"player_id": item["player_id"], "rms": rms}
            if "rms_uncertainty" in item:
                contribution["rms_uncertainty"] = number(
                    item["rms_uncertainty"], "rms_uncertainty", 0, 1)
            if "confidence" in item:
                contribution["confidence"] = number(item["confidence"], "confidence", 0, 1)
            checked.append(contribution)
        return checked

    def _combine(self, contributions, source):
        coop = self.config["cooperative"]
        mixed = combine_vectors(contributions, self.registrations(),
                                rms_reference=coop["rms_reference"],
                                max_speed=coop["max_speed"], dead_zone=coop["dead_zone"])
        # The localizer uses x=front,y=right. Browser control uses x=right,y=front.
        d = mixed["dir"] if mixed["dir"] is not None else [0., 0., 0.]
        event = self._publish(
            "shared", [d[1], d[0], d[2]], mixed["speed"], stop=mixed["stop"],
            source=source, contributors=mixed["contributors"],
            resultant=[float(v) for v in mixed["vector"]],
            magnitude=float(mixed["magnitude"]),
            stop_reason=mixed.get("stop_reason"), uncertainty=mixed.get("uncertainty", 0.),
        )
        if event["stop"]:
            self.status = {
                "uncertain_resultant": "Resultant uncertain: shared snake stopped.",
                "quiet": "No active clap contribution: shared snake stopped.",
                "cancelled": "Vectors cancel: shared snake stopped.",
            }.get(event["stop_reason"], "Shared snake stopped.")
        else:
            self.status = f"Combined {len(mixed['contributors'])} registered player(s)."
        return event

    def receive_claps(self, contributions, sample, diagnostics=None, *, expected_epoch=None,
                      wait_for_watermark=False):
        """Accumulate unique onset results; classifier/display duplicates do not add force."""
        with self.lock:
            if expected_epoch is not None and self.epoch != expected_epoch:
                return
            if self.mode != "cooperative" or self.registration is not None:
                return
            if self.last_clap_sample is not None and sample <= self.last_clap_sample:
                return
            checked = self._checked_contributions(contributions)
            self.last_clap_sample = sample
            self.diagnostics = deepcopy(diagnostics or {})
            if not checked:
                if self.diagnostics.get("ambiguous"):
                    self.pending.clear()
                    self.pending_sample = self.pending_deadline = None
                    self._publish("shared", [0, 0, 0], 0, stop=True,
                                  source="live-claps", stop_reason="uncertain_resultant")
                    self.status = "Player contributions uncertain: shared snake stopped."
                else:
                    self.status = "Clap received, but no registered player could be identified."
                return
            seconds = self.config["cooperative"]["batch_ms"] / 1000
            batch_samples = round(seconds * RATE)
            if self.pending_sample is not None and sample - self.pending_sample > batch_samples:
                self._flush()
            if self.pending_sample is None:
                self.pending_sample = sample
                # Classification is delivered in hops and can arrive late. A
                # live round ends only after capture has classified its entire
                # sample interval, never merely 350 ms after the first delivery.
                self.pending_deadline = None if wait_for_watermark else self.clock() + seconds
            for item in checked:
                player_id = item["player_id"]
                previous = self.pending.get(player_id)
                if previous is None or item["rms"] > previous["rms"]:
                    self.pending[player_id] = item

    def advance_audio(self, processed_sample, *, expected_epoch=None):
        """All eligible onset callbacks through this sample have been delivered."""
        with self.lock:
            if expected_epoch is not None and self.epoch != expected_epoch:
                return
            if self.pending_sample is None or self.pending_deadline is not None:
                return
            batch_samples = round(self.config["cooperative"]["batch_ms"] * RATE / 1000)
            if processed_sample >= self.pending_sample + batch_samples:
                self._flush()

    def _flush(self):
        if self.pending:
            self._combine(list(self.pending.values()), "live-claps")
        self.pending.clear()
        self.pending_sample = self.pending_deadline = None

    def tick(self):
        with self.lock:
            now = self.clock()
            if self.registration is not None and now >= self.registration["deadline"]:
                self.registration = None
                self.status = "Registration timed out. Select that player and clap again."
            if self.pending_deadline is not None and now >= self.pending_deadline:
                self._flush()

    def receive_keyword(self, result, *, expected_epoch=None):
        with self.lock:
            if expected_epoch is not None and self.epoch != expected_epoch:
                return None
            if self.mode != "competitive" or not isinstance(result, dict):
                return None
            key = result.get("player_id")
            player = self.router.players.get(key)
            if player is None or result.get("keyword") != player["keyword"]:
                raise ValueError("keyword does not match its player")
            number(result.get("confidence"), "confidence",
                   self.config["competitive"]["min_confidence"], 1)
            direction = result.get("direction", {})
            azimuth, elevation = direction.get("azimuth"), direction.get("elevation")
            if azimuth is None:
                if elevation is None or abs(elevation) < 88:
                    raise ValueError("keyword has no reliable acoustic direction")
                azimuth = 0.
            azimuth, elevation = angles(azimuth, elevation)
            now = self.clock()
            if now - self.last_keyword.get(key, -math.inf) < (
                    self.config["competitive"]["cooldown_ms"] / 1000):
                return None
            self.last_keyword[key] = now
            v = direction_vector(azimuth, elevation or 0.)
            event = self._publish(
                key, [v[1], v[0], v[2]], self.config["competitive"]["speed"],
                source="demo-keyword" if self.input_mode == "demo" else "live-keyword",
                keyword=player["keyword"], confidence=float(result["confidence"]),
            )
            self.status = f"{player['keyword'].title()} steered its own snake."
            return event

    def demo(self, request):
        with self.lock:
            if self.input_mode != "demo":
                raise ValueError("demo injection is disabled during live capture")
            if not isinstance(request, dict):
                raise ValueError("expected a demo input object")
            if request.get("type") == "claps":
                if self.mode != "cooperative":
                    raise ValueError("clap vectors require cooperative mode")
                checked = self._checked_contributions(request.get("players"))
                return self._combine(checked, "demo-claps")
            if request.get("type") == "keyword":
                if self.mode != "competitive":
                    raise ValueError("keywords require competitive mode")
                text = request.get("keyword")
                if not isinstance(text, str):
                    raise ValueError("keyword must be text")
                phrase = " ".join(text.lower().split())
                result = self.router.match_result({
                    "text": phrase,
                    "result": [{"word": word, "conf": 1.} for word in phrase.split()],
                })
                if result is None:
                    raise ValueError("use exactly one configured player keyword")
                result["direction"] = {"azimuth": request.get("azimuth"),
                                       "elevation": request.get("elevation", 0.)}
                return self.receive_keyword(result)
            raise ValueError("demo type must be claps or keyword")

    def stop_all(self, source="stop"):
        with self.lock:
            self.pending.clear()
            self.pending_sample = self.pending_deadline = None
            ids = ["shared"] if self.mode == "cooperative" else [
                player["id"] for player in self.rosters["competitive"]]
            for snake_id in ids:
                current = self.controls.get(snake_id)
                if current and not current["stop"]:
                    self._publish(snake_id, [0, 0, 0], 0, stop=True, source=source)

    def set_status(self, status):
        with self.lock:
            self.status = str(status)

    def snapshot(self):
        with self.lock:
            self.tick()
            players = deepcopy(self.rosters[self.mode])
            for player in players:
                player["registered"] = (player.get("azimuth") is not None
                                        if self.mode == "cooperative" else True)
            return {
                "mode": self.mode, "input_mode": self.input_mode, "epoch": self.epoch,
                "players": players, "status": self.status, "cursor": self.cursor,
                "registration": deepcopy(self.registration),
                "diagnostics": deepcopy(self.diagnostics),
                "registered_count": len(self.registrations()),
                "batch_ms": self.config["cooperative"]["batch_ms"],
                "rms_reference": self.config["cooperative"]["rms_reference"],
                "max_speed": self.config["cooperative"]["max_speed"],
            }

    def read_events(self, after=None):
        with self.lock:
            self.tick()
            if after is not None and (isinstance(after, bool) or not isinstance(after, int) or after < 0):
                raise ValueError("after must be a nonnegative integer")
            oldest = self.events[0]["id"] if self.events else self.cursor + 1
            resync = after is not None and (after < oldest - 1 or after > self.cursor)
            return {
                "cursor": self.cursor, "epoch": self.epoch, "mode": self.mode,
                "events": deepcopy([event for event in self.events
                                    if after is not None and event["id"] > after]),
                "controls": deepcopy(list(self.controls.values())),
                "resync": resync,
            }
