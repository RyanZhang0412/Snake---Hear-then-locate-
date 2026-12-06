"""Two-speaker detection sweep with the real C++ MultiSource code (xvf_core --multitest).

Two speech clips play at the same time on the real array geometry (src/config/array.json); we vary the angle between the
speakers, the loudness of the second one and the strength of one wall reflection per speaker, run the unmodified
C++ two-speaker stage, and count the fraction of overlap time in which each speaker has its own beam within 20 deg.

    Inputs : wavs/0.wav, wavs/1.wav  (test clips of the sherpa-onnx KWS model package, 16 kHz mono)
             XVF_CORE env var -> path of the built xvf_core binary (default: src/native/build/xvf_core)
    Output : sweep.json (one row per trial), progress on stdout
    Run    : python sweep.py      then  python plot_sweep.py   and   python diag.py
"""
import os, sys, json, subprocess, itertools, re, importlib.util, numpy as np
from pathlib import Path
HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1] / "src"; sys.path.insert(0, str(REPO))
from algorithms.localization.localize import Localizer, RATE
spec = importlib.util.spec_from_file_location("ms", REPO / "algorithms/native/multi_sim.py"); ms = importlib.util.module_from_spec(spec); spec.loader.exec_module(ms)
S = HERE; BIN = Path(os.environ.get("XVF_CORE", REPO / "algorithms/native/build/xvf_core")); RAW = HERE / "mix.raw"
pos = Localizer(REPO / "config" / "array.json").positions; OFF = .66; HOP = 1024
w0 = ms.read_wav(S / "wavs/0.wav"); w1 = ms.read_wav(S / "wavs/1.wav")
CLIPS = [w0[:6 * RATE], w1[:6 * RATE], w1[8 * RATE:14 * RATE]]          # 3 different 6 s utterances
def norm(x): return x / np.sqrt(np.mean(x ** 2))
def envelope(x, n):                                                      # per-hop activity (speech energy above 20% of median of voiced)
    e = np.array([np.mean(x[i:i + HOP] ** 2) for i in range(0, n - HOP + 1, HOP)])
    return e > .1 * np.median(e[e > 0])
def run(az_a, el_a, az_b, el_b, gain_b_db, refl, pair, seed):
    rng = np.random.default_rng(seed); n = int(6.5 * RATE)
    a = norm(CLIPS[pair[0]]); b = norm(CLIPS[pair[1]]) * 10 ** (gain_b_db / 20)
    a = np.r_[a, np.zeros(n)][:n]; b = np.r_[np.zeros(int(.3 * RATE)), b, np.zeros(n)][:n]
    mix = np.zeros((n, 8))
    for x, az, el in ((a, az_a, el_a), (b, az_b, el_b)):
        mix += ms.place(x, ms.unit(az, el), pos, OFF, n)
        if refl: mix += refl * ms.place(np.r_[np.zeros(128), x][:n], ms.unit(az + 150, el - 10), pos, OFF, n)
    mix += 10 ** (-30 / 20) * rng.standard_normal(mix.shape); mix *= .05 / np.abs(mix).max()
    (mix * 2 ** 31).astype("<i4").tofile(RAW)
    out = subprocess.run([str(BIN), "--multitest", str(RAW), "--offset", str(OFF), "--array", str(REPO / "config" / "array.json"), "--hop", str(HOP), "--beam-every", "1"],
                         capture_output=True, text=True).stdout
    beams = []
    for line in out.splitlines():
        m = re.match(r"t=\s*([\d.]+) beams=(.*)", line)
        if m: beams.append([(b["azimuth"], b["elevation"]) for b in json.loads(m.group(2)) if b["on"]])
    act = envelope(a, n) & envelope(b, n)                                 # hops where both actually speak
    ua, ub = ms.unit(az_a, el_a), ms.unit(az_b, el_b)
    ang = lambda x, u: np.degrees(np.arccos(np.clip(ms.unit(*x) @ u, -1, 1)))
    T = min(len(beams), len(act)); both = one = none = 0
    for t in range(T):
        if not act[t]: continue
        bm = beams[t]
        # one-to-one: each talker needs its own beam within 20 deg (a single beam cannot count for both)
        ha = any(ang(x, ua) <= 20 for x in bm); hb = any(ang(x, ub) <= 20 for x in bm)
        if ha and hb:
            ok = any(ang(bm[i], ua) <= 20 and ang(bm[j], ub) <= 20 for i in range(len(bm)) for j in range(len(bm)) if i != j)
            if not ok: ha, hb = True, False
        both += ha and hb; one += ha != hb; none += not (ha or hb)
    k = both + one + none
    return dict(both=both / k, one=one / k, none=none / k, hops=k)
rows = []
for sep, gain, refl, base in itertools.product([15, 25, 35, 45, 60, 90, 135, 180], [0, -6, -12], [.4, .8], [10, 130, 250]):
    pair = [(0, 1), (1, 2), (2, 0)][base // 120]
    r = run(base, 0, (base + sep) % 360, 0, gain, refl, pair, seed=sep + base)
    rows.append(dict(sep=sep, gain=gain, refl=refl, base=base, **r)); print(rows[-1], flush=True)
json.dump(rows, open(S / "sweep.json", "w"), indent=1)
