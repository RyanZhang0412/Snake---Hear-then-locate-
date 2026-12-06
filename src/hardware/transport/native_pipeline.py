"""Run the C++ capture/localization chain (native/xvf_core) and relay its output into the Python engine.

The engine owns the HTTP/WebSocket side either way. When the pipeline is "cpp", the Python capture thread is
stopped (it frees the serial port, SPI device and handshake GPIO), xvf_core is started, and every JSON datagram
it sends to 127.0.0.1:<port> is handed to the engine's callback. See native/README.md for the message list.
"""
import json
import socket
import subprocess
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]          # src/
BINARY = ROOT / "algorithms" / "native" / "build" / "xvf_core"
KEYWORD_MODEL = ROOT / "models" / "sherpa-onnx-kws-zipformer-gigaspeech-3.3M-2024-01-01"
KEYWORDS = ROOT / "config" / "snake_keywords.txt"


def spotter_words(config=ROOT / "config" / "multiplayer_config.json"):
    """solo uses "snake"; the Duel roster keywords (multiplayer_config.json) ride on the same recognizer."""
    words = ["snake"]
    try:
        players = json.loads(Path(config).read_text())["competitive"]["players"]
        words += [p["keyword"].lower() for p in players if p.get("keyword")]
    except (OSError, ValueError, KeyError, TypeError):
        words += ["rocket", "banana", "tiger"]
    return list(dict.fromkeys(words))


VOSK_MODEL = ROOT / "models" / "vosk-model-small-en-us-0.15"


def native_available():
    return BINARY.is_file()


class NativeRunner:
    def __init__(self, on_message, *, serial=None, spi_device="/dev/spidev0.0", spi_speed=8_000_000,
                 gpiochip="/dev/gpiochip0", handshake_line=105, array=None, offset=None, denoise=True, hop=1024):
        self.on_message = on_message
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 1 << 20)
        self.sock.bind(("127.0.0.1", 0))
        self.sock.settimeout(.2)
        port = self.sock.getsockname()[1]
        args = [str(BINARY), "--udp", str(port), "--spi-device", spi_device, "--speed", str(int(spi_speed)),
                "--gpiochip", gpiochip, "--line", str(int(handshake_line)), "--hop", str(int(hop)),
                "--array", str(array or ROOT / "config" / "array.json")]
        if serial:
            args += ["--serial", serial]
        if offset is not None:
            args += ["--offset", f"{offset:.6f}"]
        if not denoise:
            args.append("--no-denoise")
        # keyword engine: Vosk partial results by default (fastest measured), sherpa-onnx spotter as the fallback
        if VOSK_MODEL.is_dir():
            args += ["--kws-engine", "vosk", "--vosk-model", str(VOSK_MODEL), "--words", ",".join(spotter_words())]
        elif KEYWORD_MODEL.is_dir() and KEYWORDS.is_file():
            args += ["--kws-engine", "sherpa", "--kws-model", str(KEYWORD_MODEL), "--keywords", str(KEYWORDS)]
        self.closed = threading.Event()
        self.process = subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=None,
                                        text=True, bufsize=1)
        self.thread = threading.Thread(target=self._relay, name="native-relay", daemon=True)
        self.thread.start()

    def _relay(self):
        while not self.closed.is_set():
            try:
                data, _ = self.sock.recvfrom(65536)
            except socket.timeout:
                if self.closed.is_set():          # closed on purpose (switch / restart): not a crash, no fallback
                    return
                if self.process.poll() is not None:
                    self.on_message({"t": "exit", "code": self.process.returncode}, time.monotonic())
                    return
                continue
            except OSError:
                return
            try:
                message = json.loads(data)
            except ValueError:
                continue
            self.on_message(message, time.monotonic())

    def command(self, line):
        try:
            if self.process.poll() is None:
                self.process.stdin.write(line + "\n")
                self.process.stdin.flush()
        except (OSError, ValueError):
            pass

    def close(self, timeout=4.):
        self.closed.set()
        self.command("quit")
        try:
            self.process.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait(timeout=2)
        try:
            self.sock.close()
        except OSError:
            pass
        self.thread.join(timeout=1)
