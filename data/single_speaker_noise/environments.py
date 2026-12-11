"""Single-speaker localization in named environments (simulation on the real array geometry).

Each environment is a mix of noise components at an overall background level. The background level in dBA is
converted to SNR with an assumed talker level of 65 dBA at 1 m (a raised voice, as players shout keywords):
SNR = 65 - background, applied in the localizer band (450-3800 Hz). Components:
  sensor  : independent white noise per microphone (electronics floor), always 10% of the noise power
  diffuse : 32 pink sources from random directions (ventilation, room ambience)
  fan     : one pink source at az 300 el 10 (projector / fan / loudspeaker)
  babble  : 8 other people talking at random azimuths around the array, elevation -10..15 deg (non-stationary)
  music   : one loudspeaker playing speech-shaped, amplitude-modulated noise at az 120 el 20
Reflections: 1 (small room) or 3 (large hall), gains 0.4 / 0.3 / 0.25, 8-21 ms later.
Scoring as in sim_noise.py: every 256 ms window while the talker speaks; a window with no direction is a miss.
Utterance result: the mean of the window directions over one 6 s clip, correct if within 15 deg (one keyword ->
one direction in the game). All numbers are SIMULATION, not live measurements.

    Run: python environments.py  -> environments.json, fig_environments.png
"""
import json
import sys
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from sim_noise import (LOC, POS, DIRS, LEAD, SECONDS, N, WINDOW, RATE, SCALE, band_power, pink,  # noqa: E402
                       active_windows, angle, read_wav)
from sim_noise import noise_field as basic_noise                                            # noqa: E402
from algorithms.native.multi_sim import place, unit                                         # noqa: E402

TALKER_DBA = 65
ENVS = [
    dict(key="quiet", name="Quiet study room", dba=35, mix={"diffuse": 1.0}, refl=1),
    dict(key="office", name="Office / lab, ventilation on", dba=45, mix={"diffuse": 1.0}, refl=1),
    dict(key="classroom", name="Classroom, projector fan", dba=50, mix={"diffuse": .5, "fan": .5}, refl=1),
    dict(key="cafe", name="Cafe, people talking", dba=60, mix={"babble": .7, "diffuse": .3}, refl=3),
    dict(key="expo", name="Expo floor, crowd + music", dba=65, mix={"babble": .6, "music": .3, "diffuse": .1}, refl=3),
    dict(key="fan_close", name="Next to a loud fan", dba=62, mix={"fan": 1.0}, refl=1),
]
REFL = [(.4, .008, 150, -10), (.3, .013, 80, 5), (.25, .021, 250, 15)]


def babble(rng, voices):
    out = np.zeros((N, 8))
    for _ in range(8):
        v = voices[rng.integers(len(voices))]
        x = np.roll(np.tile(v, int(np.ceil(N / len(v))) + 1), -int(rng.integers(len(v))))[:N]
        out += place(x / x.std(), unit(rng.uniform(0, 360), rng.uniform(-10, 15)), POS, 0., N)
    return out


def music(rng):
    t = np.arange(N) / RATE
    env = 1 + .8 * np.sin(2 * np.pi * 2.0 * t) * np.sin(2 * np.pi * .3 * t)        # beat-like loudness changes
    return place(pink(N, rng) * env, unit(120, 20), POS, 0., N)


def component(kind, rng, voices):
    if kind == "babble":
        return babble(rng, voices)
    if kind == "music":
        return music(rng)
    if kind == "fan":
        return basic_noise("point", rng)
    return basic_noise(kind, rng)


def talker(clip, az, el, nrefl):
    x = np.r_[np.zeros(LEAD), clip][:N]
    sig = place(x, unit(az, el), POS, 0., N)
    for g, dt, daz, del_ in REFL[:nrefl]:
        d = int(dt * RATE)
        sig += g * place(np.r_[np.zeros(d), x][:N], unit(az + daz, el + del_), POS, 0., N)
    return sig


