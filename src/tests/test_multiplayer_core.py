"""Synthetic evidence for registered-clap fitting and deterministic vector rules."""
import math
from pathlib import Path
import unittest

import numpy as np

from algorithms.localization.localize import Localizer, RATE
from backend.multiplayer.multiplayer_core import FULL_SCALE, RegisteredClapEstimator, combine_vectors, direction_vector


ROOT = Path(__file__).resolve().parents[1]


def roster(count=10):
    return [{"id": f"p{i + 1}", "azimuth": i * 360. / count, "elevation": 0., "gain": 1.}
            for i in range(count)]


def simulated_claps(positions, registrations, levels, seed=1, lower_offset=0.):
    """Independent broadband sources, sampled from the far-field steering model.

    Returns exact pre-mix, window-weighted band RMS as a reference; it does not
    assume that the unknown waveforms share a spectrum or phase.
    """
    size = 512
    rng = np.random.default_rng(seed)
    frequency = np.fft.rfftfreq(size, 1. / RATE)
    band = (frequency >= 1000.) & (frequency <= 6500.)
    taper = np.hanning(size)
    summed = np.zeros((len(frequency), 8), complex)
    truth = {}
    for item in registrations:
        amplitude = levels.get(item["id"], 0.)
        if not amplitude:
            continue
        waveform = rng.normal(size=size) * np.exp(-.5 * ((np.arange(size) - 180.) / 42.) ** 2)
        spectrum = np.fft.rfft(waveform)
        spectrum[~band] = 0.
        waveform = np.fft.irfft(spectrum, n=size)
        waveform *= amplitude * FULL_SCALE / math.sqrt(np.sum((waveform * taper) ** 2) / np.sum(taper ** 2))
        spectrum = np.fft.rfft(waveform)
        steering = np.exp(2j * np.pi * frequency[:, None] *
                          (positions @ direction_vector(item["azimuth"], item["elevation"]))[None, :] / 343.)
        summed += spectrum[:, None] * steering
        after_taper = np.fft.rfft(waveform * taper)
        truth[item["id"]] = math.sqrt(2 * np.sum(np.abs(after_taper[band]) ** 2) /
                                     (size * np.sum(taper ** 2))) / FULL_SCALE
    summed[:, 4:] *= np.exp(-2j * np.pi * frequency[:, None] * lower_offset / RATE)
    return np.fft.irfft(summed, n=size, axis=0), truth


class VectorRules(unittest.TestCase):
    def setUp(self):
        self.players = [{"id": "front", "azimuth": 0., "elevation": 0.},
                        {"id": "back", "azimuth": 180., "elevation": 0.},
                        {"id": "right", "azimuth": 90., "elevation": 0.}]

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

    def test_orthogonal_claps_add_without_averaging(self):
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

    def test_ten_exact_vectors_cancel(self):
        players = roster()
        result = combine_vectors([{"player_id": item["id"], "rms": .02} for item in players], players)
        self.assertTrue(result["stop"])
        self.assertLess(result["magnitude"], 1e-10)

    def test_validation(self):
        for level in (float("nan"), float("inf"), -.1, "0.1", True, 1e300):
            with self.subTest(level=level), self.assertRaises(ValueError):
                combine_vectors([{"player_id": "front", "rms": level}], self.players)
        with self.assertRaises(ValueError):
            combine_vectors([{"player_id": "unknown", "rms": .01}], self.players)
        with self.assertRaises(ValueError):
            combine_vectors([], [self.players[0], self.players[0]])


