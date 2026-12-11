"""Re-run the 144 sweep trials and score them at two match thresholds (20 deg, as sweep.json, and 7.5 deg).
Uses sweep.py audio generation; writes sweep_thresholds.json. Run: python rescore.py"""
import itertools
import json

import sweep


def score_at(beams, both_active, az_a, az_b, deg):
    sweep.MATCH_DEG = deg
    return sweep.score(beams, both_active, az_a, az_b)


def main():
    clips = sweep.load_clips()
    rows = []
    for sep, gain, refl, base in itertools.product([15, 25, 35, 45, 60, 90, 135, 180], [0, -6, -12], [.4, .8],
                                                   [10, 130, 250]):
        pair = [(0, 1), (1, 2), (2, 0)][base // 120]
        az_b = (base + sep) % 360
        beams, both_active = sweep.simulate(clips, base, az_b, gain, refl, pair, seed=sep + base)
        rows.append(dict(sep=sep, gain=gain, refl=refl, base=base,
                         at20=score_at(beams, both_active, base, az_b, 20),
                         at7_5=score_at(beams, both_active, base, az_b, 7.5)))
        print(sep, gain, refl, base, round(rows[-1]["at20"]["both"], 3), round(rows[-1]["at7_5"]["both"], 3), flush=True)
    json.dump(rows, open(sweep.HERE / "sweep_thresholds.json", "w"), indent=1)


if __name__ == "__main__":
    main()
