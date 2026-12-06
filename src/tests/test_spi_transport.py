"""Tests for the SPI frame format (header, CRC) parsed in stream.py."""
import struct
import unittest
import zlib

from hardware.transport import stream
def make_spi_frame(payload, seq=7):
    prefix = struct.pack("<4sHH", b"XS01", len(payload), seq)
    crc = zlib.crc32(payload, zlib.crc32(prefix)) & 0xffffffff
    frame = prefix + struct.pack("<I", crc) + payload
    return frame + b"\x00" * (stream.SPI_FRAME_BYTES - len(frame))


class SpiTransportTests(unittest.TestCase):
    def test_valid_spi_frame_round_trips_payload(self):
        payload = b"SPITEST_OK_12345"
        seq, out = stream.parse_spi_frame(make_spi_frame(payload, seq=42))
        self.assertEqual(seq, 42)
        self.assertEqual(out, payload)

    def test_corrupted_byte_fails_crc(self):
        frame = bytearray(make_spi_frame(b"SPITEST_OK_12345", seq=1))
        frame[15] ^= 0x01
        with self.assertRaises(ValueError):
            stream.parse_spi_frame(frame)

    def test_invalid_magic_or_size_rejected(self):
        with self.assertRaises(ValueError):
            stream.parse_spi_frame(b"short")
        frame = bytearray(make_spi_frame(b"abc"))
        frame[0:4] = b"BAD!"
        with self.assertRaises(ValueError):
            stream.parse_spi_frame(frame)