class RegisteredClapFit(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.positions = Localizer(ROOT / "config" / "array.json").positions
        cls.estimator = RegisteredClapEstimator(cls.positions)
        cls.players = roster()

    def test_single_source_is_attributed_with_linear_amplitude(self):
        audio, truth = simulated_claps(self.positions, self.players, {"p3": .02})
        result = self.estimator.estimate(audio, self.players, offset=0.)
        self.assertEqual(result["diagnostics"]["method"], "sparse_waveform")
        self.assertEqual([x["player_id"] for x in result["contributions"]], ["p3"])
        self.assertAlmostEqual(result["contributions"][0]["rms"] / truth["p3"], 1., delta=.06)
        louder = self.estimator.estimate(audio * 2., self.players, offset=0.)
        self.assertAlmostEqual(louder["contributions"][0]["rms"] / result["contributions"][0]["rms"], 2.)
        motion = combine_vectors(result["contributions"], self.players)
        self.assertFalse(motion["stop"])

    def test_two_opposite_sources_preserve_their_level_ratio(self):
        audio, truth = simulated_claps(self.positions, self.players, {"p1": .02, "p6": .01}, seed=7)
        result = self.estimator.estimate(audio, self.players, offset=0.)
        fitted = {item["player_id"]: item["rms"] for item in result["contributions"]}
        self.assertEqual(set(fitted), set(truth))
        for player in truth:
            self.assertAlmostEqual(fitted[player] / truth[player], 1., delta=.10)
        motion = combine_vectors(result["contributions"], self.players)
        self.assertFalse(motion["stop"])
        self.assertGreater(motion["dir"][0], .98)

    def test_lower_board_timing_correction(self):
        audio, truth = simulated_claps(self.positions, self.players, {"p4": .02}, lower_offset=3.2)
        result = self.estimator.estimate(audio, self.players, phase=.2, offset=3.4)
        self.assertEqual([x["player_id"] for x in result["contributions"]], ["p4"])
        self.assertAlmostEqual(result["contributions"][0]["rms"] / truth["p4"], 1., delta=.07)

    def test_uncalibrated_boards_do_not_use_cross_phase(self):
        audio, truth = simulated_claps(self.positions, self.players, {"p8": .02}, lower_offset=7.3)
        result = self.estimator.estimate(audio, self.players, offset=None)
        self.assertEqual(result["diagnostics"]["board_mode"], "independent_boards")
        self.assertEqual([x["player_id"] for x in result["contributions"]], ["p8"])
        self.assertAlmostEqual(result["contributions"][0]["rms"] / truth["p8"], 1., delta=.12)

    def test_ten_independent_overlapping_sources_use_power_fit(self):
        errors, active_counts = [], []
        for seed in range(5):
            audio, truth = simulated_claps(self.positions, self.players, {x["id"]: .02 for x in self.players}, seed=seed)
            result = self.estimator.estimate(audio, self.players, offset=0.)
            self.assertEqual(result["diagnostics"]["method"], "covariance_power")
            fitted = {x["player_id"]: x["rms"] for x in result["contributions"]}
            active_counts.append(len(fitted))
            errors.extend(abs(fitted.get(player, 0.) / expected - 1.) for player, expected in truth.items())
            self.assertTrue(all(x["rms_uncertainty"] > 0. for x in result["contributions"]))
        # An explicit synthetic bound, not a real-room performance guarantee.
        self.assertLess(float(np.mean(errors)), .35)
        self.assertGreaterEqual(float(np.mean(active_counts)), 8.)

    def test_coincident_registrations_are_not_arbitrarily_assigned(self):
        players = [{"id": "a", "azimuth": 20., "elevation": 0.},
                   {"id": "b", "azimuth": 20., "elevation": 0.}]
        audio, _ = simulated_claps(self.positions, players, {"a": .02})
        result = self.estimator.estimate(audio, players, offset=0.)
        self.assertEqual(result["contributions"], [])
        self.assertTrue(result["diagnostics"]["ambiguous"])

    def test_planar_mirror_ambiguity_is_not_mistaken_for_two_people(self):
        players = [{"id": "up", "azimuth": 70., "elevation": 40.},
                   {"id": "down", "azimuth": 70., "elevation": -40.}]
        audio, _ = simulated_claps(self.positions, players, {"up": .02}, lower_offset=3.4)
        result = self.estimator.estimate(audio, players, offset=None)
        self.assertEqual(result["contributions"], [])
        self.assertTrue(result["diagnostics"]["ambiguous"])

    def test_incoherent_channel_noise_is_not_assigned_to_registered_people(self):
        noise = np.random.default_rng(124).normal(size=(512, 8)) * FULL_SCALE * .01
        for offset in (None, 0.):
            with self.subTest(offset=offset):
                result = self.estimator.estimate(noise, self.players, offset=offset)
                self.assertEqual(result["contributions"], [])

    def test_silence_and_invalid_frames(self):
        result = self.estimator.estimate(np.zeros((512, 8)), self.players)
        self.assertEqual(result["contributions"], [])
        for audio in (np.zeros((511, 8)), np.full((512, 8), np.nan), np.full((512, 8), 1e300)):
            with self.assertRaises(ValueError):
                self.estimator.estimate(audio, self.players)


if __name__ == "__main__":
    unittest.main()
