"""Receive the existing XVF1/XVF2 UDP wire format and screen common windows."""
from collections import deque
import os
import queue
import re
import socket
import struct
import subprocess
import sys
import threading
import time
import zlib
from pathlib import Path

import numpy as np

from algorithms.localization.localize import SLOT_HOP, SLOT_WINDOW, unpack_window

HEADER = struct.Struct("<4sIQHHQI")
UDP_PORT = 54322
SPI_FRAME_BYTES = 1280
SPI_HEADER = struct.Struct("<4sHHI")


def packet_fields(packet):
    if len(packet) < HEADER.size:
        raise ValueError("short header")
    magic, sequence, start, count, size, delivered, overflows = HEADER.unpack_from(packet)
    compressed = bool(size & 0x8000)
    data = packet[HEADER.size:]
    if magic not in (b"XVF1", b"XVF2") or not 1 <= count <= 128 or len(data) != (size & 0x7fff):
        raise ValueError("invalid packet")
    if compressed:
        words, word, shift = [], 0, 0
        for byte in data:
            if shift == 28 and byte > 15:
                raise ValueError("invalid varint")
            word |= (byte & 127) << shift
            if byte & 128:
                shift += 7
            else:
                words.append((word >> 1) ^ -(word & 1))
                word, shift = 0, 0
        if shift or len(words) != count * 2:
            raise ValueError("wrong number of words")
        block = np.array(words, dtype="<i4")
    else:
        if len(data) != count * 8:
            raise ValueError("wrong packet size")
        block = np.frombuffer(data, dtype="<i4")
    return int(magic == b"XVF2"), (start, count, sequence, delivered, overflows, block.reshape(count, 2))


def datagram_records(data):
    if not data.startswith(b"X16B"):
        return [packet_fields(data)]
    records = []
    pos = 4
    while pos < len(data):
        if len(records) == 3 or len(data) - pos < HEADER.size + 2:
            raise ValueError("invalid compact header")
        magic, seq, start, count, size, delivered, overflow = HEADER.unpack_from(data, pos)
        pos += HEADER.size
        first, shift = data[pos:pos + 2]
        if magic not in (b"XVF1", b"XVF2") or not 3 <= count <= 128 or first > 2 or shift > 16:
            raise ValueError("invalid compact format")
        extra = (count + 2 - first) // 3
        if size != 2 + 2 * (count + extra) or pos + size > len(data):
            raise ValueError("invalid compact payload")
        values = np.frombuffer(data, dtype="<i2", count=count + extra, offset=pos + 2).astype(np.int32)
        values <<= shift
        idx = np.arange(count)
        left = idx + (idx + 2 - first) // 3
        marked = idx % 3 != first
        block = np.ones((count, 2), dtype=np.int32)
        block[:, 0] = (values[left] & -2) | marked
        block[first::3, 1] = values[left[first::3] + 1] & -2
        records.append((int(magic == b"XVF2"), (start, count, seq, delivered, overflow, block)))
        pos += size
    if not records:
        raise ValueError("empty compact datagram")
    return records


class CommonWindows:
    def __init__(self):
        self.pending = [{}, {}]
        self.chunks = deque()
        self.total = 0
        self.previous = None
        self.gaps = 0
        self.format_skips = 0

    def add(self, board, packet):
        start, count, _, _, _, _ = packet
        if self.previous and start < self.previous[0] + self.previous[1]:
            return None, False
        other = self.pending[1 - board].pop(start, None)
        if other is None:
            pending = self.pending[board]
            pending[start] = packet
            if len(pending) > 96:
                pending.pop(next(iter(pending)))
            return None, False
        if other[1] != count or abs(other[3] - packet[3]) > 2400:
            return None, False
        packets = (packet, other) if board == 0 else (other, packet)
        sequences = tuple(p[2] for p in packets)
        overflows = tuple(p[4] for p in packets)
        overflow = bool(self.previous and overflows != self.previous[3])
        if self.previous:
            old_start, old_count, old_seq, _ = self.previous
            if (start != old_start + old_count or overflow
                    or sequences != tuple((i + 1) & 0xffffffff for i in old_seq)):
                self.gaps += 1
                self.chunks.clear()
                self.total = 0
        self.previous = start, count, sequences, overflows
        self.chunks.append(np.column_stack((packets[0][-1], packets[1][-1])))
        self.total += count
        if self.total < SLOT_WINDOW:
            return None, overflow
        origin = (start + count - self.total) // 3
        window = np.concatenate(self.chunks)[:SLOT_WINDOW]
        remaining = SLOT_HOP
        while len(self.chunks[0]) <= remaining:
            remaining -= len(self.chunks.popleft())
        if remaining:
            self.chunks[0] = self.chunks[0][remaining:]
        self.total -= SLOT_HOP
        a, b = unpack_window(window[:, :2]), unpack_window(window[:, 2:])
        if a is None or b is None:
            self.format_skips += 1
            return None, overflow
        return (np.column_stack((a[0], b[0])), (b[1] - a[1]) / 3, origin), overflow


