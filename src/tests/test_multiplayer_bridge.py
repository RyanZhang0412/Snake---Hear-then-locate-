"""Session, batching and player-routing regressions without microphone hardware."""
from copy import deepcopy
from pathlib import Path
import sys
import unittest

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from algorithms.localization.localize import RATE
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

    def clap(self, *players):
        return self.bridge.demo({"type": "claps", "players": [
            {"player_id": player, "rms": rms} for player, rms in players]})

    def test_ten_demo_positions_are_visible_and_live_requires_enrollment(self):
        state = self.bridge.snapshot()
        self.assertEqual(len(state["players"]), 10)
        self.assertEqual(state["registered_count"], 10)
        self.assertTrue(all(player["registration_source"] == "demo" for player in state["players"]))
        self.assertEqual([player["azimuth"] for player in state["players"]], list(range(0, 360, 36)))
        live = MultiplayerBridge(self.config, input_mode="live", clock=self.clock)
        self.assertEqual(live.snapshot()["registered_count"], 0)
        self.assertEqual(self.config["cooperative"]["players"][0]["azimuth"], None)

    def test_registered_vectors_are_weighted_by_linear_received_rms(self):
        event = self.clap(("p1", .02), ("p6", .01))
        np.testing.assert_allclose(event["resultant"], [.5, 0, 0], atol=1e-12)
        np.testing.assert_allclose(event["dir"], [0, 1, 0], atol=1e-12)
        self.assertAlmostEqual(event["speed"], .5)
        self.assertFalse(event["stop"])
        louder = self.clap(("p1", .04), ("p6", .02))
        self.assertAlmostEqual(louder["speed"], 1.)

    def test_opposite_and_ten_equal_claps_stop_the_snake(self):
        for inputs in ((("p1", .02), ("p6", .02)),
                       tuple((f"p{i}", .02) for i in range(1, 11))):
            event = self.clap(*inputs)
            self.assertTrue(event["stop"])
            self.assertEqual(event["speed"], 0)
            np.testing.assert_allclose(event["dir"], [0, 0, 0], atol=1e-12)

    def test_loudness_is_clipped_only_at_speed_limit(self):
        event = self.clap(("p1", 1.))
        self.assertEqual(event["speed"], self.config["cooperative"]["max_speed"])
        self.assertEqual(event["contributors"][0]["weight"], 50.)

    def test_duplicate_onsets_and_player_entries_do_not_add_force(self):
        self.bridge.receive_claps([{"player_id": "p1", "rms": .02}], 16000)
        self.bridge.receive_claps([{"player_id": "p1", "rms": .5}], 16000)
        self.bridge.receive_claps([{"player_id": "p1", "rms": .01}], 16001)
        self.clock.advance(.351)
        events = self.bridge.read_events(0)["events"]
        self.assertEqual(len(events), 1)
        self.assertAlmostEqual(events[0]["contributors"][0]["rms"], .02)
        duplicate = self.clap(("p1", .02), ("p1", .01))
        self.assertAlmostEqual(duplicate["speed"], 1.)
        self.assertEqual(len(duplicate["contributors"]), 1)

    def test_sample_window_boundary_splits_even_when_delivery_is_bursty(self):
        batch_samples = int(self.config["cooperative"]["batch_ms"] * RATE / 1000)
        self.bridge.receive_claps([{"player_id": "p1", "rms": .02}], RATE)
        self.bridge.receive_claps([{"player_id": "p6", "rms": .02}], RATE + batch_samples)
        self.assertFalse(self.bridge.read_events(0)["events"])
        self.bridge.receive_claps([{"player_id": "p1", "rms": .01}], RATE + batch_samples + 1)
        first = self.bridge.read_events(0)["events"]
        self.assertEqual(len(first), 1)
        self.assertTrue(first[0]["stop"])
        self.clock.advance(.351)
        both = self.bridge.read_events(0)["events"]
        self.assertEqual(len(both), 2)
        self.assertAlmostEqual(both[1]["speed"], .5)

    def test_estimator_uncertainty_survives_batching(self):
        self.bridge.receive_claps([
            {"player_id": "p1", "rms": .02, "confidence": .75, "rms_uncertainty": .005},
            {"player_id": "p6", "rms": .016, "confidence": .75, "rms_uncertainty": .004},
        ], RATE)
        self.clock.advance(.351)
        event = self.bridge.read_events(0)["events"][-1]
        self.assertTrue(event["stop"], "An uncertain small resultant must not produce a random turn")
        self.assertEqual(event["contributors"][0]["rms_uncertainty"], .005)
        self.assertEqual(event["contributors"][0]["confidence"], .75)

    def test_ambiguous_unattributed_clap_stops_previous_motion(self):
        self.clap(("p1", .02))
        self.bridge.receive_claps([], RATE, {"ambiguous": True,
                                           "reason": "insufficient_spatial_evidence"})
        event = self.bridge.read_events()["controls"][0]
        self.assertTrue(event["stop"])
        self.assertEqual(event["stop_reason"], "uncertain_resultant")

    def test_reset_and_mode_switch_discard_pending_and_old_commands(self):
        first = self.clap(("p1", .02))
        epoch = self.bridge.epoch
        self.bridge.receive_claps([{"player_id": "p2", "rms": .02}], RATE)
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
        self.clap(("p1", .02))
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

    def test_live_input_rejects_demo_injection_and_manual_registration(self):
        bridge = MultiplayerBridge(self.config, input_mode="live", clock=self.clock)
        with self.assertRaises(ValueError):
            bridge.demo({"type": "claps", "players": []})
        with self.assertRaises(ValueError):
            bridge.register_demo("p1", 0, 0)
        bridge.arm_registration("p1")
        self.assertTrue(bridge.register_live_estimate({"azimuth": 0, "elevation": 0, "score": .7}))
        self.assertEqual(bridge.snapshot()["registered_count"], 1)
        bridge.arm_registration("p2")
        self.assertFalse(bridge.register_live_estimate({"azimuth": 3, "elevation": 0, "score": .7}))
        self.assertEqual(bridge.snapshot()["registered_count"], 1)
        self.clock.advance(13)
        self.assertIsNone(bridge.snapshot()["registration"])

    def test_stop_clears_pending_and_publishes_stop_only_once(self):
        self.clap(("p1", .02))
        self.bridge.receive_claps([{"player_id": "p2", "rms": .02}], RATE)
        self.bridge.stop_all("disconnect")
        cursor = self.bridge.cursor
        self.clock.advance(1)
        self.bridge.stop_all("disconnect")
        events = self.bridge.read_events(0)
        self.assertEqual(events["cursor"], cursor)
        self.assertTrue(events["controls"][0]["stop"])
        self.assertEqual(events["controls"][0]["source"], "disconnect")

    def test_atomic_epoch_checks_reject_work_started_before_reset(self):
        old = self.bridge.epoch
        self.bridge.reset()
        self.bridge.receive_claps([{"player_id": "p1", "rms": .02}], RATE,
                                  expected_epoch=old)
        self.clock.advance(1)
        self.assertFalse(self.bridge.pending)
        self.assertTrue(all(event["stop"] for event in self.bridge.read_events(0)["events"]))
        self.bridge.set_mode("competitive")
        old = self.bridge.epoch
        self.bridge.reset()
        cursor = self.bridge.cursor
        self.bridge.receive_keyword({"player_id": "p1", "keyword": "snake", "confidence": .9,
                                     "direction": {"azimuth": 0, "elevation": 0}}, expected_epoch=old)
        self.assertEqual(self.bridge.cursor, cursor)

    def test_old_clap_cannot_enroll_newly_armed_player(self):
        bridge = MultiplayerBridge(self.config, input_mode="live", clock=self.clock)
        bridge.arm_registration("p1")
        first = bridge.snapshot()
        bridge.arm_registration("p2")
        estimate = {"azimuth": 90, "elevation": 0, "score": .7}
        self.assertFalse(bridge.register_live_estimate(
            estimate, expected_epoch=first["epoch"], registration_token=first["registration"]["token"]))
        self.assertEqual(bridge.snapshot()["registered_count"], 0)
        second = bridge.snapshot()
        self.assertTrue(bridge.register_live_estimate(
            estimate, expected_epoch=second["epoch"], registration_token=second["registration"]["token"]))
        self.assertEqual(bridge.registrations()[0]["id"], "p2")

    def test_invalid_inputs_cannot_publish_controls(self):
        invalid = [None, {}, {"type": "claps", "players": [{"player_id": "missing", "rms": .1}]},
                   {"type": "claps", "players": [{"player_id": "p1", "rms": float("nan")}]},
                   {"type": "claps", "players": [{"player_id": "p1", "rms": -1}]},
                   {"type": "claps", "players": [{"player_id": "p1", "rms": True}]}]
        for request in invalid:
            with self.assertRaises(ValueError):
                self.bridge.demo(request)
        self.assertEqual(self.bridge.cursor, 0)


if __name__ == "__main__":
    unittest.main()
