"""Two-speaker detection sweep with the real C++ two-speaker stage (xvf_core --multitest).

Two speech clips play at the same time on the real array geometry (src/config/array.json). We vary the angle
between the speakers, the loudness of the second one and the strength of one wall reflection per speaker, run
the unmodified C++ stage, and count the fraction of overlap time in which each speaker has its own beam within 20 deg.

    Inputs : wavs/0.wav, wavs/1.wav  (test clips of the sherpa-onnx KWS model package, 16 kHz mono)
             XVF_CORE env var = path of the built xvf_core (default: src/algorithms/native/build/xvf_core)
    Output : sweep.json, one row per trial
    Run    : python sweep.py, then python plot_sweep.py and python diag.py
"""
import itertools
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
SRC = HERE.parents[1] / "src"
sys.path.insert(0, str(SRC))
from algorithms.localization.localize import Localizer, RATE   # noqa: E402
from algorithms.native import multi_sim as sim  # noqa: E402

XVF_CORE = Path(os.environ.get("XVF_CORE", SRC / "algorithms/native/build/xvf_core"))
ARRAY = SRC / "config" / "array.json"
RAW = HERE / "mix.raw"
OFFSET = .66        # inter-board calibration offset, samples
HOP = 1024          # 64 ms analysis hop
MATCH_DEG = 20      # a speaker is detected when a beam is this close
POSITIONS = Localizer(ARRAY).positions


def load_clips():
    """Three different 6 s utterances."""
    w0, w1 = sim.read_wav(HERE / "wavs/0.wav"), sim.read_wav(HERE / "wavs/1.wav")
    return [w0[:6 * RATE], w1[:6 * RATE], w1[8 * RATE:14 * RATE]]


def active(x, n):
    """Per-hop speech activity of one clip."""
    e = np.array([np.mean(x[i:i + HOP] ** 2) for i in range(0, n - HOP + 1, HOP)])
    return e > .1 * np.median(e[e > 0])


def simulate(clips, az_a, az_b, gain_b_db, reflection, pair, seed):
    """Mix two talkers on the array, run xvf_core, return (beam directions per hop, hops where both speak)."""
    rng = np.random.default_rng(seed)
    n = int(6.5 * RATE)
    a = clips[pair[0]] / np.sqrt(np.mean(clips[pair[0]] ** 2))
    b = clips[pair[1]] / np.sqrt(np.mean(clips[pair[1]] ** 2)) * 10 ** (gain_b_db / 20)
    a = np.r_[a, np.zeros(n)][:n]
    b = np.r_[np.zeros(int(.3 * RATE)), b, np.zeros(n)][:n]          # second talker starts 0.3 s later
    mix = np.zeros((n, 8))
    for x, az in ((a, az_a), (b, az_b)):
        mix += sim.place(x, sim.unit(az, 0), POSITIONS, OFFSET, n)
        echo = np.r_[np.zeros(128), x][:n]                                # one wall reflection, 8 ms later
        mix += reflection * sim.place(echo, sim.unit(az + 150, -10), POSITIONS, OFFSET, n)
    mix += 10 ** (-30 / 20) * rng.standard_normal(mix.shape)
    mix *= .05 / np.abs(mix).max()
    (mix * 2 ** 31).astype("<i4").tofile(RAW)
    out = subprocess.run([str(XVF_CORE), "--multitest", str(RAW), "--offset", str(OFFSET), "--array", str(ARRAY),
                          "--hop", str(HOP), "--beam-every", "1"], capture_output=True, text=True).stdout
    beams = [[(b["azimuth"], b["elevation"]) for b in json.loads(m.group(1)) if b["on"]]
             for m in (re.match(r"t=\s*[\d.]+ beams=(.*)", line) for line in out.splitlines()) if m]
    return beams, active(a, n) & active(b, n)


def gap(a, b):
    """Absolute azimuth difference in degrees."""
    return abs((a - b + 180) % 360 - 180)


def angle(beam, az):
    """3D angle in degrees between a beam (azimuth, elevation) and a talker at azimuth az, elevation 0."""
    return np.degrees(np.arccos(np.clip(sim.unit(*beam) @ sim.unit(az, 0), -1, 1)))


def score(beams, both_active, az_a, az_b):
    """Fraction of overlap hops with both / one / no speaker detected; a beam can count for only one speaker."""
    counts = {"both": 0, "one": 0, "none": 0}
    for hop, bm in zip(both_active, beams):
        if not hop:
            continue
        hit_a = any(angle(x, az_a) <= MATCH_DEG for x in bm)
        hit_b = any(angle(x, az_b) <= MATCH_DEG for x in bm)
        own = any(angle(x, az_a) <= MATCH_DEG and angle(y, az_b) <= MATCH_DEG
                  for i, x in enumerate(bm) for j, y in enumerate(bm) if i != j)
        counts["both" if own else "one" if hit_a or hit_b else "none"] += 1
    total = sum(counts.values())
    return {k: v / total for k, v in counts.items()} | {"hops": total}


def main():
    clips = load_clips()
    rows = []
    for sep, gain, refl, base in itertools.product([15, 25, 35, 45, 60, 90, 135, 180], [0, -6, -12], [.4, .8],
                                                   [10, 130, 250]):
        pair = [(0, 1), (1, 2), (2, 0)][base // 120]
        az_b = (base + sep) % 360
        beams, both_active = simulate(clips, base, az_b, gain, refl, pair, seed=sep + base)
        rows.append(dict(sep=sep, gain=gain, refl=refl, base=base, **score(beams, both_active, base, az_b)))
        print(rows[-1], flush=True)
    json.dump(rows, open(HERE / "sweep.json", "w"), indent=1)


if __name__ == "__main__":
    main()
