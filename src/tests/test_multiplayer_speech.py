"""Keyword routing tests use decoder doubles and need no speech model."""
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from algorithms.localization.localize import RATE
from backend.multiplayer.multiplayer_speech import KeywordRecognizer, KeywordRouter, MultiplayerSpeechTrigger


PLAYERS = [{"id": "p1", "keyword": "Dragon"}, {"id": "p2", "keyword": "Rocket"},
           {"id": "p3", "keyword": "Banana"}, {"id": "p4", "keyword": "Tiger"}]


def result(text, confidence=.9):
    return {"text": text, "result": [{"word": word, "conf": confidence}
                                      for word in text.lower().split()]}


class KeywordRoutingTests(unittest.TestCase):
    def setUp(self):
        self.router = KeywordRouter(PLAYERS)

    def test_whole_keywords_and_optional_hey_route_to_their_players(self):
        for i, player in enumerate(PLAYERS, 1):
            for text in (player["keyword"].lower(), "hey " + player["keyword"].lower()):
                self.assertEqual(self.router.match_result(result(text))["player_id"], f"p{i}")

    def test_substrings_extra_words_and_two_players_are_rejected(self):
        for text in ("dragonfly", "rockets", "a tiger", "dragon rocket", "hey dragon tiger", "tiger tiger"):
            self.assertIsNone(self.router.match_result(result(text)))

    def test_confidence_and_word_metadata_are_required(self):
        self.assertIsNone(self.router.match_result(result("dragon", .64)))
        self.assertEqual(self.router.match_result(result("dragon", .65))["player_id"], "p1")
        for confidence in (float("nan"), float("inf"), -1, 2, True, "0.9"):
            self.assertIsNone(self.router.match_result(result("dragon", confidence)))
        self.assertIsNone(self.router.match_result({"text": "dragon"}))
        self.assertIsNone(self.router.match_result({"text": "dragon", "result": [{"word": "rocket", "conf": .9}]}))

    def test_multiword_keywords_need_all_keyword_words_confident(self):
        router = KeywordRouter([{"id": "p1", "keyword": "blue dragon"}])
        parsed = result("hey blue dragon")
        parsed["result"][0]["conf"] = .2  # Wake prefix does not identify the player.
        self.assertEqual(router.match_result(parsed)["player_id"], "p1")
        parsed["result"][1]["conf"] = .3
        self.assertIsNone(router.match_result(parsed))

    def test_duplicate_ids_keywords_and_invalid_rosters_are_rejected(self):
        invalid = [[], [{"id": "p1", "keyword": "dragon"}, {"id": "p1", "keyword": "tiger"}],
                   [{"id": "p1", "keyword": "dragon"}, {"id": "p2", "keyword": "DRAGON"}],
                   [{"id": "p1", "keyword": "hey dragon"}], [{"id": "", "keyword": "dragon"}],
                   [{"id": "p1", "keyword": "dragon1"}]]
        for players in invalid:
            with self.assertRaises(ValueError):
                KeywordRouter(players)


class FakeDecoder:
    def __init__(self, first, last, completed=True):
        self.first, self.last, self.completed = first, last, completed
        self.words = False

    def SetWords(self, enabled):
        self.words = enabled

    def AcceptWaveform(self, pcm):
        self.pcm = pcm
        return self.completed

    def Result(self):
        return json.dumps(self.first)

    def FinalResult(self):
        return json.dumps(self.last)


class VoskAdapterTests(unittest.TestCase):
    def recognizer(self, decoder):
        recognizer = KeywordRecognizer.__new__(KeywordRecognizer)
        KeywordRouter.__init__(recognizer, PLAYERS)
        recognizer.model = object()
        recognizer.recognizer_factory = lambda *args: decoder
        return recognizer

    def test_complete_keyword_and_empty_tail(self):
        decoder = FakeDecoder(result("dragon"), result(""))
        recognizer = self.recognizer(decoder)
        self.assertEqual(recognizer.recognize(np.arange(1600))["player_id"], "p1")
        self.assertTrue(decoder.words)
        self.assertEqual(len(decoder.pcm), 3200)

    def test_second_trailing_keyword_cannot_be_ignored(self):
        decoder = FakeDecoder(result("dragon"), result("rocket"))
        self.assertIsNone(self.recognizer(decoder).recognize(np.arange(1600)))

    def test_final_result_only_and_invalid_signal(self):
        decoder = FakeDecoder(result(""), result("banana"), completed=False)
        recognizer = self.recognizer(decoder)
        self.assertEqual(recognizer.recognize(np.arange(1600))["player_id"], "p3")
        for signal in ([], np.zeros(10), [float("nan")], np.zeros((10, 2))):
            self.assertIsNone(recognizer.recognize(signal))


class RecordingRecognizer:
    def __init__(self, player_id="p1"):
        self.player_id = player_id
        self.calls = 0

    def recognize(self, signal):
        self.calls += 1
        return {"player_id": self.player_id, "keyword": "dragon", "confidence": .9}


class SpeechDirectionTests(unittest.TestCase):
    def setUp(self):
        self.recognizer = RecordingRecognizer()
        self.trigger = MultiplayerSpeechTrigger(self.recognizer, np.zeros((8, 3)))
        wave = np.sin(np.arange(RATE // 2) * .3) * 1e7
        self.audio = np.repeat(wave[:, None], 8, axis=1)

    def tearDown(self):
        self.trigger.close()

    def test_identity_does_not_depend_on_room_sector(self):
        for azimuth in (0, 90, 180, 270):
            routed = self.trigger.recognize(self.audio, {"azimuth": azimuth, "elevation": 0}, None)
            self.assertEqual(routed["player_id"], "p1")
            self.assertEqual(routed["direction"]["azimuth"], azimuth)
            self.assertGreater(routed["rms"], 0)

    def test_missing_or_invalid_direction_never_emits_command(self):
        for direction in (None, {}, {"azimuth": None, "elevation": None},
                          {"azimuth": float("nan"), "elevation": 0},
                          {"azimuth": None, "elevation": 45},
                          {"azimuth": 0, "elevation": 100}):
            self.assertIsNone(self.trigger.recognize(self.audio, direction, None))
        self.assertEqual(self.recognizer.calls, 0)

    def test_planar_direction_is_supported_without_inventing_elevation(self):
        routed = self.trigger.recognize(self.audio, {"azimuth": 90, "elevation": None}, None)
        self.assertIsNone(routed["direction"]["elevation"])

    def test_cleaned_and_raw_disagreement_is_rejected(self):
        first = {"player_id": "p1", "keyword": "dragon", "confidence": .9}
        second = {"player_id": "p2", "keyword": "rocket", "confidence": .95}
        with patch("backend.multiplayer.multiplayer_speech.speech_audio", return_value=(np.ones(10), np.ones(10))), \
                patch.object(self.recognizer, "recognize", side_effect=[first, second]):
            self.assertIsNone(self.trigger.recognize(self.audio, {"azimuth": 0, "elevation": 0}, None))

    def test_pause_discards_result_of_previous_game_mode(self):
        from concurrent.futures import Future
        pending = Future()
        pending.set_result({"player_id": "p1", "keyword": "dragon", "confidence": .9,
                            "direction": {"azimuth": 0, "elevation": 0}, "rms": .1})
        self.trigger.pending = pending
        self.trigger.use_result = True
        self.trigger.pause()
        emitted = self.trigger.process(self.audio[:4096], 0, False, None, None)
        self.assertIsNone(emitted)


if __name__ == "__main__":
    unittest.main()
