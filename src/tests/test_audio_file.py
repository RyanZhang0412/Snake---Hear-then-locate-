"""Portable file decoding, channel-energy transients, and assigned replay plans."""
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import wave

import numpy as np

from backend.multiplayer.mp_audio_file import build_replay_plan, decode_audio, detect_transients, write_pcm16_wav


RATE = 16000


def attacks(times=(.3, .7, 1.1), amplitudes=(.3, .6, .45), seconds=1.5):
    samples = np.zeros(round(seconds * RATE))
    pulse = np.random.default_rng(12).normal(size=192) * np.hanning(192)
    pulse /= np.max(np.abs(pulse))
    for at, amplitude in zip(times, amplitudes):
        start = round(at * RATE) - len(pulse) // 2
        samples[start:start + len(pulse)] += amplitude * pulse
    return samples


def raw_wav(path, values, width, rate=RATE):
    values = np.asarray(values)
    if width == 3:
        packed = values.astype(np.int32).ravel() & 0xffffff
        octets = np.column_stack((packed & 255, (packed >> 8) & 255, (packed >> 16) & 255)).astype(np.uint8)
        data = octets.tobytes()
    else:
        data = values.astype({1: "u1", 2: "<i2", 4: "<i4"}[width]).tobytes()
    with wave.open(str(path), "wb") as stream:
        stream.setnchannels(values.shape[1])
        stream.setsampwidth(width)
        stream.setframerate(rate)
        stream.writeframes(data)


class DecodeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)

    def tearDown(self):
        self.temp.cleanup()

    def test_pcm16_24_32_wav_decodes_without_ffmpeg(self):
        for width in (2, 3, 4):
            with self.subTest(width=width):
                scale = 2 ** (width * 8 - 1)
                integers = np.array([[-scale, scale - 1], [-scale // 2, scale // 4], [0, -1]])
                path = self.root / f"pcm{width}.wav"
                raw_wav(path, integers, width)
                with patch("backend.multiplayer.mp_audio_file.shutil.which", return_value=None):
                    audio, metadata = decode_audio(path)
                np.testing.assert_allclose(audio, integers / scale, atol=1e-15)
                self.assertEqual(metadata["frames"], 3)
                self.assertEqual(metadata["duration"], 3 / RATE)
                self.assertEqual(metadata["channels"], 2)
                self.assertEqual(metadata["global_gain"], 1.)

    def test_wav_resampling_suppresses_aliasing_and_preserves_duration(self):
        source_rate = 48000
        t = np.arange(round(.2 * source_rate)) / source_rate
        audio = np.column_stack((.3 * np.sin(2 * np.pi * 1000 * t),
                                 .3 * np.sin(2 * np.pi * 12000 * t)))
        path = self.root / "48k.wav"
        raw_wav(path, np.rint(audio * 32768), 2, source_rate)
        with patch("backend.multiplayer.mp_audio_file.shutil.which", return_value=None):
            decoded, metadata = decode_audio(path)
        self.assertEqual(decoded.shape, (3200, 2))
        self.assertEqual(metadata["source_sample_rate"], source_rate)
        self.assertAlmostEqual(metadata["duration"], .2)
        self.assertAlmostEqual(float(np.sqrt(np.mean(decoded[100:-100, 0] ** 2))), .3 / np.sqrt(2), delta=.002)
        self.assertLess(float(np.sqrt(np.mean(decoded[100:-100, 1] ** 2))), .002)

    def test_ffmpeg_overshoot_uses_one_shared_global_gain(self):
        path = self.root / "overshoot.m4a"
        path.write_bytes(b"test-input")
        original = np.array([[1.1, -.55], [.55, -.275], [0., .11]], dtype="<f4")
        probe = {"streams": [{"codec_name": "aac", "sample_rate": "48000", "channels": 2}],
                 "format": {"duration": "0.1"}}
        calls = [SimpleNamespace(returncode=0, stdout=json.dumps(probe).encode()),
                 SimpleNamespace(returncode=0, stdout=original.tobytes())]
        with patch("backend.multiplayer.mp_audio_file.shutil.which", return_value="mock-decoder"), \
                patch("backend.multiplayer.mp_audio_file.subprocess.run", side_effect=calls):
            audio, metadata = decode_audio(path)
        self.assertTrue(metadata["globally_scaled"])
        self.assertAlmostEqual(metadata["global_gain"], 1 / float(original.max()))
        self.assertEqual(float(np.max(np.abs(audio))), 1.)
        self.assertAlmostEqual(audio[1, 0] / audio[0, 0], .5)
        self.assertAlmostEqual(audio[0, 1] / audio[0, 0], -.5)

    def test_multichannel_file_is_not_silently_treated_as_stereo(self):
        path = self.root / "array.wav"
        raw_wav(path, np.zeros((100, 8), dtype=int), 2)
        with self.assertRaises(ValueError):
            decode_audio(path)

    def test_pcm_export_refuses_to_overwrite_and_keeps_channels(self):
        path = self.root / "portable.wav"
        audio = np.column_stack((attacks(), -attacks()))
        write_pcm16_wav(path, audio)
        decoded, _ = decode_audio(path)
        np.testing.assert_allclose(decoded, audio, atol=1 / 32768)
        before = path.read_bytes()
        with self.assertRaises(FileExistsError):
            write_pcm16_wav(path, np.zeros((20, 1)))
        self.assertEqual(path.read_bytes(), before)

    def test_plan_labels_candidate_and_assigned_direction(self):
        path = self.root / "input.wav"
        write_pcm16_wav(path, attacks())
        plan = build_replay_plan(path, player_id="p3", azimuth=90., reference_rms=.12)
        self.assertEqual(plan["event_count"], 3)
        self.assertEqual(plan["player"]["direction_source"], "assigned_simulation")
        for event in plan["events"]:
            self.assertEqual(event["label"], "transient_candidate")
            self.assertEqual(event["player_id"], "p3")
            np.testing.assert_allclose(event["dir"], [1., 0., 0.], atol=1e-12)
            self.assertAlmostEqual(event["weight"], event["rms"] / .12)
            self.assertEqual(event["at"], event["sample"] / RATE)
        json.dumps(plan, allow_nan=False)


class TransientTests(unittest.TestCase):
    def test_broadband_attacks_keep_timing_and_relative_levels(self):
        events = detect_transients(attacks(), RATE)
        self.assertEqual(len(events), 3)
        for event, expected in zip(events, (.3, .7, 1.1)):
            self.assertAlmostEqual(event["at"], expected, delta=.012)
        self.assertAlmostEqual(events[1]["rms"] / events[0]["rms"], 2., places=9)
        self.assertAlmostEqual(events[2]["rms"] / events[0]["rms"], 1.5, places=9)

    def test_antiphase_stereo_uses_energy_not_downmixed_amplitude(self):
        mono = attacks()
        one = detect_transients(mono, RATE)
        two = detect_transients(np.column_stack((mono, -mono)), RATE)
        self.assertEqual(len(two), 3)
        np.testing.assert_allclose([e["rms"] for e in one], [e["rms"] for e in two], atol=1e-12)
        self.assertEqual([e["sample"] for e in one], [e["sample"] for e in two])

    def test_silence_stationary_noise_and_weak_impulses_are_rejected(self):
        self.assertEqual(detect_transients(np.zeros((RATE, 2)), RATE), [])
        noise = np.random.default_rng(1).normal(size=(RATE, 2)) * .03
        self.assertEqual(detect_transients(noise, RATE), [])
        self.assertEqual(detect_transients(attacks(amplitudes=(.003, .005, .004)), RATE), [])

    def test_low_frequency_thump_and_tonal_burst_are_rejected(self):
        t = np.arange(RATE) / RATE
        for frequency in (180., 2500.):
            with self.subTest(frequency=frequency):
                tone = .7 * np.sin(2 * np.pi * frequency * t) * np.exp(-.5 * ((t - .5) / .008) ** 2)
                self.assertEqual(detect_transients(tone, RATE), [])

    def test_nearby_attack_peaks_do_not_generate_duplicate_controls(self):
        samples = attacks(times=(.5, .53), amplitudes=(.3, .6), seconds=1.)
        events = detect_transients(samples, RATE)
        self.assertEqual(len(events), 1)
        self.assertAlmostEqual(events[0]["at"], .53, delta=.016)

    def test_invalid_inputs_and_multichannel_audio_are_rejected(self):
        for samples in (np.zeros((1000, 3)), np.full((1000, 1), np.nan), np.ones((1000, 1)) * 2):
            with self.assertRaises(ValueError):
                detect_transients(samples, RATE)
        for rate in (0, True, 16000.5):
            with self.assertRaises(ValueError):
                detect_transients(np.zeros(1000), rate)


if __name__ == "__main__":
    unittest.main()
