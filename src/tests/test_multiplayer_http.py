"""Local HTTP integration tests with simulated voice input, no hardware required."""
from http.server import ThreadingHTTPServer
import base64
import hashlib
import json
from pathlib import Path
import re
import sys
import threading
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from algorithms.localization.localize import Localizer
from backend.multiplayer.mp_bridge import load_config
from backend.multiplayer_app import MultiplayerEngine, multiplayer_handler_for

ROOT = Path(__file__).resolve().parents[1]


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
        self.assertEqual(state["keywords"]["p1"], "snake")
        self.assertEqual(state["keywords"]["p2"], "rocket")
        self.assertTrue(state["ready"])
        code, original, _ = self.request("/api/state")
        self.assertEqual(code, 200)
        self.assertEqual(original["mode"], "demo")
        self.assertEqual(original["game_url"], "/game")
        code, document, _ = self.request("/")
        self.assertEqual(code, 200)
        self.assertEqual(document, (ROOT / "hardware" / "web" / "index.html").read_bytes())

    def test_3d_game_inline_modules_are_allowed_by_exact_hashes(self):
        for path in ("/snake3d/index.html", "/snake3d/hand3d.html", "/snake3d/game.html"):
            code, document, headers = self.request(path)
            self.assertEqual(code, 200)
            self.assertEqual(document, (ROOT / "frontend" / path[len("/snake3d/"):]).read_bytes())
            policy = headers["Content-Security-Policy"]
            self.assertNotIn("'unsafe-inline'", policy)
            normalized = document.replace(b"\r\n", b"\n").replace(b"\r", b"\n")
            matches = re.findall(rb"<(script|style)\b([^>]*)>(.*?)</\1\s*>", normalized, re.I | re.S)
            self.assertTrue(matches)
            for kind, attrs, body in matches:
                if kind.lower() == b"script" and re.search(rb"\bsrc\s*=", attrs, re.I):
                    continue
                expected = base64.b64encode(hashlib.sha256(body).digest()).decode()
                self.assertIn("'sha256-" + expected + "'", policy)

    def test_demo_bond_reaches_event_feed_and_exact_cancellation_stops(self):
        cursor = self.request("/api/mp/events")[1]["cursor"]
        code, _, _ = self.request("/api/mp/demo", {"type": "bond", "players": [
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
        for payload in ({"type": "bond", "players": [{"player_id": "p1", "rms": float("nan")}]},
                        {"type": "bond", "players": "p1"}, {"type": "other"}):
            self.assertEqual(self.request("/api/mp/demo", payload)[0], 400)
        for cursor in ("-1", "nan", "1.5"):
            self.assertEqual(self.request("/api/mp/events?after=" + cursor)[0], 400)

    def test_live_demo_injection_and_registration_prerequisites(self):
        self.engine.mp.input_mode = "live"
        self.assertEqual(self.request("/api/mp/demo", {"type": "bond", "players": []})[0], 400)
        self.assertEqual(self.request("/api/mp/register", {"player_id": "p1", "azimuth": 0})[0], 400)

    def test_freshness_check_stops_control_when_live_audio_disconnects(self):
        self.engine.mp.demo({"type": "bond", "players": [{"player_id": "p1", "rms": .02}]})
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