def main():
    w0 = read_wav(HERE.parent / "two_speaker_eval/wavs/0.wav")
    w1 = read_wav(HERE.parent / "two_speaker_eval/wavs/1.wav")
    clips = [w0[:SECONDS * RATE], w1[:SECONDS * RATE], w1[8 * RATE:14 * RATE]]
    clips = [c / c.std() for c in clips]
    out = {}
    only = sys.argv[1:]
    for ei, env in enumerate(ENVS):
        if only and env["key"] not in only:
            continue
        snr = TALKER_DBA - env["dba"]
        errs, miss, tot, utt_ok, utt_n, utt_err = [], 0, 0, 0, 0, []
        for di, (az, el) in enumerate(DIRS):
            rng = np.random.default_rng(7000 + 100 * ei + di)
            ci = di % len(clips)
            clip = clips[ci]
            # babble voices: the clips this talker is NOT saying
            voices = [c for j, c in enumerate(clips) if j != ci]
            sig = talker(clip, az, el, env["refl"])
            starts = active_windows(clip)
            p_s = np.mean([band_power(sig[s:s + WINDOW]) for s in starts])
            noise = .1 ** .5 * (lambda z: z / np.sqrt(band_power(z[LEAD:])))(basic_noise("sensor", rng))
            for kind, share in env["mix"].items():
                z = component(kind, rng, voices)
                noise += (.9 * share) ** .5 * z / np.sqrt(band_power(z[LEAD:]))
            mix = sig + noise * np.sqrt(p_s / band_power(noise[LEAD:]) / 10 ** (snr / 10))
            mix = (mix / np.abs(mix).max() * SCALE * 50).astype(np.int64).clip(-2**31, 2**31 - 1).astype(np.int32)
            _, _, profile = LOC.measure(mix[:WINDOW])
            vecs = []
            for s in starts:
                corr, _, _ = LOC.measure(mix[s:s + WINDOW], profile)
                r = LOC.direction(corr, 0., 0.) if corr is not None else {"azimuth": None}
                tot += 1
                if r["azimuth"] is None or r["elevation"] is None:
                    miss += 1
                    continue
                errs.append(angle(r["azimuth"], r["elevation"], az, el))
                vecs.append(unit(r["azimuth"], r["elevation"]))
            utt_n += 1
            if vecs:
                m = np.mean(vecs, axis=0)
                ue = float(np.degrees(np.arccos(np.clip(m / np.linalg.norm(m) @ unit(az, el), -1, 1))))
                utt_ok += ue <= 15
                utt_err.append(round(ue, 2))
            else:
                utt_err.append(None)
        e = np.array(errs)
        out[env["key"]] = dict(name=env["name"], background_dba=env["dba"], snr_db=snr,
                               noise=" + ".join(f"{k} {int(v * 100)}%" for k, v in env["mix"].items()),
                               reflections=env["refl"], windows=tot,
                               detected_pct=round(100 * len(e) / tot, 1),
                               median_err_deg=round(float(np.median(e)), 1) if len(e) else None,
                               p90_err_deg=round(float(np.percentile(e, 90)), 1) if len(e) else None,
                               within_15_pct=round(100 * float((e <= 15).sum()) / tot, 1),
                               utterances_within_15=f"{utt_ok}/{utt_n}",
                               utterances_below_7_5=f"{sum(u is not None and u < 7.5 for u in utt_err)}/{utt_n}",
                               windows_below_7_5_pct=round(100 * float((e < 7.5).sum()) / tot, 1),
                               utterance_errors=utt_err, window_errors=[round(x, 2) for x in errs])
        print({k: v for k, v in out[env["key"]].items() if not k.endswith("errors")}, flush=True)
    name = "environments.json" if not only else "environments_" + "_".join(only) + ".json"
    json.dump(out, open(HERE / name, "w"), indent=1)
    if not only:
        plot(out)


def plot(out):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    keys = list(out)
    lab = [f"{out[k]['name']}\n{out[k]['background_dba']} dBA, SNR {out[k]['snr_db']} dB" for k in keys]
    w15 = [out[k]["within_15_pct"] for k in keys]
    utt = [100 * int(out[k]["utterances_within_15"].split("/")[0]) / int(out[k]["utterances_within_15"].split("/")[1]) for k in keys]
    y = np.arange(len(keys))[::-1]
    fig, ax = plt.subplots(figsize=(10, 4.6))
    ax.barh(y + .19, utt, .36, color="#2a78d6", label="utterances localized within 15°")
    ax.barh(y - .19, w15, .36, color="#9ec5f4", label="256 ms windows within 15°")
    for yy, a, b in zip(y, utt, w15):
        ax.text(a + 1, yy + .19, f"{a:.0f}%", va="center", fontsize=9)
        ax.text(b + 1, yy - .19, f"{b:.0f}%", va="center", fontsize=9, color="#555555")
    ax.set_yticks(y, lab, fontsize=9)
    ax.set_xlim(0, 110)
    ax.spines[["top", "right"]].set_visible(False)
    ax.legend(frameon=False, loc="upper center", bbox_to_anchor=(0.5, -0.13), ncol=2, fontsize=9)
    ax.set_title("Single talker in different environments (simulation; talker 65 dBA at 1 m, 32 directions)", fontsize=10.5, loc="left")
    plt.tight_layout()
    plt.savefig(HERE / "fig_environments.png", dpi=160, facecolor="white")


if __name__ == "__main__":
    main()
