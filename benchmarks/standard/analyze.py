#!/usr/bin/env python3
"""Render charts/standard.png + charts/summary.json from results/<key>.json (run inside the
vllm-pysandbox image, which has matplotlib): python3 analyze.py RESULTS_DIR OUT_DIR
"""
import glob, json, os, sys
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

RES, OUT = sys.argv[1], sys.argv[2]
# Colour = where a model runs; unknown keys are Basalt.
VLLM = {"gemma4", "gpt-oss"}  # gemma4: the removed stock AWQ entry, kept as a reference row
COLOR = {"Basalt": "#257de0", "vLLM": "#f47230", "Claude": "#00b894"}
TASKS = [("cybermetric", "CyberMetric-500"), ("bfcl", "BFCL (AST, 400)"),
         ("mmlu_pro", "MMLU-Pro (300)"), ("bigcodebench", "BigCodeBench-Hard")]
INK, INK2, GRID, SURF = "#0b0b0b", "#52514e", "#e4e3df", "#fcfcfb"
plt.rcParams.update({"font.family": "DejaVu Sans", "font.size": 10, "axes.edgecolor": GRID, "axes.labelcolor": INK2,
                     "xtick.color": INK2, "ytick.color": INK2, "axes.titlecolor": INK, "axes.titleweight": "bold",
                     "figure.facecolor": SURF, "axes.facecolor": SURF, "savefig.facecolor": SURF})

def engine(k): return "Claude" if k.startswith("claude") else "vLLM" if k in VLLM else "Basalt"

data = {os.path.basename(f)[:-5]: json.load(open(f)) for f in sorted(glob.glob(os.path.join(RES, "*.json")))}
os.makedirs(OUT, exist_ok=True)
summary = {k: {t: {x: r[t].get(x) for x in ("accuracy", "stderr", "n", "mode", "date")} for t, _ in TASKS if t in r}
           for k, r in data.items()}
json.dump(summary, open(os.path.join(OUT, "summary.json"), "w"), indent=1, sort_keys=True)

fig, axes = plt.subplots(1, 4, figsize=(18, max(3.5, 0.5 * len(data) + 1.5)), squeeze=False)
for ax, (t, title) in zip(axes[0], TASKS):
    rows = sorted(((k, r[t]) for k, r in data.items() if t in r and r[t].get("accuracy") is not None),
                  key=lambda kr: kr[1]["accuracy"])
    ys = range(len(rows))
    ax.barh(list(ys), [100 * r["accuracy"] for _, r in rows], color=[COLOR[engine(k)] for k, _ in rows],
            xerr=[100 * (r["stderr"] or 0) for _, r in rows], error_kw=dict(ecolor=INK2, lw=1))
    ax.set_yticks(list(ys), [k for k, _ in rows])
    for y, (_, r) in zip(ys, rows):
        ax.text(1, y, f"{100 * r['accuracy']:.0f}%  n={r['n']}", va="center", color="white", fontsize=8)
    ax.set_xlim(0, 100); ax.set_title(title); ax.xaxis.grid(True, color=GRID); ax.set_axisbelow(True)
    for s in ("top", "right"): ax.spines[s].set_visible(False)
fig.suptitle("Standard benchmarks, thinking off (accuracy %, bars = stderr)", color=INK)
fig.tight_layout()
fig.savefig(os.path.join(OUT, "standard.png"), dpi=130)
