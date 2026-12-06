"""Recorded input replay uses original vector/group rules and bounded local media."""
from copy import deepcopy
from http.server import ThreadingHTTPServer
import json
from pathlib import Path
import tempfile
import threading
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from algorithms.localization.localize import Localizer
from backend.multiplayer.mp_bridge import MultiplayerBridge, load_config
from backend.multiplayer.mp_replay import AudioReplay, byte_range, compile_controls, replay_config
from backend.multiplayer_app import MultiplayerEngine, multiplayer_handler_for

ROOT = Path(__file__).resolve().parents[1]


class Clock:
    def __init__(self):
        self.now = 100.

    def __call__(self):
        return self.now


def plan():
    return {
        "source": {"duration": 2., "source_channels": 2, "source_sample_rate": 48000},
        "player": {"id": "p1", "azimuth": 90., "elevation": 0.},
        "reference_rms": .12,
        "events": [{"at": .1, "rms": .12}, {"at": .3, "rms": .06},
                   {"at": 1.2, "rms": .06}],
    }


class ReplayRulesTests(unittest.TestCase):
    def setUp(self):
        self.config = load_config(ROOT / "config" / "multiplayer_config.json")
        self.plan = plan()
        self.clock = Clock()
        self.bridge = MultiplayerBridge(replay_config(self.config, self.plan), clock=self.clock)
        self.schedule = compile_controls(self.plan, self.config)
        self.replay = AudioReplay(self.bridge, self.plan, self.schedule, "example.wav", self.clock)

    def test_schedule_uses_same_350ms_group_and_rms_vector_weights(self):
        events = self.schedule["events"]
        self.assertEqual(len(events), 2)
        self.assertAlmostEqual(events[0]["at"], .45)
        self.assertAlmostEqual(events[1]["at"], 1.55)
        self.assertAlmostEqual(events[0]["control"]["speed"], 1.)
        self.assertAlmostEqual(events[1]["control"]["speed"], .5)
        self.assertAlmostEqual(events[0]["control"]["dir"][0], 1.)
        self.assertEqual(self.config["cooperative"]["players"][0]["azimuth"], None)

    def test_start_pause_resume_finish_maintain_time_and_stop(self):
        self.replay.action("start")
        self.clock.now += .46
        self.assertAlmostEqual(self.replay.poll()["position"], .46)
        self.assertEqual(self.bridge.read_events()["controls"][0]["speed"], 1.)
        self.replay.action("pause")
        self.assertTrue(self.bridge.read_events()["controls"][0]["stop"])
        self.clock.now += 10.
        self.assertAlmostEqual(self.replay.poll()["position"], .46)
        self.replay.action("start")
        self.assertEqual(self.bridge.read_events()["controls"][0]["speed"], 1.)
        self.clock.now += 1.1
        self.replay.poll()
        self.assertAlmostEqual(self.bridge.read_events()["controls"][0]["speed"], .5)
        self.clock.now += .45
        state = self.replay.poll()
        self.assertTrue(state["ended"])
        self.assertFalse(state["playing"])
        self.assertTrue(self.bridge.read_events()["controls"][0]["stop"])

    def test_restart_changes_epoch_and_rewinds_without_starting(self):
        old = self.bridge.epoch
        self.replay.action("start")
        self.clock.now += .6
        self.replay.poll()
        state = self.replay.action("restart")
        self.assertNotEqual(old, self.bridge.epoch)
        self.assertEqual(state["position"], 0.)
        self.assertEqual(state["commands_sent"], 0)
        self.assertFalse(state["playing"])
        self.assertTrue(all(c["stop"] for c in self.bridge.read_events()["controls"]))

    def test_network_gap_holds_last_seen_position_without_replaying_backlog(self):
        self.replay.action("start")
        self.clock.now += .5
        self.replay.poll()
        cursor = self.bridge.cursor
        self.clock.now += 3.
        state = self.replay.poll()
        self.assertEqual(state["position"], .5)
        self.assertFalse(state["playing"])
        self.assertEqual(state["commands_sent"], 1)
        self.assertTrue(all(c["stop"] for c in self.bridge.read_events(cursor)["events"]))

    def test_metadata_distinguishes_recorded_strength_from_assigned_direction(self):
        state = self.replay.poll()
        self.assertEqual(state["detector"], "transient_candidate")
        self.assertEqual(state["direction_source"], "assigned_simulation")
        self.assertEqual(state["source_channels"], 2)
        self.assertEqual(state["event_count"], 3)
        with self.assertRaises(ValueError):
            self.replay.action("seek")

    def test_byte_ranges_include_suffix_open_range_and_reject_unsatisfiable(self):
        self.assertEqual(byte_range(None, 100), (0, 99))
        self.assertEqual(byte_range("bytes=20-", 100), (20, 99))
        self.assertEqual(byte_range("bytes=-12", 100), (88, 99))
        self.assertEqual(byte_range("bytes=0-999", 100), (0, 99))
        for value in ("bytes=100-", "bytes=40-20", "bytes=-0", "bytes=0-1,5-8", "items=0-1"):
            with self.assertRaises(ValueError):
                byte_range(value, 100)


class ReplayHTTPTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.audio = Path(self.temp.name) / "clip.wav"
        self.audio.write_bytes(bytes(range(128)))
        self.config = load_config(ROOT / "config" / "multiplayer_config.json")
        self.plan = plan()
        self.engine = MultiplayerEngine("demo", Localizer(ROOT / "config" / "array.json"),
                                        replay_config(self.config, self.plan))
        self.clock = Clock()
        self.engine.replay = AudioReplay(
            self.engine.mp, self.plan, compile_controls(self.plan, self.config),
            self.audio, self.clock)
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), multiplayer_handler_for(self.engine))
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f"http://127.0.0.1:{self.server.server_port}"

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)
        self.engine.close_multiplayer()
        self.temp.cleanup()

    def request(self, path, payload=None, headers=None):
        data = None if payload is None else json.dumps(payload).encode()
        req = Request(self.base + path, data=data,
                      headers={"X-Array-UI": "local", "Content-Type": "application/json",
                               **(headers or {})})
        try:
            response = urlopen(req, timeout=3)
        except HTTPError as exc:
            response = exc
        with response:
            raw = response.read()
            body = json.loads(raw) if "application/json" in response.headers.get("Content-Type", "") else raw
            return response.status, body, response.headers

    def test_replay_state_controls_and_mode_isolation(self):
        status, state, _ = self.request("/api/mp/state")
        self.assertEqual(status, 200)
        self.assertEqual(state["input_mode"], "replay")
        self.assertFalse(state["calibrated"])
        for path, payload in (("/api/mp/mode", {"mode": "competitive"}),
                              ("/api/mp/demo", {"type": "claps", "players": []}),
                              ("/api/mp/register", {"player_id": "p1", "azimuth": 0})):
            self.assertEqual(self.request(path, payload)[0], 400)
        self.request("/api/mp/replay", {"action": "start"})
        self.clock.now += .5
        _, packet, _ = self.request("/api/mp/events?after=0")
        self.assertTrue(packet["replay"]["playing"])
        self.assertTrue(packet["events"])
        self.assertEqual(packet["events"][-1]["source"], "audio-replay")
        self.request("/api/mp/replay", {"action": "pause"})
        self.assertTrue(self.engine.mp.read_events()["controls"][0]["stop"])

    def test_browser_media_can_fetch_byte_ranges_only_from_selected_file(self):
        status, data, headers = self.request("/api/mp/replay-audio", headers={"Range": "bytes=12-23"})
        self.assertEqual(status, 206)
        self.assertEqual(data, bytes(range(12, 24)))
        self.assertEqual(headers["Content-Range"], "bytes 12-23/128")
        self.assertEqual(headers["Content-Type"], "audio/wav")
        self.assertEqual(self.request("/api/mp/replay-audio", headers={"Range": "bytes=999-"})[0], 416)
        self.assertEqual(self.request("/api/mp/replay-audio")[1], self.audio.read_bytes())


if __name__ == "__main__":
    unittest.main()