def linux_wifi_credentials():
    """Read the active NetworkManager Wi-Fi SSID and PSK on Linux."""
    try:
        active = subprocess.run(
            ["nmcli", "-t", "-f", "ACTIVE,TYPE,NAME", "connection", "show", "--active"],
            check=True, capture_output=True, text=True, timeout=5,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise RuntimeError("Could not read the current Wi-Fi with nmcli") from exc
    connection = None
    for line in active.stdout.splitlines():
        parts = line.split(":", 2)
        if len(parts) == 3 and parts[0] == "yes" and parts[1] == "802-11-wireless" and parts[2]:
            connection = parts[2]
            break
    if not connection:
        raise RuntimeError("Linux is not connected to Wi-Fi")
    try:
        details = subprocess.run(
            ["nmcli", "-s", "-g", "802-11-wireless.ssid,802-11-wireless-security.psk",
             "connection", "show", connection],
            check=True, capture_output=True, text=True, timeout=5,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise RuntimeError("Could not read the current Wi-Fi credentials") from exc
    lines = details.stdout.splitlines()
    ssid = lines[0].strip() if lines else ""
    key = lines[1] if len(lines) > 1 else ""
    if not ssid:
        raise RuntimeError("Linux is not connected to a valid Wi-Fi SSID")
    return ssid, key


def wifi_credentials(ssid=None, password=None):
    """Resolve Wi-Fi credentials from CLI/env overrides or the host OS."""
    explicit_ssid = ssid if ssid else os.environ.get("XVF_WIFI_SSID")
    if explicit_ssid:
        key = password if password is not None else os.environ.get("XVF_WIFI_PASSWORD", "")
        return explicit_ssid, key
    if sys.platform == "win32":
        from hardware.transport.windows_wifi import connected_credentials
        return connected_credentials()
    if sys.platform.startswith("linux"):
        try:
            return linux_wifi_credentials()
        except RuntimeError as exc:
            raise RuntimeError(
                "No active Linux Wi-Fi connection found. Pass --wifi-ssid / --wifi-password or set "
                "XVF_WIFI_SSID / XVF_WIFI_PASSWORD (2.4 GHz)."
            ) from exc
    raise RuntimeError("Provide a 2.4 GHz Wi-Fi network via --wifi-ssid / --wifi-password.")


def prepare_esp(port, status, cancelled, wifi_ssid=None, wifi_password=None):
    """Run the same serial/Wi-Fi startup used in the captures across Windows and Linux."""
    import serial
    from serial.tools import list_ports

    if port is None:
        ports = [p.device for p in list_ports.comports() if (p.vid, p.pid) == (0x1a86, 0x7523)]
        if len(ports) != 1:
            hint = "--serial COM14" if sys.platform == "win32" else "--serial /dev/ttyUSB0"
            raise RuntimeError(f"Connect the ESP32 by USB or specify its port with {hint}.")
        port = ports[0]
    status("Checking the ESP32 and both microphone boards")
    link = serial.Serial(port=None, baudrate=115200, timeout=.1)
    link.port, link.dtr, link.rts = port, False, False
    link.open()

    def command(line, seconds):
        link.write(("\n" + line + "\n").encode())
        end = time.monotonic() + seconds
        data = bytearray()
        while time.monotonic() < end and not cancelled.is_set():
            data.extend(link.read(4096))
        if cancelled.is_set():
            raise InterruptedError()
        return data.decode(errors="replace")

    try:
        link.rts = True
        time.sleep(.15)
        link.rts = False
        if cancelled.wait(2):
            raise InterruptedError()
        link.reset_input_buffer()
        diagnostic = command("DIAG", 1.3)
        if any(x not in diagnostic for x in ("Board 0 firmware 1.0.9", "Board 1 firmware 3.2.1")):
            raise RuntimeError("The ESP32 could not verify both firmware versions. Check USB and the A/B wiring.")
        control = command("CONTROL", 2)
        if not all(f"CONTROL board {i} result: ESP_OK" in control for i in range(2)):
            raise RuntimeError("Microphone routing failed.")
        status("Connecting to Wi-Fi")
        ssid, key = wifi_credentials(wifi_ssid, wifi_password)
        try:
            encoded_key = key.encode().hex() if key else "-"
            wifi = command("WIFI " + ssid.encode().hex() + " " + encoded_key, 12)
        finally:
            del ssid, key
        match = re.search(r"Station IP: ([0-9.]+)", wifi)
        if match is None:
            raise RuntimeError("The ESP32 could not join the target Wi-Fi network. Check the SSID/password and ensure it is 2.4 GHz.")
        start = command("START", 1.5)
        state = command("STATUS", .5)
        counts = [int(v) for v in re.findall(r"Board [01] frames=(\d+)", state)]
        if "START result: ESP_OK" not in start or len(counts) != 2 or min(counts) < 10000:
            raise RuntimeError("I²S frames stopped. Check BCLK and LRCK.")
        return link, match[1]
    except BaseException:
        link.close()
        raise


def receive(host, cancelled, on_window, on_status, on_overflow, requested_format):
    address = (socket.gethostbyname(host), UDP_PORT)
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 2 * 1024 * 1024)
        sock.settimeout(.5)
        sock.sendto(b"HELLO", address)
        sock.sendto(b"CAPS", address)
        capable = False
        last_caps = time.monotonic()
        requested = active = "original"
        wire_bytes = datagrams = received = missing = 0
        prev_seq = [None, None]
        last_rate = time.monotonic()
        rate_bytes = 0
        mbps = None
        windows = CommonWindows()
        last_packet = [0., 0.]
        last_counters = 0.
        last_hello = time.monotonic()
        try:
            while not cancelled.is_set():
                try:
                    data, peer = sock.recvfrom(2048)
                except socket.timeout:
                    data, peer = b"", None
                now = time.monotonic()
                if not capable and now - last_caps >= 3:
                    sock.sendto(b"CAPS", address)
                    last_caps = now
                target = requested_format() if capable else "original"
                retry = (now - min(last_packet) > 1.5 or target != active) and now - last_hello > 1
                if requested != target or retry:
                    sock.sendto(b"HELLO16" if target == "pcm16" else b"HELLO", address)
                    requested = target
                    last_hello = now
                if peer == address and data == b"CAPS PCM16":
                    capable = True
                elif peer == address:
                    try:
                        records = datagram_records(data)
                    except ValueError:
                        continue
                    active = "pcm16" if data.startswith(b"X16B") else "original"
                    wire_bytes += len(data) + 28  # UDP and IPv4 headers
                    datagrams += 1
                    for board, packet in records:
                        seq = packet[2]
                        prior = prev_seq[board]
                        delta = 1 if prior is None else (seq - prior) & 0xffffffff
                        if 0 < delta < 0x80000000:
                            missing += delta - 1
                            received += 1
                            prev_seq[board] = seq
                        last_packet[board] = now
                        result, overflow = windows.add(board, packet)
                        if overflow:
                            on_overflow()
                        if result is not None:
                            on_window(result)
                if now - last_rate >= 2:
                    mbps = round((wire_bytes - rate_bytes) * 8e-6 / (now - last_rate), 3)
                    last_rate, rate_bytes = now, wire_bytes
                if now - last_counters > .25:
                    on_status([now - instant < 1.5 for instant in last_packet],
                              windows.gaps, windows.format_skips, dict(
                                  format_available=capable, format_active=active, wifi_mbps=mbps,
                                  wifi_bytes=wire_bytes, wifi_datagrams=datagrams,
                                  wifi_records=received, wifi_missing=missing))
                    last_counters = now
        finally:
            sock.sendto(b"STOP", address)


def parse_spi_frame(frame):
    """Validate a fixed 1280-byte XS01 SPI frame and return (spi_seq, payload)."""
    view = memoryview(frame)
    if len(view) != SPI_FRAME_BYTES:
        raise ValueError("wrong SPI frame size")
    magic, payload_len, spi_seq, expected_crc = SPI_HEADER.unpack_from(view, 0)
    if magic != b"XS01" or not 1 <= payload_len <= SPI_FRAME_BYTES - SPI_HEADER.size:
        raise ValueError("invalid SPI frame header")
    payload = view[SPI_HEADER.size:SPI_HEADER.size + payload_len]
    actual_crc = zlib.crc32(payload, zlib.crc32(view[:8])) & 0xffffffff
    if actual_crc != expected_crc:
        raise ValueError("SPI frame CRC mismatch")
    return spi_seq, bytes(payload)


def _open_esp_serial(port):
    import serial
    from serial.tools import list_ports

    if port is None:
        ports = [p.device for p in list_ports.comports() if (p.vid, p.pid) == (0x1a86, 0x7523)]
        if len(ports) != 1:
            hint = "--serial COM14" if sys.platform == "win32" else "--serial /dev/ttyUSB0"
            raise RuntimeError(f"Connect the ESP32 by USB or specify its port with {hint}.")
        port = ports[0]
    link = serial.Serial(port=None, baudrate=115200, timeout=.1)
    link.port, link.dtr, link.rts = port, False, False
    link.open()
    return link


def prepare_esp_spi(port, status, cancelled, compact=True):
    """Initialize both XVF3800 boards and enable SPI Slave audio without Wi-Fi."""
    status("Checking the ESP32 and both microphone boards")
    link = _open_esp_serial(port)

    def command(line, seconds):
        link.write(("\n" + line + "\n").encode())
        end = time.monotonic() + seconds
        data = bytearray()
        while time.monotonic() < end and not cancelled.is_set():
            data.extend(link.read(4096))
        if cancelled.is_set():
            raise InterruptedError()
        return data.decode(errors="replace")

    try:
        link.rts = True
        time.sleep(.15)
        link.rts = False
        if cancelled.wait(2):
            raise InterruptedError()
        link.reset_input_buffer()
        diagnostic = command("DIAG", 1.3)
        if any(x not in diagnostic for x in ("Board 0 firmware 1.0.9", "Board 1 firmware 3.2.1")):
            raise RuntimeError("The ESP32 could not verify both firmware versions. Check USB and the A/B wiring.")
        control = command("CONTROL", 2)
        if not all(f"CONTROL board {i} result: ESP_OK" in control for i in range(2)):
            raise RuntimeError("Microphone routing failed.")
        start = command("START", 1.5)
        state = command("STATUS", .5)
        counts = [int(v) for v in re.findall(r"Board [01] frames=(\d+)", state)]
        if "START result: ESP_OK" not in start or len(counts) != 2 or min(counts) < 10000:
            raise RuntimeError("I²S frames stopped. Check BCLK and LRCK.")
        return link
    except BaseException:
        link.close()
        raise


def receive_spi(link, cancelled, on_window, on_status, on_overflow, requested_format,
                device="/dev/spidev0.0", speed_hz=8_000_000,
                handshake_chip="/dev/gpiochip0", handshake_line=105, on_arrival=None):
    """Receive XVF1/XVF2/X16B audio packets from ESP32 over Linux spidev + GPIO handshake."""
    import gpiod
    import spidev

    match = re.fullmatch(r"/dev/spidev(\d+)\.(\d+)", str(device))
    if match is None:
        raise ValueError(f"Invalid spidev device path: {device}")
    bus, cs = int(match[1]), int(match[2])

    spi = spidev.SpiDev()
    spi.open(bus, cs)
    spi.max_speed_hz = int(speed_hz)
    spi.mode = 0
    spi.bits_per_word = 8

    chip = gpiod.Chip(handshake_chip)
    line = chip.get_line(int(handshake_line))
    line.request(consumer="xvf-spi", type=gpiod.LINE_REQ_EV_RISING_EDGE)

    requested = requested_format()
    active = requested
    wire_bytes = frames = received = missing = crc_errors = queue_drops = 0
    prev_seq = [None, None]
    last_rate = time.monotonic()
    rate_bytes = 0
    mbps = None
    windows = CommonWindows()
    last_packet = [0., 0.]
    last_counters = 0.
    raw_queue = queue.Queue(maxsize=1024)
    reader_error = []

    def spi_reader():
        nonlocal queue_drops
        try:
            while not cancelled.is_set():
                if line.get_value() != 1:
                    if line.event_wait(sec=0, nsec=50_000_000):
                        line.event_read()
                    else:
                        continue
                else:
                    # Drain any stale edge event before clocking out the frame.
                    while line.event_wait(sec=0, nsec=0):
                        line.event_read()
                if line.get_value() != 1:
                    continue
                raw = bytes(spi.readbytes(SPI_FRAME_BYTES))
                try:
                    raw_queue.put_nowait((time.monotonic(), raw))
                except queue.Full:
                    queue_drops += 1
        except Exception as exc:
            reader_error.append(exc)

    reader = threading.Thread(target=spi_reader, name="spi-reader", daemon=True)
    reader.start()
    init_mode = 16 if requested == "pcm16" else 32
    link.write(f"\nSPIAUDIO {init_mode}\n".encode())
    try:
        while not cancelled.is_set():
            if reader_error:
                raise reader_error[0]
            target = requested_format()
            if target != requested:
                mode = 16 if target == "pcm16" else 32
                link.write(f"\nSPIAUDIO {mode}\n".encode())
                requested = target
            try:
                now, raw = raw_queue.get(timeout=0.1)
            except queue.Empty:
                now, raw = time.monotonic(), None
            if raw is not None:
                try:
                    _, payload = parse_spi_frame(raw)
                    records = datagram_records(payload)
                except ValueError:
                    crc_errors += 1
                else:
                    active = "pcm16" if payload.startswith(b"X16B") else "original"
                    wire_bytes += SPI_FRAME_BYTES
                    frames += 1
                    for board, packet in records:
                        seq = packet[2]
                        prior = prev_seq[board]
                        delta = 1 if prior is None else (seq - prior) & 0xffffffff
                        if 0 < delta < 0x80000000:
                            missing += delta - 1
                            received += 1
                            prev_seq[board] = seq
                        last_packet[board] = now
                        result, overflow = windows.add(board, packet)
                        if overflow:
                            on_overflow()
                        if result is not None:
                            if on_arrival is not None:
                                on_arrival(now)    # SPI read time of the packet that completed the window
                            on_window(result)
            if now - last_rate >= 2:
                mbps = round((wire_bytes - rate_bytes) * 8e-6 / (now - last_rate), 3)
                last_rate, rate_bytes = now, wire_bytes
            if now - last_counters > .25:
                on_status([now - instant < 1.5 for instant in last_packet],
                          windows.gaps, windows.format_skips, dict(
                              transport="spi", format_available=True, format_active=active,
                              wifi_mbps=mbps, wifi_bytes=wire_bytes, wifi_datagrams=frames,
                              wifi_records=received, wifi_missing=missing,
                              spi_crc_errors=crc_errors, spi_queue_drops=queue_drops,
                              spi_speed_hz=int(speed_hz)))
                last_counters = now
    finally:
        reader.join(timeout=1)
        try:
            line.release()
        finally:
            chip.close()
            spi.close()
