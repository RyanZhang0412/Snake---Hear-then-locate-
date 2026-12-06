"""Tests that the inter-board calibration is saved and loaded correctly."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import numpy as np

from backend.app import Engine, load_calibration
from algorithms.localization.localize import Localizer


class CalibrationPersistenceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.model = Localizer(Path(__file__).resolve().parents[1] / "config" / "array.json")

    def make_live_engine(self, calibration_path):
        with patch("backend.app.ClapMonitor", side_effect=OSError("disabled in unit test")):
            engine = Engine("live", self.model, calibration_path=calibration_path)
        engine.activity.floor = np.zeros(2)
        engine.state["boards"] = [True, True]
        return engine

    def test_finish_reference_persists_and_reloads_on_restart(self):
        with tempfile.TemporaryDirectory() as tmp:
            cal_path = Path(tmp) / "calibration.json"
            engine = self.make_live_engine(cal_path)
            self.assertEqual(engine.state["calibration"], "ready")
            self.assertIsNone(engine.offset)
            self.assertTrue(engine.start_reference())
            engine.votes = [1.05, 1.06, 1.07, 1.065, 1.07, 1.06]
            engine.finish_reference()

            self.assertEqual(engine.state["calibration"], "calibrated")
            self.assertFalse(engine.state["calibration_saved"])
            self.assertAlmostEqual(engine.offset, 1.0625, places=4)
            self.assertTrue(cal_path.is_file())

            restarted = self.make_live_engine(cal_path)
            self.assertEqual(restarted.state["calibration"], "calibrated")
            self.assertTrue(restarted.state["calibration_saved"])
            self.assertAlmostEqual(restarted.offset, round(1.0625, 6), places=5)
            self.assertEqual(restarted.state["offset_samples"], round(restarted.offset, 3))

    def test_failed_recalibration_preserves_previous_offset(self):
        with tempfile.TemporaryDirectory() as tmp:
            cal_path = Path(tmp) / "calibration.json"
            cal_path.write_text(json.dumps({"offset_samples": 1.066, "gap_cm": 6.0}), encoding="utf-8")
            engine = self.make_live_engine(cal_path)
            self.assertTrue(engine.start_reference())
            self.assertIsNone(engine.offset)
            self.assertEqual(engine.state["calibration"], "sampling")

            engine.votes = [0.2, 0.3]
            engine.finish_reference()

            self.assertEqual(engine.state["calibration"], "retry")
            self.assertAlmostEqual(engine.offset, 1.066, places=3)
            self.assertEqual(engine.state["offset_samples"], 1.066)
            self.assertTrue(engine.state["calibration_saved"])

    def test_invalid_or_out_of_range_calibration_file_falls_back_to_ready(self):
        with tempfile.TemporaryDirectory() as tmp:
            missing = Path(tmp) / "missing.json"
            self.assertIsNone(load_calibration(missing))

            bad_json = Path(tmp) / "bad.json"
            bad_json.write_text("{not-json", encoding="utf-8")
            self.assertIsNone(load_calibration(bad_json))

            out_of_range = Path(tmp) / "huge.json"
            out_of_range.write_text(json.dumps({"offset_samples": 16.0}), encoding="utf-8")
            self.assertIsNone(load_calibration(out_of_range))

            bool_val = Path(tmp) / "bool.json"
            bool_val.write_text(json.dumps({"offset_samples": True}), encoding="utf-8")
            self.assertIsNone(load_calibration(bool_val))

            engine = self.make_live_engine(out_of_range)
            self.assertEqual(engine.state["calibration"], "ready")
            self.assertIsNone(engine.offset)
            self.assertFalse(engine.state["calibration_saved"])

    def test_demo_mode_ignores_saved_calibration(self):
        with tempfile.TemporaryDirectory() as tmp:
            cal_path = Path(tmp) / "calibration.json"
            cal_path.write_text(json.dumps({"offset_samples": 1.066}), encoding="utf-8")
            engine = Engine("demo", self.model, calibration_path=cal_path)
            self.assertIsNone(engine.offset)
            self.assertEqual(engine.state["calibration"], "ready")
            self.assertFalse(engine.state["calibration_saved"])
