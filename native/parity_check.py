#!/usr/bin/env python3
"""Check that native/xvf_core computes the same GCC-PHAT + SRP result as localize.py.

  python3 native/parity_check.py [path/to/xvf_core]

Synthesizes 8-channel windows from known 3D directions (fractional delays from array.json), runs both
implementations and prints the angles side by side. Exits non-zero on a mismatch.
"""
import json, subprocess, sys, tempfile
from pathlib import Path
import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from localize import Localizer, RATE, WINDOW

binary = sys.argv[1] if len(sys.argv) > 1 else str(ROOT / "native/build/xvf_core")
loc = Localizer(ROOT / "array.json")
rng = np.random.default_rng(7)
bad = 0
for az, el in [(30, 15), (135, -20), (250, 40), (330, 5), (90, 0)]:
    a, e = np.deg2rad(az), np.deg2rad(el)
    u = np.array([np.cos(e) * np.cos(a), np.cos(e) * np.sin(a), np.sin(e)])
    n = WINDOW + 256
    src = np.fft.rfft(rng.standard_normal(n))
    freqs = np.fft.rfftfreq(n, 1 / RATE)
    audio = np.empty((WINDOW, 8))
    for ch in range(8):
        delay = -(loc.positions[ch] @ u) * RATE / 343.          # a source along u reaches mics with larger p.u first
        audio[:, ch] = np.fft.irfft(src * np.exp(-2j * np.pi * freqs * delay / RATE), n)[128:128 + WINDOW]
    audio = (audio / np.abs(audio).max() * 2e8 + rng.standard_normal(audio.shape) * 2e6).astype(np.int32) & -2
    corr, levels, _ = loc.measure(audio)
    py_u, py_c = loc.direction(corr, 0., None), loc.direction(corr, 0., 0.)
    with tempfile.NamedTemporaryFile(suffix=".bin") as f:
        f.write(audio.astype("<i4").tobytes()); f.flush()
        out = json.loads(subprocess.run([binary, "--selftest", f.name, "--array", str(ROOT / "array.json"), "--offset", "0"],
                                        capture_output=True, text=True, check=True).stdout)
    c_u, c_c = out["uncal"], out["cal"]
    same = (py_u["azimuth"] == c_u["azimuth"] and py_c["azimuth"] == c_c["azimuth"] and py_c["elevation"] == c_c["elevation"]
            and abs(py_c["score"] - c_c["score"]) < 2e-3 and np.allclose(levels, out["levels"], atol=1e-3))
    bad += not same
    print(f"true az {az:3d} el {el:3d} | python az {py_c['azimuth']} el {py_c['elevation']} score {py_c['score']} | "
          f"c++ az {c_c['azimuth']} el {c_c['elevation']} score {c_c['score']} | {'same' if same else 'DIFFERENT'} "
          f"| c++ measure {out['measure_ms']} ms, direction {out['direction_ms']} ms")
sys.exit(1 if bad else 0)
