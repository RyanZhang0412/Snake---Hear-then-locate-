"""Single-speaker 3D localization accuracy in simulated noisy rooms.

One talker (real speech clips) at a known 3D direction on the real array geometry (src/config/array.json), plus one
wall reflection (0.4 gain, 8 ms later, as in multi_sim.py) and one of three kinds of noise:
  sensor   : independent white noise on every microphone (electronics floor)
  diffuse  : 32 pink-noise sources from random directions (HVAC / room ambience, spatially diffuse)
  point    : one pink-noise source at a fixed direction (a fan or loudspeaker), az 300 el 10
The noise level is set as SNR in the localizer band (450-3800 Hz), speech power measured while the talker is active.
The localizer is algorithms/localization/localize.py (identical to the C++ xvf_core, see native/parity_check.py),
calibrated 3D mode, with the room noise profile learned from 1 s of noise only, like the live system.
Every 256 ms window while the talker speaks is scored: a window with no direction (score below the floor) is a miss.

    Inputs : ../two_speaker_eval/wavs/0.wav and 1.wav (sherpa-onnx KWS test clips, 16 kHz)
    Output : results.json, fig_single_speaker_noise.png
    Run    : python sim_noise.py
All numbers are SIMULATION on the real array geometry, not live measurements.
"""
import json
import sys
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
SRC = HERE.parents[1] / "src"
sys.path.insert(0, str(SRC))
from algorithms.localization.localize import Localizer, RATE, WINDOW, HOP   # noqa: E402
from algorithms.native.multi_sim import place, read_wav, unit             # noqa: E402

LOC = Localizer(SRC / "config" / "array.json")
POS = LOC.positions
SNRS = [30, 20, 10, 5, 0, -5]
NOISES = ["sensor", "diffuse", "point"]
DIRS = [(az, el) for el in (-20, 0, 20, 40) for az in range(0, 360, 45)]      # 32 directions
LEAD = RATE                                                                   # 1 s of noise only
SECONDS = 6
N = LEAD + SECONDS * RATE
BAND = (450, 3800)
SCALE = 2e7                                                                   # int32 counts, live-like level


def band_power(x):
    f = np.fft.rfftfreq(len(x), 1 / RATE)
    s = np.abs(np.fft.rfft(x, axis=0)) ** 2
    return s[(f >= BAND[0]) & (f <= BAND[1])].sum(axis=0).mean() / len(x)


def pink(n, rng):
    f = np.fft.rfftfreq(n, 1 / RATE)
    s = (rng.standard_normal(len(f)) + 1j * rng.standard_normal(len(f))) / np.sqrt(np.maximum(f, 20))
    x = np.fft.irfft(s, n)
    return x / x.std()


def noise_field(kind, rng):
    if kind == "sensor":
        return rng.standard_normal((N, 8))
    if kind == "point":
        return place(pink(N, rng), unit(300, 10), POS, 0., N)
    out = np.zeros((N, 8))
    for _ in range(32):
        v = rng.standard_normal(3); v /= np.linalg.norm(v)
        out += place(pink(N, rng), v, POS, 0., N)
    return out


def talker(clip, az, el):
    x = np.r_[np.zeros(LEAD), clip][:N]
    sig = place(x, unit(az, el), POS, 0., N)
    d = int(.008 * RATE)
    sig += .4 * place(np.r_[np.zeros(d), x][:N], unit(az + 150, el - 10), POS, 0., N)
    return sig


def active_windows(clip):
    """Start samples of windows (in the mix) where the talker is speaking: energy above 10% of the median voiced."""
    x = np.r_[np.zeros(LEAD), clip][:N]
    starts = np.arange(LEAD, N - WINDOW, HOP)
    e = np.array([np.mean(x[s:s + WINDOW] ** 2) for s in starts])
    return starts[e > .1 * np.median(e[e > 0])]


def angle(az, el, taz, tel):
    return float(np.degrees(np.arccos(np.clip(unit(az, el) @ unit(taz, tel), -1, 1))))


