"""Session, Spoken Bond vector sum, and keyword-routing tests without hardware."""
from pathlib import Path
import sys
import unittest

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from backend.multiplayer.mp_bridge import MultiplayerBridge, load_config

ROOT = Path(__file__).resolve().parents[1]


class Clock:
    def __init__(self):
        self.now = 100.

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += seconds


class BridgeTests(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.config = load_config(ROOT / "config" / "multiplayer_config.json")
        self.bridge = MultiplayerBridge(self.config, clock=self.clock)

    def bond(self, *players):
        return self.bridge.demo({"type": "bond", "players": [
            {"player_id": player, "rms": rms} for player, rms in players]})

    def test_ten_demo_positions_are_visible_and_live_starts_clear(self):
        state = self.bridge.snapshot()
        self.assertEqual(len(state["players"]), 10)
        self.assertEqual(state["registered_count"], 10)
        self.assertTrue(all(player["registration_source"] == "demo" for player in state["players"]))
        self.assertEqual([player["azimuth"] for player in state["players"]], list(range(0, 360, 36)))
        live = MultiplayerBridge(self.config, input_mode="live", clock=self.clock)
        self.assertEqual(live.snapshot()["registered_count"], 0)
        self.assertEqual(self.config["cooperative"]["players"][0]["azimuth"], None)

    def test_registered_vectors_are_weighted_by_linear_received_rms(self):
        event = self.bond(("p1", .02), ("p6", .01))
        np.testing.assert_allclose(event["resultant"], [.5, 0, 0], atol=1e-12)
        np.testing.assert_allclose(event["dir"], [0, 1, 0], atol=1e-12)
        self.assertAlmostEqual(event["speed"], .5)
        self.assertFalse(event["stop"])
        self.assertEqual(event["contributors"][0]["keyword"], "snake")
        louder = self.bond(("p1", .04), ("p6", .02))
        self.assertAlmostEqual(louder["speed"], 1.)

    def test_opposite_and_ten_equal_voices_stop_the_snake(self):
        for inputs in ((("p1", .02), ("p6", .02)),
                       tuple((f"p{i}", .02) for i in range(1, 11))):
            event = self.bond(*inputs)
            self.assertTrue(event["stop"])
            self.assertEqual(event["speed"], 0)
            np.testing.assert_allclose(event["dir"], [0, 0, 0], atol=1e-12)

    def test_loudness_is_clipped_only_at_speed_limit(self):
        event = self.bond(("p1", 1.))
        self.assertEqual(event["speed"], self.config["cooperative"]["max_speed"])
        self.assertEqual(event["contributors"][0]["weight"], 50.)

    def test_duplicate_player_entries_do_not_add_force(self):
        duplicate = self.bond(("p1", .02), ("p1", .01))
        self.assertAlmostEqual(duplicate["speed"], 1.)
        self.assertEqual(len(duplicate["contributors"]), 1)

    def test_reset_and_mode_switch_discard_old_commands(self):
        first = self.bond(("p1", .02))
        epoch = self.bridge.epoch
        self.bridge.reset()
        self.clock.advance(1)
        new = self.bridge.read_events(first["id"])
        self.assertNotEqual(new["epoch"], epoch)
        self.assertTrue(all(e["stop"] and e["source"] == "reset" for e in new["events"]))
        self.assertEqual(self.bridge.snapshot()["registered_count"], 10)
        self.bridge.set_mode("competitive")
        state = self.bridge.read_events(0)
        self.assertEqual({e["snake_id"] for e in state["controls"]}, {"p1", "p2", "p3", "p4"})
        self.assertTrue(all(e["stop"] for e in state["controls"]))

    def test_initial_read_does_not_replay_but_current_controls_enable_resync(self):
        self.bond(("p1", .02))
        first = self.bridge.read_events()
        self.assertEqual(first["events"], [])
        self.assertEqual(len(first["controls"]), 1)
        unknown = self.bridge.read_events(999)
        self.assertTrue(unknown["resync"])
        self.assertEqual(unknown["controls"], first["controls"])
        for value in (-1, True, 1.5):
            with self.assertRaises(ValueError):
                self.bridge.read_events(value)

    def test_different_keywords_at_same_direction_control_independent_snakes(self):
        self.bridge.set_mode("competitive")
        for i, word in enumerate(("snake", "rocket", "banana", "tiger"), 1):
            event = self.bridge.demo({"type": "keyword", "keyword": word,
                                      "azimuth": 90, "elevation": 0})
            self.assertEqual(event["snake_id"], f"p{i}")
            np.testing.assert_allclose(event["dir"], [1, 0, 0], atol=1e-12)
        self.assertEqual(len(self.bridge.read_events()["controls"]), 4)

    def test_keyword_cooldown_is_per_player_and_reset_clears_it(self):
        self.bridge.set_mode("competitive")
        event = {"type": "keyword", "keyword": "snake", "azimuth": 0, "elevation": 0}
        self.assertIsNotNone(self.bridge.demo(event))
        self.assertIsNone(self.bridge.demo(event))
        self.assertIsNotNone(self.bridge.demo({**event, "keyword": "rocket"}))
        self.bridge.reset()
        self.assertIsNotNone(self.bridge.demo(event))

    def test_live_input_rejects_demo_injection_and_close_manual_registration(self):
        bridge = MultiplayerBridge(self.config, input_mode="live", clock=self.clock)
        with self.assertRaises(ValueError):
            bridge.demo({"type": "bond", "players": []})
        with self.assertRaises(ValueError):
            bridge.register_demo("p1", 0, 0)
        bridge.register_manual("p1", 0, 0)
        self.assertEqual(bridge.snapshot()["registered_count"], 1)
        with self.assertRaises(ValueError):
            bridge.register_manual("p2", 5, 0)
        self.assertEqual(bridge.snapshot()["registered_count"], 1)

    def test_stop_publishes_stop_only_once(self):
        self.bond(("p1", .02))
        self.bridge.stop_all("disconnect")
        cursor = self.bridge.cursor
        self.clock.advance(1)
        self.bridge.stop_all("disconnect")
        events = self.bridge.read_events(0)
        self.assertEqual(events["cursor"], cursor)
        self.assertTrue(events["controls"][0]["stop"])
        self.assertEqual(events["controls"][0]["source"], "disconnect")

    def test_atomic_epoch_checks_reject_work_started_before_reset(self):
        self.bridge.set_mode("competitive")
        old = self.bridge.epoch
        self.bridge.reset()
        cursor = self.bridge.cursor
        self.bridge.receive_keyword({"player_id": "p1", "keyword": "snake", "confidence": .9,
                                     "direction": {"azimuth": 0, "elevation": 0}}, expected_epoch=old)
        self.assertEqual(self.bridge.cursor, cursor)

    def test_invalid_inputs_cannot_publish_controls(self):
        invalid = [None, {}, {"type": "bond", "players": [{"player_id": "missing", "rms": .1}]},
                   {"type": "bond", "players": [{"player_id": "p1", "rms": float("nan")}]},
                   {"type": "bond", "players": [{"player_id": "p1", "rms": -1}]},
                   {"type": "bond", "players": [{"player_id": "p1", "rms": True}]}]
        for request in invalid:
            with self.assertRaises(ValueError):
                self.bridge.demo(request)
        self.assertEqual(self.bridge.cursor, 0)


if __name__ == "__main__":
    unittest.main()
