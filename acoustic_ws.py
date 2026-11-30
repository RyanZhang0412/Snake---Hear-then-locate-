"""Stdlib-only WebSocket broadcast server and acoustic telemetry frame builder.

Provides real-time acoustic primitives (3D direction, loudness, SRP-PHAT
candidates, and optional player/event tags) compatible with snake3d/AUDIO_API.md.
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
                         event=None, speed=None, timestamp=None):
    """Build a JSON-serializable acoustic telemetry packet from Engine state."""
    level_dbfs = state.get("level_dbfs")
    noise_floor = state.get("noise_floor_dbfs")
    level = normalize_level(level_dbfs, noise_floor)
    frame = {
        "timestamp": round(time.time() if timestamp is None else float(timestamp), 3),
        "source": state.get("source"),
        "calibrated": state.get("calibration") == "calibrated",
        "level": level,
        "level_dbfs": level_dbfs,
        "noise_floor_dbfs": round(float(noise_floor), 1) if noise_floor is not None else None,
        "rms": round(10 ** (level_dbfs / 20.), 6) if level_dbfs is not None else None,
        "candidates": format_candidates(state.get("candidates") if candidates is None else candidates),
    }
    if direction is None and state.get("source") == "tracking":
        direction = {
            "azimuth": state.get("azimuth"),
            "elevation": state.get("elevation"),
            "score": state.get("score"),
        }
    if direction is not None:
        az = direction.get("azimuth", direction.get("azimuth_cw_deg"))
        el = direction.get("elevation", direction.get("elevation_deg"))
        score = direction.get("score")
        if az is not None and math.isfinite(az):
            frame["azimuth_cw_deg"] = round(float(az) % 360., 1)
            frame["elevation_deg"] = round(float(0. if el is None else el), 1)
            frame["dir"] = direction_vector_cw(frame["azimuth_cw_deg"], frame["elevation_deg"])
        elif el is not None and math.isfinite(el):
            frame["elevation_deg"] = round(float(el), 1)
            frame["dir"] = direction_vector_cw(None, frame["elevation_deg"])
        if score is not None and math.isfinite(score):
            frame["score"] = round(float(score), 3)
    if speed is not None and math.isfinite(speed):
        frame["speed"] = round(float(speed), 3)
    if player is not None:
        frame["player"] = player
    if event is not None:
        frame["event"] = event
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
    """Multi-client RFC 6455 WebSocket server pushing JSON acoustic frames."""

    def __init__(self, host="127.0.0.1", port=8765):
        self.host = host
        self._requested_port = port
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

    def publish(self, message: dict):
        """Broadcast a JSON message to all connected WebSocket clients."""
        frame = encode_ws_frame(json.dumps(message, allow_nan=False).encode("utf-8"), opcode=0x1)
        with self._lock:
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
        except OSError:
            pass
        finally:
            self._drop_clients([conn])
