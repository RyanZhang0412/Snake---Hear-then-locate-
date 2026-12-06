"""Why is a speaker missed? Classifies every analysis window of the harder sweep conditions: both found, second beam
on a wall reflection, or only one beam. Uses the same simulation as sweep.py.  Run: python diag.py"""
import sys, re, json, subprocess, numpy as np
from pathlib import Path
__file__ = str(Path(__file__).resolve())
exec(open(Path(__file__).with_name("sweep.py")).read().split("rows = []")[0])
def trace(az_a, az_b, gain, refl, pair, seed):
    run(az_a, 0, az_b, 0, gain, refl, pair, seed)            # writes RAW
    out = subprocess.run([str(BIN), "--multitest", str(RAW), "--offset", str(OFF), "--array", str(REPO / "config" / "array.json"), "--hop", str(HOP), "--beam-every", "1"], capture_output=True, text=True).stdout
    return [[(b["azimuth"], b["elevation"]) for b in json.loads(m.group(2)) if b["on"]] for m in (re.match(r"t=\s*([\d.]+) beams=(.*)", l) for l in out.splitlines()) if m]
cats = {"second beam on a reflection": 0, "second beam elsewhere": 0, "only one beam": 0, "both found": 0}
gap = lambda a, b: abs((a - b + 180) % 360 - 180)
for sep in (45, 90, 135, 180):
    for base in (10, 130, 250):
        for gain, refl in ((-12, .8), (-12, .4), (-6, .8)):
            az_a, az_b = base, (base + sep) % 360; pair = [(0, 1), (1, 2), (2, 0)][base // 120]
            for bm in trace(az_a, az_b, gain, refl, pair, sep + base)[10:]:
                ha = any(gap(x[0], az_a) <= 20 for x in bm); hb = any(gap(x[0], az_b) <= 20 for x in bm)
                if ha and hb: cats["both found"] += 1; continue
                if len(bm) < 2: cats["only one beam"] += 1; continue
                other = [x for x in bm if not (gap(x[0], az_a) <= 20 or gap(x[0], az_b) <= 20)]
                refl_dirs = [(az_a + 150) % 360, (az_b + 150) % 360]
                if other and any(gap(other[0][0], r) <= 25 for r in refl_dirs): cats["second beam on a reflection"] += 1
                else: cats["second beam elsewhere"] += 1
tot = sum(cats.values()); [print(f"{k:32s} {v:5d}  {v/tot:.0%}") for k, v in cats.items()]
