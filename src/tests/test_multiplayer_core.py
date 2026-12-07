"""Unit tests for deterministic multiplayer vector combination rules."""
import math
import unittest

import numpy as np

from backend.multiplayer.multiplayer_core import combine_vectors, direction_vector


class VectorRules(unittest.TestCase):
    def setUp(self):
        self.players = [{"id": "front", "azimuth": 0., "elevation": 0.},
                        {"id": "back", "azimuth": 180., "elevation": 0.},
                        {"id": "right", "azimuth": 90., "elevation": 0.}]

    def test_direction_vector_axes(self):
        np.testing.assert_allclose(direction_vector(0., 0.), [1., 0., 0.], atol=1e-12)
        np.testing.assert_allclose(direction_vector(90., 0.), [0., 1., 0.], atol=1e-12)
        np.testing.assert_allclose(direction_vector(0., 90.), [0., 0., 1.], atol=1e-12)

    def test_opposites_cancel_and_stop(self):
        result = combine_vectors([{"player_id": "front", "rms": .02},
                                  {"player_id": "back", "rms": .02}], self.players)
        self.assertTrue(result["stop"])
        self.assertEqual(result["speed"], 0.)
        self.assertEqual(result["stop_reason"], "cancelled")

    def test_received_amplitude_controls_magnitude(self):
        quiet = combine_vectors([{"player_id": "front", "rms": .005}], self.players)
        loud = combine_vectors([{"player_id": "front", "rms": .01}], self.players)
        self.assertAlmostEqual(loud["speed"], 2 * quiet["speed"])
        mixed = combine_vectors([{"player_id": "front", "rms": .02},
                                 {"player_id": "back", "rms": .01}], self.players)
        np.testing.assert_allclose(mixed["dir"], [1., 0., 0.], atol=1e-10)
        self.assertAlmostEqual(mixed["speed"], .5)

    def test_orthogonal_voices_add_without_averaging(self):
        result = combine_vectors([{"player_id": "front", "rms": .02},
                                  {"player_id": "right", "rms": .02}], self.players)
        self.assertAlmostEqual(result["magnitude"], math.sqrt(2))
        np.testing.assert_allclose(result["dir"], [1 / math.sqrt(2), 1 / math.sqrt(2), 0], atol=1e-10)

    def test_duplicate_events_do_not_add_force(self):
        result = combine_vectors([{"player_id": "front", "rms": .02}] * 3, self.players)
        self.assertAlmostEqual(result["magnitude"], 1.)
        self.assertEqual(len(result["contributors"]), 1)

    def test_uncertain_dense_resultant_holds_still(self):
        result = combine_vectors([{"player_id": "front", "rms": .02, "rms_uncertainty": .005},
                                  {"player_id": "back", "rms": .018, "rms_uncertainty": .0045}], self.players)
        self.assertTrue(result["stop"])
        self.assertEqual(result["stop_reason"], "uncertain_resultant")

    def test_invalid_inputs_rejected(self):
        for bad in ([], [{"player_id": "unknown", "rms": .02}],
                    [{"player_id": "front", "rms": -0.1}],
                    [{"player_id": "front", "rms": True}]):
            if not bad:
                res = combine_vectors(bad, self.players)
                self.assertTrue(res["stop"])
                self.assertEqual(res["stop_reason"], "quiet")
            else:
                with self.assertRaises(ValueError):
                    combine_vectors(bad, self.players)


if __name__ == "__main__":
    unittest.main()
