#!/usr/bin/env python3
"""Aggregate results/*.jsonl into summary.json + charts (run inside the
vllm-pysandbox image, which has matplotlib): python3 analyze.py RESULTS_DIR OUT_DIR"""
import json, glob, os, sys, statistics as st
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.ticker import PercentFormatter

RES, OUT = sys.argv[1], sys.argv[2]
MODELS = ["qwen38-uncensored-basalt", "inkling2-mini", "bonsai2"]
LABEL = {"qwen38-uncensored-basalt": "qwen38-uncensored-basalt", "inkling2-mini": "inkling2-mini", "bonsai2": "bonsai2"}
# categorical slots 1-3 of the reference palette (validated: CVD ΔE 9.2, normal 27.6)
COLOR = {"qwen38-uncensored-basalt": "#2a78d6", "inkling2-mini": "#eb6834", "bonsai2": "#1baf7a"}
INK, INK2, GRID, SURF = "#0b0b0b", "#52514e", "#e4e3df", "#fcfcfb"
FAM = {"A": "Functions\n(HumanEval/MBPP)", "B": "Algorithms\n(LiveCodeBench)", "C": "Bug fixing\n(DebugBench)",
       "D": "Classes\n(ClassEval)", "E": "SQL\n(Spider)", "H": "Hard tier"}

plt.rcParams.update({"font.family": "DejaVu Sans", "font.size": 10, "axes.edgecolor": GRID, "axes.labelcolor": INK2,
                     "xtick.color": INK2, "ytick.color": INK2, "axes.titlecolor": INK, "axes.titleweight": "bold",
                     "axes.titlesize": 12, "figure.facecolor": SURF, "axes.facecolor": SURF, "savefig.facecolor": SURF})

rows = []
for f in glob.glob(os.path.join(RES, "*.jsonl")):
    suite = "hard" if os.path.basename(f).startswith("hard-") else "base"
    run = int(f.rsplit("-r", 1)[1].split(".")[0])
    for line in open(f):
        r = json.loads(line); r.pop("answer", None); r["suite"] = suite; r["run"] = run; rows.append(r)

def sel(**kw): return [r for r in rows if all(r[k] == v for k, v in kw.items())]
def rate(rs): return sum(r["passed"] for r in rs) / len(rs) if rs else float("nan")

summary = {}
for m in MODELS:
    s = {}
    for suite in ("base", "hard", None):
        rs = sel(model=m) if suite is None else sel(model=m, suite=suite)
        key = suite or "all"
        runs = sorted({r["run"] for r in rs})
        per_run_time = [sum(r["seconds"] for r in rs if r["run"] == k) for k in runs]
        s[key] = dict(attempts=len(rs), passed=sum(r["passed"] for r in rs), pass_rate=rate(rs),
                      test_rate=sum(r["tests_passed"] for r in rs) / max(1, sum(r["tests"] for r in rs)),
                      median_s=st.median([r["seconds"] for r in rs]) if rs else None,
                      mean_s=st.mean([r["seconds"] for r in rs]) if rs else None,
                      suite_time_s=st.mean(per_run_time) if per_run_time else None,
                      median_tokens=st.median([r["tokens"] for r in rs]) if rs else None,
                      both_runs_pass=None)
    s["families"] = {f: rate(sel(model=m, family=f)) for f in FAM}
    s["family_median_s"] = {f: (st.median([r["seconds"] for r in sel(model=m, family=f)]) if sel(model=m, family=f) else None) for f in FAM}
    s["failures"] = [dict(task=r["task"], run=r["run"], why=r["why"]) for r in rows if r["model"] == m and not r["passed"]]
    summary[m] = s
tasks = sorted({r["task"] for r in rows}, key=lambda t: (t[0] == "H", t))
summary["_per_task"] = {t: {m: dict(passed=sum(r["passed"] for r in sel(model=m, task=t)), attempts=len(sel(model=m, task=t)),
                                    median_s=st.median([r["seconds"] for r in sel(model=m, task=t)]) if sel(model=m, task=t) else None)
                            for m in MODELS} for t in tasks}
json.dump(summary, open(os.path.join(OUT, "summary.json"), "w"), indent=1)

def clean(ax, xgrid=True):
    for sp in ("top", "right", "left"): ax.spines[sp].set_visible(False)
    ax.tick_params(length=0)
    if xgrid: ax.grid(axis="x", color=GRID, lw=0.8); ax.set_axisbelow(True)

def suite_minutes(m):
    return sum(summary[m][k]["suite_time_s"] or 0 for k in ("base", "hard")) / 60

# 1. headline: quality vs time to finish the whole benchmark (one pass of all tasks)
fig, ax = plt.subplots(figsize=(8, 4.6))
for m in MODELS:
    a = summary[m]["all"]; x = suite_minutes(m)
    ax.scatter([x], [a["pass_rate"]], s=180, color=COLOR[m], edgecolor=SURF, linewidth=2, zorder=3)
    ax.annotate(f"{LABEL[m]}\n{a['pass_rate']:.0%} solved · {x:.0f} min", (x, a["pass_rate"]), xytext=(12, -4),
                textcoords="offset points", fontsize=10, color=INK, va="center")
ax.set_xlabel("minutes to answer every task once (base + hard suite, mean of 2 runs)")
ax.set_ylabel("tasks solved (pass@1)")
ax.yaxis.set_major_formatter(PercentFormatter(1.0)); ax.set_ylim(0, 1.05)
ax.set_xlim(0, max(suite_minutes(m) for m in MODELS) * 1.45)
ax.set_title("Quality vs time to solution — up and to the left is better", loc="left")
for sp in ("top", "right"): ax.spines[sp].set_visible(False)
ax.grid(color=GRID, lw=0.8); ax.set_axisbelow(True); ax.tick_params(length=0)
fig.tight_layout(); fig.savefig(os.path.join(OUT, "quality_vs_time.png"), dpi=160); plt.close(fig)

