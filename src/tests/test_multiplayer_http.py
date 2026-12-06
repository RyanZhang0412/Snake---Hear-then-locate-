"""Real local HTTP integration tests with simulated input, no hardware/models."""
from http.server import ThreadingHTTPServer
import base64
import hashlib
import json
from pathlib import Path
import re
import sys
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import Mock
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from algorithms.localization.localize import Localizer
from backend.multiplayer.mp_bridge import load_config
from backend.multiplayer_app import MultiplayerEngine, _ClapTap, multiplayer_handler_for

ROOT = Path(__file__).resolve().parents[1]


class AudioHookTests(unittest.TestCase):
    def test_ambiguous_single_doa_does_not_block_registered_multisource_fit(self):
        config = load_config(ROOT / "config" / "multiplayer_config.json")
        positions = Localizer(ROOT / "config" / "array.json").positions
        model = SimpleNamespace(
            positions=positions, gap_cm=6.,
            measure=Mock(return_value=(None, np.zeros(2), np.ones((8, 257)))),
            clap_direction=Mock(return_value=None),
        )
        engine = MultiplayerEngine("demo", model, config)
        clock = [100.]
        engine.mp.clock = lambda: clock[0]
        engine.update(boards=[True, True])
        impulse = np.zeros((512, 8), dtype=np.int32)
        events = [("game", impulse, 10., 16000)]
        monitor = SimpleNamespace(process=Mock(side_effect=[[], events, []]))
        engine.monitor = _ClapTap(monitor, engine._clap)
        engine.mp_estimator = SimpleNamespace(estimate=Mock(return_value={
            "contributions": [{"player_id": "p1", "rms": .02, "confidence": .9},
                              {"player_id": "p6", "rms": .01, "confidence": .9}],
            "diagnostics": {"method": "test-known-directions"},
        }))
        try:
            engine.multiplayer_state()  # A multiplayer page is actively polling.
            engine.on_window((np.zeros((4096, 8), dtype=np.int32), 0., 0))
            engine.on_window((np.zeros((4096, 8), dtype=np.int32), 0., 14336))
            engine.mp_estimator.estimate.assert_called_once()
            model.clap_direction.assert_called_once()
            self.assertEqual(len(engine.game_events), 0, "Legacy single-source rejection remains unchanged")
            clock[0] += .351
            self.assertEqual(engine.mp.read_events(0)["events"], [])
            engine.on_window((np.zeros((4096, 8), dtype=np.int32), 0., 20480))
            controls = engine.mp.read_events(0)["events"]
            self.assertEqual(len(controls), 1)
            self.assertEqual(len(controls[0]["contributors"]), 2)
            self.assertAlmostEqual(controls[0]["speed"], .5)
            engine.mp_last_poll = 0.  # Switching back to the original page stops extra DSP.
            engine.mp_estimator.estimate.reset_mock()
            engine._clap("game", impulse, 20000)
            engine.mp_estimator.estimate.assert_not_called()
        finally:
            engine.close_multiplayer()


