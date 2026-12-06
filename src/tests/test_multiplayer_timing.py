"""Acquisition-time session boundaries and delayed-classifier batch completion."""
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

import numpy as np

from algorithms.localization.localize import Localizer, RATE
from backend.multiplayer.mp_bridge import MultiplayerBridge, load_config
from backend.multiplayer_app import MultiplayerEngine, _ClapTap


ROOT = Path(__file__).resolve().parents[1]


class Clock:
    now = 100.

    def __call__(self):
        return self.now


class AudioBoundaryTests(unittest.TestCase):
    def setUp(self):
        self.config = load_config(ROOT / "config" / "multiplayer_config.json")
        self.clock = Clock()
        positions = Localizer(ROOT / "config" / "array.json").positions
        self.model = SimpleNamespace(
            positions=positions, gap_cm=6.,
            measure=Mock(return_value=(None, np.zeros(2), np.ones((8, 257)))),
            clap_direction=Mock(return_value={"azimuth": 0., "elevation": 0., "score": .9}),
        )
        self.engine = MultiplayerEngine("demo", self.model, self.config)
        self.engine.mp.clock = self.clock
        self.engine.update(boards=[True, True])
        self.engine.multiplayer_state()
        self.impulse = np.zeros((512, 8), dtype=np.int32)
        self.audio = np.zeros((4096, 8), dtype=np.int32)
        self.monitor = SimpleNamespace(process=Mock(return_value=[]))
        self.engine.monitor = _ClapTap(self.monitor, self.engine._clap)
        self.engine.mp_estimator = SimpleNamespace(estimate=Mock(return_value={
            "contributions": [{"player_id": "p1", "rms": .02, "confidence": .9}],
            "diagnostics": {},
        }))

    def tearDown(self):
        self.engine.close_multiplayer()

    def event(self, sample):
        return [("game", self.impulse, 12., sample)]

    def use_live_registration(self):
        self.engine.mp = MultiplayerBridge(self.config, "live", self.clock)

    def test_register_during_classification_cannot_claim_old_audio(self):
        self.use_live_registration()
        self.engine.on_window((self.audio, 0., 0))

        def classified_old_onset(*args, **kwargs):
            self.engine.mp.arm_registration("p1")
            return self.event(3000)

        self.monitor.process.side_effect = classified_old_onset
        self.engine.on_window((self.audio, 0., 2048))
        self.assertEqual(self.engine.mp.snapshot()["registered_count"], 0)
        self.assertEqual(self.engine.mp.snapshot()["registration"]["player_id"], "p1")

    def test_old_pending_onset_is_rejected_but_a_new_clap_registers(self):
        self.use_live_registration()
        self.engine.on_window((self.audio, 0., 0))
        self.engine.mp.arm_registration("p1")
        # This onset was recorded before enrollment, but needs classifier tail.
        self.monitor.process.return_value = self.event(3000)
        self.engine.on_window((self.audio, 0., 2048))
        self.assertEqual(self.engine.mp.snapshot()["registered_count"], 0)
        self.monitor.process.return_value = self.event(5000)
        self.engine.on_window((self.audio, 0., 4096))
        self.assertEqual(self.engine.mp.snapshot()["registered_count"], 1)

    def test_reset_during_classification_cannot_restart_the_snake(self):
        self.engine.on_window((self.audio, 0., 0))

        def reset_while_scoring(*args, **kwargs):
            self.engine.mp.reset()
            return self.event(3000)

        self.monitor.process.side_effect = reset_while_scoring
        self.engine.on_window((self.audio, 0., 2048))
        self.clock.now += 1.
        self.assertTrue(all(event["stop"] for event in self.engine.mp.read_events(0)["events"]))
        self.engine.mp_estimator.estimate.assert_not_called()

    def test_capture_hook_completes_batch_only_after_classifier_watermark(self):
        self.engine.on_window((self.audio, 0., 0))
        self.monitor.process.return_value = self.event(9000)
        self.engine.on_window((self.audio, 0., 8192))
        self.clock.now += 1.
        self.assertEqual(self.engine.mp.read_events(0)["events"], [])
        self.monitor.process.return_value = []
        self.engine.on_window((self.audio, 0., 12288))
        self.assertEqual(self.engine.mp.read_events(0)["events"], [])
        self.engine.on_window((self.audio, 0., 14336))
        events = self.engine.mp.read_events(0)["events"]
        self.assertEqual(len(events), 1)
        self.assertAlmostEqual(events[0]["speed"], 1.)

    def test_keyword_segmenter_never_receives_pre_reset_overlap(self):
        self.engine.mp.set_mode("competitive")
        speech = SimpleNamespace(pause=Mock(), process=Mock(return_value=None), close=Mock())
        self.engine.mp_speech = speech
        self.engine.on_window((self.audio, 0., 0))
        self.engine.on_window((self.audio, 0., 2048))
        speech.process.assert_not_called()
        self.engine.on_window((self.audio, 0., 4096))
        speech.process.assert_called_once()
        self.engine.mp.reset()
        speech.process.reset_mock()
        self.engine.on_window((self.audio, 0., 6144))
        speech.process.assert_not_called()
        self.engine.on_window((self.audio, 0., 8192))
        speech.process.assert_called_once()


class WatermarkBatchTests(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.bridge = MultiplayerBridge(load_config(ROOT / "config" / "multiplayer_config.json"), clock=self.clock)

    def test_delivery_jitter_does_not_split_one_acoustic_round(self):
        self.bridge.receive_claps([{"player_id": "p1", "rms": .02}], RATE,
                                  wait_for_watermark=True)
        self.clock.now += .351
        self.assertEqual(self.bridge.read_events(0)["events"], [])
        self.clock.now += .049
        # Sound arrives320ms later, but classification is delivered400ms later.
        self.bridge.receive_claps([{"player_id": "p6", "rms": .02}], RATE + 5120,
                                  wait_for_watermark=True)
        self.bridge.advance_audio(RATE + 5599, expected_epoch=self.bridge.epoch)
        self.assertEqual(self.bridge.read_events(0)["events"], [])
        self.bridge.advance_audio(RATE + 5600, expected_epoch=self.bridge.epoch)
        events = self.bridge.read_events(0)["events"]
        self.assertEqual(len(events), 1)
        self.assertTrue(events[0]["stop"])
        self.assertEqual(len(events[0]["contributors"]), 2)

    def test_old_epoch_watermark_cannot_flush_a_new_round(self):
        old_epoch = self.bridge.epoch
        self.bridge.reset()
        cursor = self.bridge.cursor
        self.bridge.receive_claps([{"player_id": "p1", "rms": .02}], RATE,
                                  wait_for_watermark=True)
        self.bridge.advance_audio(1000000, expected_epoch=old_epoch)
        self.assertEqual(self.bridge.read_events(cursor)["events"], [])
        self.bridge.advance_audio(RATE + 5600, expected_epoch=self.bridge.epoch)
        self.assertEqual(len(self.bridge.read_events(cursor)["events"]), 1)


if __name__ == "__main__":
    unittest.main()
