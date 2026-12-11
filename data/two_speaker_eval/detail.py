"""Per-speaker detail for the 144 sweep trials: detection rate of each talker and the angle error of its nearest beam
during overlap (threshold 7.5 deg). Uses sweep.py audio generation; writes sweep_detail.json. Run: python detail.py"""
import itertools
import json

import numpy as np

import sweep

DEG = 7.5


def main():
    clips = sweep.load_clips()
    rows = []
    for sep, gain, refl, base in itertools.product([15, 25, 35, 45, 60, 90, 135, 180], [0, -6, -12], [.4, .8],
                                                   [10, 130, 250]):
        pair = [(0, 1), (1, 2), (2, 0)][base // 120]
        az_b = (base + sep) % 360
        beams, both = sweep.simulate(clips, base, az_b, gain, refl, pair, seed=sep + base)
        ea, eb, nb = [], [], []
        for hop, bm in zip(both, beams):
            if not hop:
                continue
            nb.append(len(bm))
            ea.append(min((sweep.angle(x, base) for x in bm), default=180.))
            eb.append(min((sweep.angle(x, az_b) for x in bm), default=180.))
        ea, eb = np.array(ea), np.array(eb)
        rows.append(dict(sep=sep, gain=gain, refl=refl, base=base, hops=len(ea),
                         a_found=float((ea < DEG).mean()), b_found=float((eb < DEG).mean()),
                         a_err=[round(float(x), 2) for x in ea], b_err=[round(float(x), 2) for x in eb],
                         beams_mean=float(np.mean(nb))))
        print(sep, gain, refl, base, round(rows[-1]["a_found"], 2), round(rows[-1]["b_found"], 2), flush=True)
    json.dump(rows, open(sweep.HERE / "sweep_detail.json", "w"), indent=1)


if __name__ == "__main__":
    main()