def main():
    w0, w1 = read_wav(HERE.parent / "two_speaker_eval/wavs/0.wav"), read_wav(HERE.parent / "two_speaker_eval/wavs/1.wav")
    clips = [w0[:SECONDS * RATE], w1[:SECONDS * RATE], w1[8 * RATE:14 * RATE]]
    clips = [c / c.std() for c in clips]
    rows = []
    for kind in NOISES:
        for di, (az, el) in enumerate(DIRS):
            rng = np.random.default_rng(1000 * NOISES.index(kind) + di)
            clip = clips[di % len(clips)]
            sig = talker(clip, az, el)
            noise = noise_field(kind, rng)
            starts = active_windows(clip)
            p_s = np.mean([band_power(sig[s:s + WINDOW]) for s in starts])
            p_n = band_power(noise[LEAD:])
            for snr in SNRS:
                mix = sig + noise * np.sqrt(p_s / p_n / 10 ** (snr / 10))
                mix = (mix / np.abs(mix).max() * SCALE * 50).astype(np.int64).clip(-2**31, 2**31 - 1).astype(np.int32)
                _, _, profile = LOC.measure(mix[:WINDOW])                     # learned room spectrum, noise only
                errs, miss = [], 0
                for s in starts:
                    corr, _, _ = LOC.measure(mix[s:s + WINDOW], profile)
                    r = LOC.direction(corr, 0., 0.) if corr is not None else {"azimuth": None}
                    if r["azimuth"] is None or r["elevation"] is None:
                        miss += 1
                        continue
                    errs.append(angle(r["azimuth"], r["elevation"], az, el))
                rows.append(dict(noise=kind, snr=snr, az=az, el=el, windows=len(starts), miss=miss, errors=[round(e, 1) for e in errs]))
            print(kind, az, el, [(r["snr"], r["miss"], round(float(np.median(r["errors"])), 1) if r["errors"] else None)
                                 for r in rows[-len(SNRS):]], flush=True)
    summary = {}
    for kind in NOISES:
        for snr in SNRS:
            sel = [r for r in rows if r["noise"] == kind and r["snr"] == snr]
            e = np.concatenate([r["errors"] for r in sel]) if sel else np.array([])
            tot = sum(r["windows"] for r in sel)
            summary[f"{kind}/{snr}"] = dict(noise=kind, snr_db=snr, windows=tot,
                                             detected_pct=round(100 * len(e) / tot, 1),
                                             median_err_deg=round(float(np.median(e)), 1) if len(e) else None,
                                             within_15_pct=round(100 * float((e <= 15).sum()) / tot, 1),
                                             within_30_pct=round(100 * float((e <= 30).sum()) / tot, 1))
            print(summary[f"{kind}/{snr}"])
    json.dump({"summary": summary, "rows": rows}, open(HERE / "results.json", "w"), indent=1)
    plot(summary)


def plot(summary):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    col = {"sensor": "#6b6f78", "diffuse": "#2a78d6", "point": "#eb6834"}
    name = {"sensor": "sensor noise (white, per mic)", "diffuse": "diffuse room noise (32 pink sources)",
            "point": "one noise source (pink, az 300°)"}
    fig, ax = plt.subplots(1, 2, figsize=(11, 4.2))
    for kind in NOISES:
        s = [summary[f"{kind}/{snr}"] for snr in SNRS]
        ax[0].plot(SNRS, [r["median_err_deg"] if r["median_err_deg"] is not None else np.nan for r in s], "o-", color=col[kind], label=name[kind])
        ax[1].plot(SNRS, [r["within_15_pct"] for r in s], "o-", color=col[kind], label=name[kind])
    ax[0].set_ylabel("median 3D angle error (°)"); ax[1].set_ylabel("windows within 15° of the talker (%)")
    ax[1].set_ylim(0, 100)
    for a in ax:
        a.set_xlabel("SNR in 450-3800 Hz (dB)"); a.invert_xaxis(); a.grid(alpha=.3)
        a.spines[["top", "right"]].set_visible(False)
    ax[1].legend(frameon=False, fontsize=9, loc="lower left")
    fig.suptitle("Single talker in noise (simulation, real array geometry, 32 directions x 3 clips)", fontsize=11)
    plt.tight_layout()
    plt.savefig(HERE / "fig_single_speaker_noise.png", dpi=160, facecolor="white")


if __name__ == "__main__":
    main()
