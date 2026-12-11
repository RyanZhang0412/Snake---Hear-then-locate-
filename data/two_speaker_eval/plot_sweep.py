"""Plots fig_two_speaker_detection.png (report Figure) from sweep_thresholds.json at the 7.5 deg match threshold.
Run: python rescore.py, then python plot_sweep.py"""
import json, numpy as np, matplotlib
from pathlib import Path
HERE = Path(__file__).resolve().parent
matplotlib.use("Agg"); import matplotlib.pyplot as plt
R = [dict(r, **r["at7_5"]) for r in json.load(open(HERE / "sweep_thresholds.json"))]
INK, INK2, GRID = "#0b0b0b", "#52514e", "#e4e3df"; C = {0: "#2a78d6", -6: "#eb6834", -12: "#1baf7a"}
plt.rcParams.update({"font.family": "DejaVu Sans", "font.size": 13, "axes.edgecolor": INK2, "axes.labelcolor": INK2, "xtick.color": INK2,
                     "ytick.color": INK2, "axes.spines.top": False, "axes.spines.right": False})
fig, ax = plt.subplots(1, 2, figsize=(13, 4.8), gridspec_kw={"wspace": .32})
seps = sorted({r["sep"] for r in R})
for g in (0, -6, -12):
    y = [100 * np.mean([r["both"] for r in R if r["sep"] == s and r["gain"] == g]) for s in seps]
    ax[0].plot(seps, y, "-o", color=C[g], lw=2, ms=8, mec="white", mew=1.5, label=f"speaker 2 at {g} dB" if g else "equal loudness")
ax[0].axvspan(0, 35, color="#f1efe8", zorder=0); ax[0].text(22, 45, "below the\n35° beam\nspacing", ha="center", fontsize=10, color=INK2)
ax[0].set_xlabel("angle between the two speakers (°)"); ax[0].set_ylabel("both speakers detected (% of overlap time)")
ax[0].set_xticks(seps); ax[0].set_ylim(-3, 103); ax[0].set_xlim(10, 185); ax[0].grid(color=GRID); ax[0].set_axisbelow(True)
ax[0].legend(frameon=False, fontsize=11, loc="lower right"); ax[0].set_title("Detection vs. separation (both reflection levels)", loc="left", fontsize=13.5, color=INK)
gains, refls = [0, -6, -12], [.4, .8]
M = np.array([[100 * np.mean([r["both"] for r in R if r["sep"] >= 45 and r["gain"] == g and r["refl"] == f]) for g in gains] for f in refls])
im = ax[1].imshow(M, cmap="Blues", vmin=0, vmax=100, aspect="auto")
for i in range(2):
    for j in range(3): ax[1].text(j, i, f"{M[i, j]:.0f}%", ha="center", va="center", fontsize=15, fontweight="bold", color="white" if M[i, j] > 60 else INK)
ax[1].set_xticks(range(3), ["equal", "−6 dB", "−12 dB"]); ax[1].set_yticks(range(2), ["moderate\n(0.4)", "strong\n(0.8)"])
ax[1].set_xlabel("loudness of the quieter speaker"); ax[1].set_ylabel("wall reflection")
ax[1].set_title("Separation ≥ 45°: loudness × reflection", loc="left", fontsize=13.5, color=INK)
for s in ax[1].spines.values(): s.set_visible(False)
fig.text(.01, -.04, "Generated array audio: two speech recordings on the real array geometry, 144 trials, our C++ two-speaker stage; a speaker counts as detected when it has its own beam within 7.5°.",
         fontsize=10, color=INK2)
fig.savefig(HERE / "fig_two_speaker_detection.png", dpi=220, bbox_inches="tight", facecolor="white")
