"""Stdlib-only bidirectional WebSocket server and acoustic telemetry frame builder.

Provides real-time acoustic primitives (3D direction, loudness, SRP-PHAT
candidates, and mode/player/event tags) compatible with snake3d/AUDIO_API.md,
plus client-to-server JSON commands for mode selection, calibration, and
player registration.
"""
import base64
import hashlib
import json
import math
import socket
import struct
import threading
import time

WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"

MODE_ALIASES = {
    "solo": "solo",
    "single": "solo",
    "continuous": "solo",
    "1p": "solo",
    "coop": "cooperative",
    "cooperative": "cooperative",
    "bond": "cooperative",
    "claps": "cooperative",
    "compete": "competitive",
    "competitive": "competitive",
    "duel": "competitive",
    "keywords": "competitive",
}


def resolve_mode(request):
    """Map mode names or game.html {players, mp} configs to solo/cooperative/competitive."""
    if isinstance(request, str):
        key = request.strip().lower()
        if key in MODE_ALIASES:
            return MODE_ALIASES[key]
        raise ValueError(f"unsupported mode: {request!r}")
    if not isinstance(request, dict):
        raise ValueError("mode request must be a string or object")
    if request.get("mode") is not None:
        return resolve_mode(str(request["mode"]))
    players = request.get("players")
    if players is not None:
        if int(players) == 1:
            return "solo"
        if int(players) >= 2:
            mp = str(request.get("mp", "cooperative")).strip().lower()
            if mp in MODE_ALIASES and MODE_ALIASES[mp] != "solo":
                return MODE_ALIASES[mp]
            raise ValueError(f"unsupported multiplayer rule: {mp!r}")
    raise ValueError("specify mode ('solo', 'cooperative', 'competitive') or players")


def normalize_player_id(value):
    """Accept 1/'1'/'p1' and return ('p1', 1)."""
    if isinstance(value, bool) or value is None:
        raise ValueError("player is required")
    if isinstance(value, int):
        if value < 1 or value > 10:
            raise ValueError("player index must be from 1 to 10")
        return f"p{value}", value
    text = str(value).strip().lower()
    if text.isdigit():
        idx = int(text)
        if 1 <= idx <= 10:
            return f"p{idx}", idx
    if text.startswith("p") and text[1:].isdigit():
        idx = int(text[1:])
        if 1 <= idx <= 10:
            return text, idx
    raise ValueError(f"invalid player identifier: {value!r}")


def player_number(player_id):
    """Convert 'p1' -> 1, or return None if not numbered."""
    if isinstance(player_id, int) and not isinstance(player_id, bool):
        return player_id
    if isinstance(player_id, str) and player_id.startswith("p") and player_id[1:].isdigit():
        return int(player_id[1:])
    return None


def direction_vector_cw(azimuth_cw_deg, elevation_deg=0.):
    """Unit vector in snake3d/AUDIO_API.md frame: x=right, y=forward, z=up."""
    if azimuth_cw_deg is None:
        if elevation_deg is None:
            return None
        return [0., 0., 1. if elevation_deg >= 0 else -1.]
    az = math.radians(azimuth_cw_deg)
    el = math.radians(0. if elevation_deg is None else elevation_deg)
    horiz = math.cos(el)
    return [round(horiz * math.sin(az), 4),
            round(horiz * math.cos(az), 4),
            round(math.sin(el), 4)]


def angles_from_game_dir(vec):
    """Inverse of direction_vector_cw: [x=right, y=forward, z=up] -> (azimuth_cw_deg, elevation_deg)."""
    if not vec or len(vec) != 3:
        return None, None
    x, y, z = float(vec[0]), float(vec[1]), float(vec[2])
    norm = math.sqrt(x * x + y * y + z * z)
    if norm < 1e-6:
        return None, None
    x, y, z = x / norm, y / norm, z / norm
    el = math.degrees(math.asin(max(-1., min(1., z))))
    az = None if abs(el) >= 89.5 else (math.degrees(math.atan2(x, y)) % 360.)
    return (None if az is None else round(az, 1)), round(el, 1)


def normalize_level(level_dbfs, noise_floor_dbfs=None):
    """Map dBFS loudness into 0..1 for snake speed control."""
    if level_dbfs is None or not math.isfinite(level_dbfs):
        return None
    if noise_floor_dbfs is not None and math.isfinite(noise_floor_dbfs):
        # Rise above the learned ambient room floor (3..33 dB -> 0..1).
        norm = (level_dbfs - noise_floor_dbfs - 3.) / 30.
    else:
        norm = (level_dbfs + 60.) / 48.
    return round(max(0., min(1., norm)), 3)


