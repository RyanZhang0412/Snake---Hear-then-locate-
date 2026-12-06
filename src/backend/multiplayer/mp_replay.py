"""Recorded-transient playback with explicitly assigned player direction.

This is an offline-input demonstration, not array localization. It uses the
normal cooperative bridge's vector rules and sample-based 350 ms grouping.
"""
from copy import deepcopy
from pathlib import Path
import threading
import time

from algorithms.localization.localize import RATE
from backend.multiplayer.mp_bridge import MultiplayerBridge, number


def replay_config(config, plan):
    result = deepcopy(config)
    person = plan["player"]
    result["mode"] = "cooperative"
    result["cooperative"]["players"] = [{
        "id": person["id"], "name": "Recorded player", "color": "#57e3a4",
        "azimuth": person["azimuth"], "elevation": person["elevation"], "gain": 1.,
    }]
    result["cooperative"]["rms_reference"] = plan["reference_rms"]
    return result


def compile_controls(plan, config):
    """Produce the same grouped controls for the web replay and video export."""
    clock = [0.]
    bridge = MultiplayerBridge(replay_config(config, plan), clock=lambda: clock[0])
    events = []
    batch_samples = round(bridge.config["cooperative"]["batch_ms"] * RATE / 1000)
    pending_end = None
    cursor = 0

    def collect(at):
        nonlocal cursor
        packet = bridge.read_events(cursor)
        for control in packet["events"]:
            control["source"] = "audio-replay"
            events.append({"at": float(at), "control": control})
        cursor = packet["cursor"]

    for attack in plan["events"]:
        sample = round(float(attack["at"]) * RATE)
        if pending_end is not None and sample > pending_end:
            bridge.advance_audio(pending_end)
            collect(pending_end / RATE)
            pending_end = None
        bridge.receive_claps([{"player_id": plan["player"]["id"], "rms": attack["rms"]}],
                             sample, wait_for_watermark=True)
        if pending_end is None:
            pending_end = sample + batch_samples
    if pending_end is not None:
        bridge.advance_audio(pending_end)
        collect(pending_end / RATE)
    duration = number(plan["source"]["duration"], "recording duration", .001, 3600.)
    return {"duration": duration, "fps": 25,
            "events": [event for event in events if event["at"] <= duration],
            "roster": bridge.snapshot()["players"], "mode": "cooperative",
            "audio_plan": deepcopy(plan)}


class AudioReplay:
    """One local playback timeline. No audio bytes are uploaded to any service."""

    def __init__(self, bridge, plan, schedule, audio_path, clock=time.monotonic):
        self.bridge = bridge
        self.plan = plan
        self.schedule = schedule
        self.audio_path = Path(audio_path).resolve()
        self.clock = clock
        self.lock = threading.RLock()
        self.duration = schedule["duration"]
        self.position = 0.
        self.anchor = None
        self.playing = False
        self.ended = False
        self.needs_restart = False
        self.index = 0
        self.last_control = None
        self.last_poll = self.clock()
        self.notice = "Ready. Direction is assigned; sound levels come from the recording."

    def _publish(self, event):
        control = deepcopy(event["control"] if "control" in event else event)
        for name in ("id", "epoch", "type"):
            control.pop(name, None)
        control["source"] = "audio-replay"
        direction = control.pop("dir")
        with self.bridge.lock:
            self.bridge._publish(direction=direction, **control)
        control["dir"] = direction
        self.last_control = control

    def _advance(self, now):
        if not self.playing:
            return
        self.position = min(self.duration, max(0., now - self.anchor))
        events = self.schedule["events"]
        while self.index < len(events) and events[self.index]["at"] <= self.position:
            self._publish(events[self.index])
            self.index += 1
        if self.position >= self.duration:
            self.playing = False
            self.ended = True
            self.anchor = None
            self.bridge.stop_all("replay-end")
            self.notice = "Recording finished. Restart to replay the same test."

    def poll(self):
        with self.lock:
            now = self.clock()
            if self.playing and now - self.last_poll > 1.25:
                # The visual game is client-side. Hold the last observed timeline
                # instead of catching up a whole outage as a burst of controls.
                self.playing = False
                self.anchor = None
                self.needs_restart = True
                self.bridge.stop_all("disconnect")
                self.notice = "Connection lost. Restart the recording to synchronize audio and game."
            else:
                self._advance(now)
            self.last_poll = now
            return self._snapshot()

    def _snapshot(self):
        person = self.plan["player"]
        return {
            "duration": self.duration, "position": self.position,
            "playing": self.playing, "ended": self.ended,
            "needs_restart": self.needs_restart,
            "event_count": len(self.plan["events"]), "commands_sent": self.index,
            "source_name": self.audio_path.name,
            "simulated_direction": {"azimuth": person["azimuth"], "elevation": person["elevation"]},
            "direction_source": "assigned_simulation", "detector": "transient_candidate",
            "player_id": person["id"], "rms_reference": self.plan["reference_rms"],
            "source_channels": self.plan["source"]["source_channels"],
            "source_sample_rate": self.plan["source"]["source_sample_rate"],
            "batch_ms": self.bridge.config["cooperative"]["batch_ms"],
            "notice": self.notice,
        }

    def action(self, action):
        if action not in ("start", "pause", "restart"):
            raise ValueError("replay action must be start, pause, or restart")
        with self.lock:
            self.poll()
            now = self.clock()
            if action == "restart":
                self._restart()
            elif action == "pause":
                self.playing = False
                self.anchor = None
                self.bridge.stop_all("replay-pause")
                self.notice = "Recording paused."
            else:
                if self.needs_restart:
                    raise ValueError("Restart the recording to synchronize after connection loss")
                if self.ended:
                    self._restart()
                if not self.playing:
                    self.anchor = now - self.position
                    self.playing = True
                    if self.last_control is not None:
                        self._publish(self.last_control)
                    self.notice = "Playing recorded transients with an assigned direction."
            self.last_poll = now
            return self._snapshot()

    def _restart(self):
        self.bridge.reset()
        self.position = 0.
        self.index = 0
        self.playing = self.ended = False
        self.needs_restart = False
        self.anchor = self.last_control = None
        self.notice = "New round. Press Start to replay from the beginning."


def byte_range(header, size):
    """One HTTP bytes range; return inclusive start/end or raise ValueError."""
    if not header:
        return 0, size - 1
    if not header.startswith("bytes=") or "," in header:
        raise ValueError("unsupported byte range")
    start, separator, end = header[6:].partition("-")
    if not separator:
        raise ValueError("invalid byte range")
    try:
        if not start:
            count = int(end)
            if count <= 0:
                raise ValueError("invalid suffix length")
            return max(0, size - count), size - 1
        left = int(start)
        right = size - 1 if not end else min(int(end), size - 1)
    except ValueError as exc:
        raise ValueError("invalid byte range") from exc
    if not 0 <= left <= right < size:
        raise ValueError("range is outside file")
    return left, right
