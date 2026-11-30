"""Tests for SRP-PHAT candidates, acoustic WebSocket feed, and game.html integration."""
import base64
import hashlib
from http.server import ThreadingHTTPServer
import json
from pathlib import Path
import re
import socket
import struct
import sys
import tempfile
import threading
import unittest
from urllib.request import Request, urlopen

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from acoustic_ws import AcousticFeedServer, WS_GUID, build_acoustic_frame, direction_vector_cw
from app import Engine, save_calibration
from localize import Localizer, RATE, WINDOW
from mp_bridge import load_config
from multiplayer_app import MultiplayerEngine, multiplayer_handler_for

ROOT = Path(__file__).resolve().parents[1]


def _synth_plane_wave(positions, azimuth_deg, elevation_deg, rng, amplitude=250000.):
    az = np.deg2rad(azimuth_deg)
    el = np.deg2rad(elevation_deg)
    direction = np.array([np.cos(el) * np.cos(az), np.cos(el) * np.sin(az), np.sin(el)])
    delays = (positions @ direction) * (RATE / 343.)
    n = WINDOW
    freqs = np.fft.rfftfreq(n, 1. / RATE)
    base = rng.standard_normal(n)
    spec = np.fft.rfft(base)
    spec[(freqs < 500) | (freqs > 3400)] = 0
    out = np.empty((n, len(positions)), dtype=float)
    for ch, delay in enumerate(delays):
        # Positive delay in Localizer means channel arrives earlier if delta = pos[i] - pos[j].
        shifted = spec * np.exp(-2j * np.pi * freqs * delay / RATE)
        out[:, ch] = np.fft.irfft(shifted, n=n)
    out *= amplitude / max(float(np.std(out)), 1e-6)
    return out


def _ws_read_frame(sock):
    head = sock.recv(2)
    assert len(head) == 2
    opcode = head[0] & 0x0F
    length = head[1] & 0x7F
    if length == 126:
        length = struct.unpack(">H", sock.recv(2))[0]
    elif length == 127:
        length = struct.unpack(">Q", sock.recv(8))[0]
    buf = bytearray()
    while len(buf) < length:
        chunk = sock.recv(length - len(buf))
        if not chunk:
            break
        buf.extend(chunk)
    return opcode, bytes(buf)


class CandidateExtractionTests(unittest.TestCase):
    def setUp(self):
        self.model = Localizer(ROOT / "array.json")

    def test_single_source_returns_matching_top_candidate(self):
        rng = np.random.default_rng(7)
        audio = _synth_plane_wave(self.model.positions, 45., 15., rng).astype(np.int32)
        corr = self.model.correlations(audio)
        self.assertIsNotNone(corr)
        est = self.model.direction(corr, phase=0., offset=0.)
        self.assertIsNotNone(est["azimuth"])
        self.assertTrue(est["candidates"])
        top = est["candidates"][0]
        self.assertEqual(top["azimuth"], est["azimuth"])
        self.assertEqual(top["elevation"], est["elevation"])
        self.assertEqual(top["score"], est["score"])

    def test_two_equal_sources_expose_both_candidates_even_when_single_winner_abstains(self):
        rng = np.random.default_rng(42)
        a = _synth_plane_wave(self.model.positions, 30., 0., rng)
        b = _synth_plane_wave(self.model.positions, 210., 0., rng)
        audio = (a + b).astype(np.int32)
        corr = self.model.correlations(audio)
        self.assertIsNotNone(corr)
        est = self.model.direction(corr, phase=0., offset=0.)
        self.assertGreaterEqual(len(est["candidates"]), 2)
        azimuths = [c["azimuth"] for c in est["candidates"][:2] if c["azimuth"] is not None]
        self.assertEqual(len(azimuths), 2)
        sep = abs((azimuths[0] - azimuths[1] + 180) % 360 - 180)
        self.assertGreaterEqual(sep, 28.)