def format_candidates(candidates):
    """Normalize Localizer candidates into AUDIO_API.md-friendly objects."""
    items = []
    for cand in candidates or ():
        az = cand.get("azimuth", cand.get("azimuth_cw_deg"))
        el = cand.get("elevation", cand.get("elevation_deg"))
        score = cand.get("score")
        entry = {"score": round(float(score), 3) if score is not None else None}
        if az is not None and math.isfinite(az):
            entry["azimuth_cw_deg"] = round(float(az) % 360., 1)
        if el is not None and math.isfinite(el):
            entry["elevation_deg"] = round(float(el), 1)
        vec = direction_vector_cw(entry.get("azimuth_cw_deg"), entry.get("elevation_deg", 0.))
        if vec is not None:
            entry["dir"] = vec
        items.append(entry)
    return items


def build_acoustic_frame(state, *, direction=None, candidates=None, player=None,
                         event=None, speed=None, timestamp=None, mode=None,
                         telemetry_only=False, extra=None):
    """Build a JSON-serializable acoustic telemetry packet from Engine state."""
    level_dbfs = state.get("level_dbfs")
    noise_floor = state.get("noise_floor_dbfs")
    level = normalize_level(level_dbfs, noise_floor)
    frame = {
        "type": "acoustic",
        "mode": mode or state.get("acoustic_mode", "solo"),
        "timestamp": round(time.time() if timestamp is None else float(timestamp), 3),
        "source": state.get("source"),
        "calibrated": state.get("calibration") == "calibrated",
        "level": None if telemetry_only else level,
        "level_dbfs": level_dbfs,
        "noise_floor_dbfs": round(float(noise_floor), 1) if noise_floor is not None else None,
        "rms": round(10 ** (level_dbfs / 20.), 6) if level_dbfs is not None else None,
        "candidates": format_candidates(state.get("candidates") if candidates is None else candidates),
    }
    if not telemetry_only:
        if direction is None and state.get("source") == "tracking":
            direction = {
                "azimuth": state.get("azimuth"),
                "elevation": state.get("elevation"),
                "score": state.get("score"),
            }
        if direction is not None:
            vec_in = direction.get("dir")
            az = direction.get("azimuth", direction.get("azimuth_cw_deg"))
            el = direction.get("elevation", direction.get("elevation_deg"))
            score = direction.get("score")
            if vec_in is not None and az is None:
                az, el = angles_from_game_dir(vec_in)
            if az is not None and math.isfinite(az):
                frame["azimuth_cw_deg"] = round(float(az) % 360., 1)
                frame["elevation_deg"] = round(float(0. if el is None else el), 1)
                frame["dir"] = ([round(float(v), 4) for v in vec_in] if vec_in is not None
                                else direction_vector_cw(frame["azimuth_cw_deg"], frame["elevation_deg"]))
            elif el is not None and math.isfinite(el):
                frame["elevation_deg"] = round(float(el), 1)
                frame["dir"] = ([round(float(v), 4) for v in vec_in] if vec_in is not None
                                else direction_vector_cw(None, frame["elevation_deg"]))
            if score is not None and math.isfinite(score):
                frame["score"] = round(float(score), 3)
        if speed is not None and math.isfinite(speed):
            frame["speed"] = round(float(speed), 3)
    if player is not None:
        frame["player"] = player
    if event is not None:
        frame["event"] = event
    if extra:
        frame.update(extra)
    return frame


def encode_ws_frame(payload: bytes, opcode: int = 0x1) -> bytes:
    """Encode a single unmasked server-to-client RFC 6455 WebSocket frame."""
    header = bytes([0x80 | (opcode & 0x0F)])
    n = len(payload)
    if n < 126:
        return header + bytes([n]) + payload
    if n < 65536:
        return header + bytes([126]) + struct.pack(">H", n) + payload
    return header + bytes([127]) + struct.pack(">Q", n) + payload


def _ws_handshake(conn: socket.socket) -> bool:
    conn.settimeout(3.0)
    req = b""
    while b"\r\n\r\n" not in req:
        chunk = conn.recv(4096)
        if not chunk or len(req) > 16384:
            return False
        req += chunk
    key = None
    for line in req.decode("latin1").split("\r\n"):
        if line.lower().startswith("sec-websocket-key:"):
            key = line.split(":", 1)[1].strip()
            break
    if not key:
        conn.sendall(b"HTTP/1.1 400 Bad Request\r\nContent-Length: 0\r\n\r\n")
        return False
    accept = base64.b64encode(hashlib.sha1((key + WS_GUID).encode("ascii")).digest()).decode("ascii")
    conn.sendall((
        "HTTP/1.1 101 Switching Protocols\r\n"
        "Upgrade: websocket\r\n"
        "Connection: Upgrade\r\n"
        f"Sec-WebSocket-Accept: {accept}\r\n\r\n"
    ).encode("ascii"))
    return True


def _recv_exact(conn: socket.socket, size: int) -> bytes:
    buf = bytearray()
    while len(buf) < size:
        chunk = conn.recv(size - len(buf))
        if not chunk:
            return b""
        buf.extend(chunk)
    return bytes(buf)