class MultiplayerHTTPTests(unittest.TestCase):
    def setUp(self):
        self.engine = MultiplayerEngine("demo", Localizer(ROOT / "config" / "array.json"),
                                        load_config(ROOT / "config" / "multiplayer_config.json"))
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), multiplayer_handler_for(self.engine))
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f"http://127.0.0.1:{self.server.server_port}"

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)
        self.engine.close_multiplayer()

    def request(self, path, payload=None, *, headers=True, raw=None):
        body = raw if raw is not None else (None if payload is None else json.dumps(payload).encode())
        request_headers = {"Content-Type": "application/json"}
        if headers:
            request_headers["X-Array-UI"] = "local"
        req = Request(self.base + path, data=body, headers=request_headers)
        try:
            response = urlopen(req, timeout=3)
        except HTTPError as exc:
            response = exc
        with response:
            data = response.read()
            content = json.loads(data) if "application/json" in response.headers.get("Content-Type", "") else data
            return response.status, content, response.headers

    def test_state_and_original_routes_remain_available(self):
        code, state, _ = self.request("/api/mp/state")
        self.assertEqual(code, 200)
        self.assertEqual(state["input_mode"], "demo")
        self.assertEqual(len(state["players"]), 10)
        self.assertTrue(state["ready"])
        code, original, _ = self.request("/api/state")
        self.assertEqual(code, 200)
        self.assertEqual(original["mode"], "demo")
        self.assertEqual(original["multiplayer_url"], "/multiplayer")
        code, document, _ = self.request("/")
        self.assertEqual(code, 200)
        self.assertEqual(document, (ROOT / "hardware" / "web" / "index.html").read_bytes())

    def test_original_3d_inline_modules_are_allowed_by_exact_hashes(self):
        for path in ("/snake3d/index.html", "/snake3d/hand3d.html"):
            code, document, headers = self.request(path)
            self.assertEqual(code, 200)
            self.assertEqual(document, (ROOT / "frontend" / path[len("/snake3d/"):]).read_bytes())
            policy = headers["Content-Security-Policy"]
            self.assertNotIn("'unsafe-inline'", policy)
            normalized = document.replace(b"\r\n", b"\n").replace(b"\r", b"\n")
            matches = re.findall(rb"<(script|style)\b[^>]*>(.*?)</\1\s*>", normalized, re.I | re.S)
            self.assertTrue(matches)
            for _, body in matches:
                expected = base64.b64encode(hashlib.sha256(body).digest()).decode()
                self.assertIn("'sha256-" + expected + "'", policy)
        _, _, headers = self.request("/snake3d/multiplayer.html")
        self.assertNotIn("wasm-unsafe-eval", headers["Content-Security-Policy"])

    def test_demo_claps_reach_event_feed_and_exact_cancellation_stops(self):
        cursor = self.request("/api/mp/events")[1]["cursor"]
        code, _, _ = self.request("/api/mp/demo", {"type": "claps", "players": [
            {"player_id": "p1", "rms": .02}, {"player_id": "p6", "rms": .02}]})
        self.assertEqual(code, 200)
        code, events, _ = self.request(f"/api/mp/events?after={cursor}")
        self.assertEqual(code, 200)
        self.assertEqual(len(events["events"]), 1)
        self.assertTrue(events["events"][0]["stop"])
        self.assertEqual(events["events"][0]["speed"], 0)

    def test_keyword_routing_mode_reset_and_epochs(self):
        initial = self.request("/api/mp/state")[1]
        code, mode, _ = self.request("/api/mp/mode", {"mode": "competitive"})
        self.assertEqual(code, 200)
        self.assertNotEqual(initial["epoch"], mode["epoch"])
        cursor = mode["cursor"]
        for word in ("snake", "rocket"):
            code, _, _ = self.request("/api/mp/demo", {"type": "keyword", "keyword": word,
                                                      "azimuth": 90, "elevation": 0})
            self.assertEqual(code, 200)
        events = self.request(f"/api/mp/events?after={cursor}")[1]["events"]
        self.assertEqual([e["snake_id"] for e in events], ["p1", "p2"])
        self.assertEqual(events[0]["dir"], events[1]["dir"])
        code, reset, _ = self.request("/api/mp/reset", {})
        self.assertEqual(code, 200)
        self.assertNotEqual(mode["epoch"], reset["epoch"])
        current = self.request("/api/mp/events")[1]
        self.assertTrue(all(event["stop"] for event in current["controls"]))

    def test_invalid_json_payloads_and_event_cursors_are_rejected(self):
        for raw in (b"[]", b"null", b"{", b"x" * 17000):
            code, _, _ = self.request("/api/mp/demo", raw=raw)
            self.assertEqual(code, 400)
        for payload in ({"type": "claps", "players": [{"player_id": "p1", "rms": float("nan")}]},
                        {"type": "claps", "players": "p1"}, {"type": "other"}):
            self.assertEqual(self.request("/api/mp/demo", payload)[0], 400)
        for cursor in ("-1", "nan", "1.5"):
            self.assertEqual(self.request("/api/mp/events?after=" + cursor)[0], 400)

    def test_live_demo_injection_and_registration_prerequisites(self):
        self.engine.mp.input_mode = "live"
        self.assertEqual(self.request("/api/mp/demo", {"type": "claps", "players": []})[0], 400)
        self.assertEqual(self.request("/api/mp/register", {"player_id": "p1", "azimuth": 0})[0], 400)
        self.assertEqual(self.request("/api/mp/register", {"player_id": "p1", "action": "listen"})[0], 409)

    def test_freshness_check_stops_control_when_live_audio_disconnects(self):
        self.engine.mp.demo({"type": "claps", "players": [{"player_id": "p1", "rms": .02}]})
        self.assertFalse(self.engine.mp.read_events()["controls"][0]["stop"])
        self.engine.mode = "live"
        self.engine.mp.input_mode = "live"
        self.engine.update(boards=[False, False])
        code, state, _ = self.request("/api/mp/state")
        self.assertEqual(code, 200)
        self.assertFalse(state["ready"])
        event = self.request("/api/mp/events")[1]["controls"][0]
        self.assertTrue(event["stop"])
        self.assertEqual(event["source"], "disconnect")

    def test_post_needs_local_header_and_static_assets_are_scoped(self):
        self.assertEqual(self.request("/api/mp/reset", {}, headers=False)[0], 404)
        code, data, headers = self.request("/snake3d/snake3d.js")
        self.assertEqual(code, 200)
        self.assertEqual(data, (ROOT / "frontend/snake3d.js").read_bytes())
        self.assertIn("application/javascript", headers["Content-Type"])
        self.assertIn("nosniff", headers["X-Content-Type-Options"])
        for path in ("/snake3d/%2e%2e/app.py", "/snake3d/../README.md", "/snake3d/.gitignore",
                     "/snake3d/levels/%2e%2e/data/scene_0807_20-40s.pcd"):
            self.assertEqual(self.request(path)[0], 404)
        for level in ("hall_0807", "scene_1202"):
            code, meta, _ = self.request(f"/snake3d/levels/{level}/level3d.json")
            self.assertEqual(code, 200)
            self.assertIn("voxel", meta)


if __name__ == "__main__":
    unittest.main()
