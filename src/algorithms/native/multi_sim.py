"""Simulate two talkers at once on the array, for xvf_core --multitest.

Each mono wav is placed at its own direction with the array geometry (fractional delays in the frequency domain),
plus one wall reflection per talker and some diffuse noise; the lower board gets the same extra delay the live
calibration offset describes. Writes raw little-endian int32, 8 interleaved channels.

    python native/multi_sim.py a.wav 45,10 b.wav 200,0 --start-b 0.5 --offset 0.66 -o /tmp/mix.raw
"""
import argparse
import sys
import wave
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from algorithms.localization.localize import Localizer  # noqa: E402

RATE = 16000


def read_wav(path):
    with wave.open(str(path)) as w:
        assert w.getframerate() == RATE and w.getsampwidth() == 2
        x = np.frombuffer(w.readframes(w.getnframes()), np.int16).astype(float)
        return x.reshape(-1, w.getnchannels()).mean(axis=1) / 32768


def unit(az, el):
    az, el = np.deg2rad([az, el])
    return np.array([np.cos(el) * np.cos(az), np.cos(el) * np.sin(az), np.sin(el)])


def place(signal, u, positions, offset, n):
    """8-channel signal of a plane wave from direction u (towards the source)."""
    size = 1 << int(np.ceil(np.log2(n + 512)))
    spec = np.fft.rfft(signal, size)
    w = 2 * np.pi * np.fft.rfftfreq(size)                    # rad / sample
    out = np.empty((n, 8))
    for c in range(8):
        tau = -positions[c] @ u * RATE / 343. + (offset if c >= 4 else 0.)
        out[:, c] = np.fft.irfft(spec * np.exp(-1j * w * tau), size)[:n]
    return out


def main():
    p = argparse.ArgumentParser()
    p.add_argument("wav_a"); p.add_argument("dir_a")
    p.add_argument("wav_b"); p.add_argument("dir_b")
    p.add_argument("--start-b", type=float, default=0.)
    p.add_argument("--gain-b-db", type=float, default=0.)
    p.add_argument("--seconds", type=float, default=7.)
    p.add_argument("--offset", type=float, default=0.)
    p.add_argument("--reflection", type=float, default=.4, help="gain of one wall reflection per talker")
    p.add_argument("--noise-db", type=float, default=-30.)
    p.add_argument("--extra", action="append", default=[], metavar="WAV:AZ,EL:START",
                   help="another talker, e.g. c.wav:300,0:1.0 (repeatable)")
    p.add_argument("-o", "--out", default="/tmp/mix.raw")
    a = p.parse_args()
    positions = Localizer(Path(__file__).resolve().parents[2] / "config" / "array.json").positions
    n = int(a.seconds * RATE)
    rng = np.random.default_rng(0)
    mix = np.zeros((n, 8))
    talkers = [(a.wav_a, a.dir_a, 0., 0.), (a.wav_b, a.dir_b, a.start_b, a.gain_b_db)]
    for item in a.extra:
        path, spec, start = item.split(":")
        talkers.append((path, spec, float(start), 0.))
    for path, spec, start, gain in talkers:
        az, el = map(float, spec.split(","))
        x = read_wav(path)
        if not np.any(x):          # a silent placeholder talker (e.g. to test one voice in noise)
            continue
        x = x / np.sqrt(np.mean(x ** 2)) * 10 ** (gain / 20)
        x = np.r_[np.zeros(int(start * RATE)), x][:n]
        mix += place(x, unit(az, el), positions, a.offset, n)
        if a.reflection > 0:   # a wall behind-ish the talker, ~2.7 m longer path
            delay = int(.008 * RATE)
            mix += a.reflection * place(np.r_[np.zeros(delay), x][:n], unit(az + 150, el - 10), positions, a.offset, n)
    mix += 10 ** (a.noise_db / 20) * rng.standard_normal(mix.shape)
    mix *= .05 / np.max(np.abs(mix))
    (mix * 2 ** 31).astype("<i4").tofile(a.out)
    print(f"wrote {a.out}: {n / RATE:.1f} s, talkers at " + ", ".join(t[1] for t in talkers))


if __name__ == "__main__":
    main()
