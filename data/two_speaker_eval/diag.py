"""Why is a speaker missed? Classifies every analysis window of the harder sweep conditions: both found, second
beam on a wall reflection, or only one beam. Uses sweep.py audio generation. Run: python diag.py"""
from sweep import MATCH_DEG, gap, load_clips, simulate


def main():
    clips = load_clips()
    counts = {"both found": 0, "second beam on a reflection": 0, "second beam elsewhere": 0, "only one beam": 0}
    for sep in (45, 90, 135, 180):
        for base in (10, 130, 250):
            for gain, refl in ((-12, .8), (-12, .4), (-6, .8)):
                az_a, az_b = base, (base + sep) % 360
                pair = [(0, 1), (1, 2), (2, 0)][base // 120]
                beams, _ = simulate(clips, az_a, az_b, gain, refl, pair, seed=sep + base)
                for bm in beams[10:]:                                     # skip the first 0.6 s
                    bm = [az for az, _ in bm]
                    near = [x for x in bm if gap(x, az_a) <= MATCH_DEG or gap(x, az_b) <= MATCH_DEG]
                    if any(gap(x, az_a) <= MATCH_DEG for x in bm) and any(gap(x, az_b) <= MATCH_DEG for x in bm):
                        counts["both found"] += 1
                    elif len(bm) < 2:
                        counts["only one beam"] += 1
                    else:
                        other = [x for x in bm if x not in near]
                        echoes = [(az_a + 150) % 360, (az_b + 150) % 360]
                        on_echo = other and any(gap(other[0], e) <= 25 for e in echoes)
                        counts["second beam on a reflection" if on_echo else "second beam elsewhere"] += 1
    total = sum(counts.values())
    for k, v in counts.items():
        print(f"{k:30s} {v:5d}  {v / total:.0%}")


if __name__ == "__main__":
    main()