# 2. pass rate by suite (small multiples, one bar per model, direct labels)
fig, axes = plt.subplots(1, 2, figsize=(9, 3.2), sharey=True)
for ax, suite, title in zip(axes, ("base", "hard"), ("Base suite (17 tasks × 2 runs)", "Hard tier (6 tasks × 2 runs)")):
    vals = [summary[m][suite]["pass_rate"] for m in MODELS]
    ys = range(len(MODELS))[::-1]
    ax.barh(list(ys), vals, color=[COLOR[m] for m in MODELS], height=0.6)
    for y, v, m in zip(ys, vals, MODELS):
        ax.text(v + 0.02, y, f"{v:.0%}  ({summary[m][suite]['passed']}/{summary[m][suite]['attempts']})", va="center", color=INK, fontsize=9.5)
    ax.set_yticks(list(ys)); ax.set_yticklabels([LABEL[m] for m in MODELS])
    ax.set_xlim(0, 1.32); ax.xaxis.set_major_formatter(PercentFormatter(1.0)); ax.set_xticks([0, .25, .5, .75, 1])
    ax.set_title(title, loc="left", fontsize=11); clean(ax)
fig.suptitle("Tasks solved on the first try", x=0.01, ha="left", fontweight="bold", color=INK)
fig.tight_layout(); fig.savefig(os.path.join(OUT, "pass_rate.png"), dpi=160); plt.close(fig)

# 3. family heatmap (sequential blue, annotated)
import numpy as np
from matplotlib.colors import LinearSegmentedColormap
cmap = LinearSegmentedColormap.from_list("blue", ["#eef4fc", "#9ec5f4", "#3987e5", "#1c5cab", "#0d366b"])
fams = list(FAM)
M = np.array([[summary[m]["families"][f] for f in fams] for m in MODELS])
fig, ax = plt.subplots(figsize=(9.4, 2.9))
ax.imshow(M, cmap=cmap, vmin=0, vmax=1, aspect="auto")
for i in range(len(MODELS)):
    for j in range(len(fams)):
        v = M[i, j]; n = len(sel(model=MODELS[i], family=fams[j])); k = sum(r["passed"] for r in sel(model=MODELS[i], family=fams[j]))
        ax.text(j, i, f"{v:.0%}\n{k}/{n}", ha="center", va="center", fontsize=9, color="white" if v > 0.6 else INK)
ax.set_xticks(range(len(fams))); ax.set_xticklabels([FAM[f] for f in fams], fontsize=8.5)
ax.set_yticks(range(len(MODELS))); ax.set_yticklabels([LABEL[m] for m in MODELS])
ax.tick_params(length=0)
for sp in ax.spines.values(): sp.set_visible(False)
ax.set_xticks(np.arange(-.5, len(fams)), minor=True); ax.set_yticks(np.arange(-.5, len(MODELS)), minor=True)
ax.grid(which="minor", color=SURF, lw=2); ax.tick_params(which="minor", length=0)
ax.set_title("Pass rate by task family", loc="left")
fig.tight_layout(); fig.savefig(os.path.join(OUT, "by_family.png"), dpi=160); plt.close(fig)

# 4. time to answer: median seconds per family, dot plot (log x)
fig, ax = plt.subplots(figsize=(9, 3.8))
for k, m in enumerate(MODELS):
    xs = [summary[m]["family_median_s"][f] for f in fams]
    ys = [len(fams) - 1 - j + (1 - k) * 0.22 for j in range(len(fams))]
    ax.scatter(xs, ys, s=70, color=COLOR[m], edgecolor=SURF, linewidth=1.5, zorder=3, label=LABEL[m])
ax.set_yticks(range(len(fams))); ax.set_yticklabels([FAM[f].replace("\n", " ") for f in fams][::-1], fontsize=9)
ax.set_xscale("log"); ax.set_xlabel("median seconds per task (log scale; thinking + answer, wall clock)")
ax.xaxis.set_major_formatter(matplotlib.ticker.FuncFormatter(lambda v, _: f"{v:g} s"))
ax.legend(frameon=False, loc="lower left", bbox_to_anchor=(0, 1.0), ncol=3, fontsize=9)
ax.set_title("Time to an answer, by task family", loc="left", pad=26); clean(ax)
ax.grid(axis="x", which="minor", color=GRID, lw=0.4)
fig.tight_layout(); fig.savefig(os.path.join(OUT, "time_by_family.png"), dpi=160); plt.close(fig)

# 5. tokens spent per task (median), bars with labels
fig, ax = plt.subplots(figsize=(8, 2.6))
vals = [summary[m]["all"]["median_tokens"] for m in MODELS]; ys = list(range(len(MODELS)))[::-1]
ax.barh(ys, vals, color=[COLOR[m] for m in MODELS], height=0.6)
for y, v in zip(ys, vals): ax.text(v * 1.02 + 50, y, f"{v:,.0f} tokens", va="center", color=INK, fontsize=9.5)
ax.set_yticks(ys); ax.set_yticklabels([LABEL[m] for m in MODELS]); ax.set_xlim(0, max(vals) * 1.35)
ax.set_xlabel("median tokens generated per task (thinking + answer)")
ax.set_title("How much each model thinks", loc="left"); clean(ax)
fig.tight_layout(); fig.savefig(os.path.join(OUT, "tokens.png"), dpi=160); plt.close(fig)
print("ok")
