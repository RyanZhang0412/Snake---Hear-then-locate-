"""Per-player spoken keywords for the shared-room multiplayer game.

Identity comes from the recognized phrase, never from a room sector. Direction
comes from the same utterance's stable acoustic estimates. This front end
accepts one utterance at a time; it does not separate overlapping voices.

Vosk is an optional live-input dependency. Importing this module and using the
demo or the pure keyword router does not require Vosk or a downloaded model.
The original ``speech_events.py`` and its Snake trigger remain unchanged.
"""
import json
import math
from pathlib import Path
import re

import numpy as np

from algorithms.localization.localize import RATE
from hardware.speech.speech_events import SpeechTrigger, speech_audio


def _phrase(value):
    """Normalize case/spacing without accepting substring keyword matches."""
    if not isinstance(value, str):
        return ""
    return " ".join(value.casefold().strip(" \t\r\n.,!?;:").split())


class KeywordRouter:
    """Validate a roster and route whole, confident decoder results.

``players`` contains objects with unique ``id`` and ``keyword`` strings. Each
keyword accepts its exact phrase and an optional ``hey`` prefix. A complete
result mentioning multiple keywords is rejected rather than arbitrarily
selecting a player.
    """

    def __init__(self, players, min_confidence=.65):
        if (isinstance(min_confidence, bool)
                or not isinstance(min_confidence, (int, float))
                or not math.isfinite(min_confidence)
                or not 0 <= min_confidence <= 1):
            raise ValueError("keyword min_confidence must be between 0 and 1")
        if not isinstance(players, (list, tuple)) or not players:
            raise ValueError("at least one keyword player is required")
        self.min_confidence = float(min_confidence)
        self.phrases = {}
        self.players = {}
        for player in players:
            if not isinstance(player, dict):
                raise ValueError("keyword players must be objects")
            player_id = player.get("id")
            keyword = _phrase(player.get("keyword"))
            if not isinstance(player_id, str) or not player_id.strip():
                raise ValueError("keyword player IDs must be nonempty strings")
            if player_id in self.players:
                raise ValueError("keyword player IDs must be unique")
            if (not re.fullmatch(r"[a-z]+(?: [a-z]+){0,2}", keyword)
                    or keyword == "hey" or keyword.startswith("hey ")):
                raise ValueError("keywords must be one to three English words without a hey prefix")
            aliases = (keyword, "hey " + keyword)
            if any(alias in self.phrases for alias in aliases):
                raise ValueError("each player must have a different keyword")
            entry = {"player_id": player_id, "keyword": keyword}
            self.players[player_id] = entry
            for alias in aliases:
                self.phrases[alias] = entry
        self.grammar = [*self.phrases, "[unk]"]

    def match_result(self, result):
        """Return a player only for a complete, word-aligned Vosk result."""
        if not isinstance(result, dict):
            return None
        text = _phrase(result.get("text"))
        entry = self.phrases.get(text)
        if entry is None:
            return None
        words = result.get("result")
        if not isinstance(words, list) or not words:
            return None
        if any(not isinstance(word, dict) for word in words):
            return None
        if [_phrase(word.get("word")) for word in words] != text.split():
            return None
        keyword_words = words[1:] if text.startswith("hey ") else words
        confidence = []
        for word in keyword_words:
            value = word.get("conf")
            if (isinstance(value, bool) or not isinstance(value, (int, float))
                    or not math.isfinite(value) or not 0 <= value <= 1):
                return None
            confidence.append(float(value))
        if not confidence or min(confidence) < self.min_confidence:
            return None
        return {**entry, "confidence": min(confidence)}


class KeywordRecognizer(KeywordRouter):
    """Decode configured player phrases with a local Vosk model."""

    def __init__(self, model_path, players, min_confidence=.65):
        super().__init__(players, min_confidence)
        model_path = Path(model_path)
        if not model_path.is_dir():
            raise FileNotFoundError(f"Multiplayer Vosk model directory is missing: {model_path}")
        try:
            from vosk import KaldiRecognizer, Model, SetLogLevel
        except ImportError as exc:
            raise ImportError("Multiplayer voice input requires Vosk; install requirements-multiplayer.txt") from exc
        SetLogLevel(-1)
        try:
            self.model = Model(str(model_path))
        except Exception as exc:
            raise RuntimeError(f"Could not load the multiplayer Vosk model at {model_path}") from exc
        self.recognizer_factory = KaldiRecognizer

    def recognize(self, signal):
        signal = np.asarray(signal, dtype=float)
        if signal.ndim != 1 or not len(signal) or not np.isfinite(signal).all():
            return None
        peak = float(np.max(np.abs(signal)))
        if peak <= 0:
            return None
        pcm = np.clip(signal * (30000. / peak), -32768, 32767).astype("<i2")
        decoder = self.recognizer_factory(self.model, RATE, json.dumps(self.grammar))
        decoder.SetWords(True)
        completed = decoder.AcceptWaveform(pcm.tobytes())
        # Include a possible trailing result. This prevents routing the first
        # keyword when a single captured phrase actually contains two players.
        results = []
        if completed:
            results.append(json.loads(decoder.Result()))
        results.append(json.loads(decoder.FinalResult()))
        merged = {
            "text": " ".join(r.get("text", "") for r in results).strip(),
            "result": [word for r in results for word in r.get("result", [])],
        }
        return self.match_result(merged)


def _valid_direction(direction):
    if not isinstance(direction, dict):
        return None
    azimuth, elevation = direction.get("azimuth"), direction.get("elevation")
    if azimuth is None and elevation is None:
        return None
    for value in (azimuth, elevation):
        if value is not None and (isinstance(value, bool)
                                  or not isinstance(value, (int, float, np.number))
                                  or not math.isfinite(value)):
            return None
    if elevation is not None and not -90 <= elevation <= 90:
        return None
    # Undefined azimuth is meaningful only for a direction near a pole.
    if azimuth is None and abs(elevation) < 88:
        return None
    return {"azimuth": None if azimuth is None else float(azimuth) % 360,
            "elevation": None if elevation is None else float(elevation)}


class MultiplayerSpeechTrigger(SpeechTrigger):
    """Async keyword decoding with the original utterance-specific direction.

The inherited segmenter calls ``stable_direction`` on estimates collected
inside the same phrase before submitting it to the decoder worker. ``pause``
invalidates a pending result when the game mode/calibration changes.
    """

    def recognize(self, audio, direction, noise):
        direction = _valid_direction(direction)
        if direction is None:
            return None
        audio = np.asarray(audio)
        if (audio.ndim != 2 or audio.shape[1] != 8 or not len(audio)
                or not np.isfinite(audio).all()):
            return None
        raw, cleaned = speech_audio(audio, self.positions, direction, noise)
        matches = [self.recognizer.recognize(cleaned)]
        if cleaned is not raw:
            matches.append(self.recognizer.recognize(raw))
        matches = [match for match in matches if match is not None]
        if not matches or len({match["player_id"] for match in matches}) != 1:
            return None
        match = max(matches, key=lambda item: item["confidence"])
        rms = float(np.sqrt(np.mean(raw * raw))) / (2 ** 31)
        if not math.isfinite(rms) or rms <= 0:
            return None
        return {**match, "direction": direction, "rms": rms}