class AcousticFeedServer:
    """Multi-client bidirectional RFC 6455 WebSocket server for acoustic frames & commands."""

    def __init__(self, host="127.0.0.1", port=8765, *, on_message=None, on_connect=None):
        self.host = host
        self._requested_port = port
        self._on_message = on_message
        self._on_connect = on_connect
        self._sock = None
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._clients = {}  # conn -> lock
        self._latest = None
        self._thread = None

    @property
    def port(self):
        if self._sock is None:
            return None
        return self._sock.getsockname()[1]

    @property
    def client_count(self):
        with self._lock:
            return len(self._clients)

    def set_callbacks(self, *, on_message=None, on_connect=None):
        with self._lock:
            self._on_message = on_message
            self._on_connect = on_connect

    def start(self):
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind((self.host, self._requested_port))
        sock.listen(16)
        sock.settimeout(0.5)
        self._sock = sock
        self._thread = threading.Thread(target=self._accept_loop, name="acoustic-ws", daemon=True)
        self._thread.start()
        return self

    def close(self):
        self._stop.set()
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                pass
        with self._lock:
            clients = list(self._clients)
            self._clients.clear()
        for conn in clients:
            try:
                conn.sendall(encode_ws_frame(b"", opcode=0x8))
            except OSError:
                pass
            try:
                conn.close()
            except OSError:
                pass
        if self._thread is not None:
            self._thread.join(timeout=2)

    def publish(self, message: dict, *, cache: bool = True):
        """Broadcast a JSON message to all connected WebSocket clients."""
        frame = encode_ws_frame(json.dumps(message, allow_nan=False).encode("utf-8"), opcode=0x1)
        with self._lock:
            if cache:
                self._latest = frame
            targets = list(self._clients.items())
        dead = []
        for conn, send_lock in targets:
            with send_lock:
                try:
                    conn.sendall(frame)
                except OSError:
                    dead.append(conn)
        if dead:
            self._drop_clients(dead)

    def _send_one(self, conn: socket.socket, send_lock: threading.Lock, message: dict):
        frame = encode_ws_frame(json.dumps(message, allow_nan=False).encode("utf-8"), opcode=0x1)
        with send_lock:
            conn.sendall(frame)

    def _drop_clients(self, conns):
        with self._lock:
            for conn in conns:
                self._clients.pop(conn, None)
        for conn in conns:
            try:
                conn.close()
            except OSError:
                pass

    def _accept_loop(self):
        while not self._stop.is_set():
            try:
                conn, _ = self._sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            threading.Thread(target=self._serve_client, args=(conn,), daemon=True).start()

    def _serve_client(self, conn: socket.socket):
        try:
            if not _ws_handshake(conn):
                conn.close()
                return
            conn.settimeout(1.0)
            send_lock = threading.Lock()
            with self._lock:
                self._clients[conn] = send_lock
                initial = self._latest
                on_connect = self._on_connect
            if on_connect is not None:
                try:
                    status = on_connect()
                    if isinstance(status, dict):
                        self._send_one(conn, send_lock, status)
                except Exception:
                    pass
            if initial is not None:
                with send_lock:
                    conn.sendall(initial)
            while not self._stop.is_set():
                try:
                    head = _recv_exact(conn, 2)
                except socket.timeout:
                    continue
                if len(head) < 2:
                    break
                opcode = head[0] & 0x0F
                masked = bool(head[1] & 0x80)
                length = head[1] & 0x7F
                if length == 126:
                    ext = _recv_exact(conn, 2)
                    if len(ext) < 2:
                        break
                    length = struct.unpack(">H", ext)[0]
                elif length == 127:
                    ext = _recv_exact(conn, 8)
                    if len(ext) < 8:
                        break
                    length = struct.unpack(">Q", ext)[0]
                if length > 65536:
                    break
                mask_key = _recv_exact(conn, 4) if masked else b""
                payload = _recv_exact(conn, length) if length else b""
                if masked and len(mask_key) == 4:
                    payload = bytes(b ^ mask_key[i % 4] for i, b in enumerate(payload))
                if opcode == 0x8:  # Close
                    with send_lock:
                        conn.sendall(encode_ws_frame(b"", opcode=0x8))
                    break
                if opcode == 0x9:  # Ping -> Pong
                    with send_lock:
                        conn.sendall(encode_ws_frame(payload, opcode=0xA))
                    continue
                if opcode == 0x1:  # Client JSON command
                    with self._lock:
                        handler = self._on_message
                    if handler is None:
                        continue
                    try:
                        req = json.loads(payload.decode("utf-8"))
                        if not isinstance(req, dict):
                            raise ValueError("command must be a JSON object")
                        reply = handler(req)
                    except Exception as exc:
                        reply = {"type": "error", "error": str(exc)}
                    if isinstance(reply, dict):
                        if reply.get("_broadcast"):
                            msg = {k: v for k, v in reply.items() if k != "_broadcast"}
                            self.publish(msg, cache=False)
                        else:
                            self._send_one(conn, send_lock, reply)
        except OSError:
            pass
        finally:
            self._drop_clients([conn])