class AcousticFeedTests(unittest.TestCase):
    def test_direction_vector_matches_audio_api_convention(self):
        # 0 deg = front (+y), 90 deg = right (+x), +90 el = up (+z).
        self.assertEqual(direction_vector_cw(0., 0.), [0., 1., 0.])
        self.assertEqual(direction_vector_cw(90., 0.), [1., 0., 0.])
        self.assertEqual(direction_vector_cw(180., 0.), [0., -1., 0.])
        self.assertEqual(direction_vector_cw(270., 0.), [-1., 0., 0.])
        self.assertEqual(direction_vector_cw(0., 90.), [0., 0., 1.])

    def test_build_acoustic_frame_formats_direction_loudness_and_candidates(self):
        state = {
            "source": "tracking",
            "calibration": "calibrated",
            "azimuth": 30.,
            "elevation": 15.,
            "score": 0.62,
            "level_dbfs": -22.0,
            "noise_floor_dbfs": -40.0,
            "candidates": [
                {"azimuth": 30., "elevation": 15., "score": 0.62},
                {"azimuth": 210., "elevation": 0., "score": 0.41},
            ],
        }
        frame = build_acoustic_frame(state, player=1, timestamp=1234.5)
        self.assertEqual(frame["azimuth_cw_deg"], 30.0)
        self.assertEqual(frame["elevation_deg"], 15.0)
        self.assertEqual(frame["player"], 1)
        self.assertEqual(frame["level"], 0.5)
        self.assertTrue(frame["calibrated"])
        self.assertEqual(len(frame["candidates"]), 2)
        self.assertEqual(frame["candidates"][0]["azimuth_cw_deg"], 30.0)
        self.assertEqual(len(frame["dir"]), 3)

    def test_websocket_handshake_broadcast_and_ping(self):
        feed = AcousticFeedServer("127.0.0.1", 0).start()
        try:
            key = base64.b64encode(b"0123456789abcdef").decode("ascii")
            expected_accept = base64.b64encode(
                hashlib.sha1((key + WS_GUID).encode("ascii")).digest()
            ).decode("ascii")
            with socket.create_connection(("127.0.0.1", feed.port), timeout=3) as client:
                client.settimeout(3)
                client.sendall((
                    "GET / HTTP/1.1\r\n"
                    f"Host: 127.0.0.1:{feed.port}\r\n"
                    "Upgrade: websocket\r\n"
                    "Connection: Upgrade\r\n"
                    f"Sec-WebSocket-Key: {key}\r\n"
                    "Sec-WebSocket-Version: 13\r\n\r\n"
                ).encode("ascii"))
                resp = b""
                while b"\r\n\r\n" not in resp:
                    resp += client.recv(1024)
                self.assertIn(b"101 Switching Protocols", resp)
                self.assertIn(expected_accept.encode("ascii"), resp)

                # Wait briefly for server registration, then publish.
                for _ in range(50):
                    if feed.client_count == 1:
                        break
                    threading.Event().wait(0.01)
                self.assertEqual(feed.client_count, 1)

                payload = {"azimuth_cw_deg": 45.0, "elevation_deg": 10.0, "level": 0.65,
                           "candidates": [{"azimuth_cw_deg": 45.0, "elevation_deg": 10.0, "score": 0.7}]}
                feed.publish(payload)
                opcode, data = _ws_read_frame(client)
                self.assertEqual(opcode, 0x1)
                self.assertEqual(json.loads(data.decode("utf-8")), payload)

                # Masked client PING -> server PONG.
                mask = b"\x11\x22\x33\x44"
                ping_body = b"hi"
                masked = bytes(b ^ mask[i % 4] for i, b in enumerate(ping_body))
                client.sendall(bytes([0x89, 0x80 | len(ping_body)]) + mask + masked)
                opcode, pong = _ws_read_frame(client)
                self.assertEqual(opcode, 0xA)
                self.assertEqual(pong, ping_body)
        finally:
            feed.close()


class MergedIntegrationHTTPTests(unittest.TestCase):
    def setUp(self):
        self.engine = MultiplayerEngine("demo", Localizer(ROOT / "array.json"),
                                        load_config(ROOT / "multiplayer_config.json"))
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), multiplayer_handler_for(self.engine))
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f"http://127.0.0.1:{self.server.server_port}"

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)
        self.engine.close_multiplayer()

    def test_game_html_csp_hashes_and_lan_ws_connect_src(self):
        req = Request(self.base + "/snake3d/game.html",
                      headers={"Host": "192.168.137.234:8000"})
        with urlopen(req, timeout=3) as resp:
            self.assertEqual(resp.status, 200)
            body = resp.read()
            policy = resp.headers["Content-Security-Policy"]
        self.assertEqual(body, (ROOT / "snake3d/game.html").read_bytes())
        self.assertNotIn("'unsafe-inline'", policy)
        self.assertIn("ws://192.168.137.234:*", policy)
        normalized = body.replace(b"\r\n", b"\n").replace(b"\r", b"\n")
        matches = re.findall(rb"<(script|style)\b[^>]*>(.*?)</\1\s*>", normalized, re.I | re.S)
        self.assertTrue(matches)
        for _, snippet in matches:
            digest = base64.b64encode(hashlib.sha256(snippet).digest()).decode()
            self.assertIn("'sha256-" + digest + "'", policy)

    def test_api_acoustic_endpoint_returns_primitives(self):
        with urlopen(self.base + "/api/acoustic", timeout=3) as resp:
            self.assertEqual(resp.status, 200)
            data = json.loads(resp.read().decode("utf-8"))
        for key in ("timestamp", "source", "calibrated", "level", "candidates"):
            self.assertIn(key, data)

    def test_multiplayer_engine_loads_saved_calibration(self):
        with tempfile.TemporaryDirectory() as tmp:
            cal = Path(tmp) / "calibration.json"
            save_calibration(cal, 1.234, 6.0)
            eng = MultiplayerEngine("live", Localizer(ROOT / "array.json"),
                                    load_config(ROOT / "multiplayer_config.json"),
                                    calibration_path=cal)
            try:
                self.assertAlmostEqual(eng.offset, 1.234, places=3)
                snap = eng.snapshot()
                self.assertEqual(snap["calibration"], "calibrated")
                self.assertTrue(snap["calibration_saved"])
            finally:
                eng.close_multiplayer()


if __name__ == "__main__":
    unittest.main()
