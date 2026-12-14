#!/usr/bin/env python3
"""Aggregate results/*.jsonl into summary.json + charts (run inside the
vllm-pysandbox image, which has matplotlib): python3 analyze.py RESULTS_DIR OUT_DIR

Files: <key>-r<N>.jsonl (base suite), hard-<key>-r<N>.jsonl, expert-<key>-r<N>.jsonl.
Nine series do not fit one categorical palette (eight hues max), so colour encodes
where a model runs (three validated slots: Basalt, vLLM, Claude's cloud) and every
chart names each model directly on its axis or label.
"""
import json, glob, os, re, sys, statistics as st
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.ticker import PercentFormatter
import numpy as np
from matplotlib.colors import LinearSegmentedColormap

RES, OUT = sys.argv[1], sys.argv[2]
# Display metadata per model key. `engine` picks the colour.
META = {
    "qwen4-uncensored":         dict(engine="Basalt", label="qwen4-uncensored", weights="Qwen4-35B-A3B, 8-bit"),
    "qwen4-uncensored-fast":    dict(engine="Basalt", label="qwen4-uncensored-fast", weights="Qwen4-35B-A3B, 4-bit"),
    "qwen38-uncensored-basalt": dict(engine="Basalt", label="qwen38-uncensored-basalt", weights="Qwen3.8-27B RVN, NVFP4"),
    "qwen38-flash-next":        dict(engine="Basalt", label="qwen38-flash-next", weights="Qwen3.8-Flash-Next, NVFP4"),
    "defender":                 dict(engine="Basalt", label="defender", weights="Defender-1.0-27B, NVFP4"),
    "inkling2-mini":            dict(engine="Basalt", label="inkling2-mini", weights="Inkling 2 Mini, NVFP4"),
    "deepseek-uncensored":      dict(engine="Basalt", label="deepseek-uncensored", weights="DeepSeek-V4.1-Flash, IQ1_M"),
    "gemma4":                   dict(engine="vLLM", label="gemma4", weights="Gemma 4 26B-A4B, AWQ"),
    "gpt-oss":                  dict(engine="vLLM", label="gpt-oss", weights="gpt-oss-20b, MXFP4"),
    "claude-sonnet-5.5":        dict(engine="Claude", label="Claude Sonnet 5.5", weights="cloud"),
    "claude-haiku-5.5":         dict(engine="Claude", label="Claude Haiku 5.5", weights="cloud"),
}
ENGINE_COLOR = {"Basalt": "#257de0", "vLLM": "#f47230", "Claude": "#00b894"}   # reference palette slots 1-3
ENGINE_NAME = {"Basalt": "RTX 5090 · Basalt", "vLLM": "RTX 5090 · vLLM", "Claude": "Anthropic cloud"}
INK, INK2, GRID, SURF = "#0b0b0b", "#52514e", "#e4e3df", "#fcfcfb"
FAM = {"A": "Functions", "B": "Algorithms", "C": "Bug fixing", "D": "Classes", "E": "SQL", "H": "Hard", "X": "Expert"}
SUITES = [("base", "Base (17 tasks)"), ("hard", "Hard (6 tasks)"), ("expert", "Expert (12 tasks)")]

plt.rcParams.update({"font.family": "DejaVu Sans", "font.size": 10, "axes.edgecolor": GRID, "axes.labelcolor": INK2,
                     "xtick.color": INK2, "ytick.color": INK2, "axes.titlecolor": INK, "axes.titleweight": "bold",
                     "axes.titlesize": 12, "figure.facecolor": SURF, "axes.facecolor": SURF, "savefig.facecolor": SURF})

rows = []
for f in sorted(glob.glob(os.path.join(RES, "*.jsonl"))):
    base = os.path.basename(f)
    m = re.match(r"(?:(hard|expert)-)?(.+)-r(\d+)\.jsonl$", base)
    if not m:
        continue
    suite, run = m.group(1) or "base", int(m.group(3))
    for line in open(f):
        r = json.loads(line); r.pop("answer", None); r["suite"] = suite; r["run"] = run; rows.append(r)

def sel(**kw): return [r for r in rows if all(r[k] == v for k, v in kw.items())]
def rate(rs): return sum(r["passed"] for r in rs) / len(rs) if rs else float("nan")

present = [m for m in META if sel(model=m)]
# rank by overall pass rate, then by speed
summary = {}
for m in present:
    s = {}
    for suite in ("base", "hard", "expert", None):
        rs = sel(model=m) if suite is None else sel(model=m, suite=suite)
        runs = sorted({r["run"] for r in rs})
        per_run_time = [sum(r["seconds"] for r in rs if r["run"] == k) for k in runs]
        toks = [r["tokens"] for r in rs if r.get("tokens")]
        s[suite or "all"] = dict(runs=len(runs), attempts=len(rs), passed=sum(r["passed"] for r in rs), pass_rate=rate(rs),
                                 median_s=st.median([r["seconds"] for r in rs]) if rs else None,
                                 pass_time_min=(st.mean(per_run_time) / 60) if per_run_time else None,
                                 median_tokens=st.median(toks) if toks else None,
                                 errors=sum(r["finish"] == "error" for r in rs),
                                 capped=sum(r["finish"] == "length" for r in rs))
    s["families"] = {f: rate(sel(model=m, family=f)) for f in FAM}
    s["failures"] = [dict(task=r["task"], run=r["run"], finish=r["finish"], why=r["why"]) for r in rows if r["model"] == m and not r["passed"]]
    s.update(META[m])
    summary[m] = s
MODELS = sorted(present, key=lambda m: (-summary[m]["all"]["pass_rate"], summary[m]["all"]["pass_time_min"]))
tasks = sorted({r["task"] for r in rows}, key=lambda t: ("ABCDEHX".index(t[0]), int(re.match(r"[A-Z](\d+)", t).group(1))))
per_task = {t: {m: dict(passed=sum(r["passed"] for r in sel(model=m, task=t)), attempts=len(sel(model=m, task=t)),
                        median_s=(st.median([r["seconds"] for r in sel(model=m, task=t)]) if sel(model=m, task=t) else None))
                for m in MODELS} for t in tasks}
json.dump({"models": {m: summary[m] for m in MODELS}, "order": MODELS, "tasks": per_task,
           "engines": ENGINE_NAME, "colors": ENGINE_COLOR}, open(os.path.join(OUT, "summary.json"), "w"), indent=1)

def col(m): return ENGINE_COLOR[META[m]["engine"]]
def lab(m): return META[m]["label"]
def clean(ax, xgrid=True):
    for sp in ("top", "right", "left"): ax.spines[sp].set_visible(False)
    ax.tick_params(length=0)
    if xgrid: ax.grid(axis="x", color=GRID, lw=0.8); ax.set_axisbelow(True)
def legend(fig, y=0.0):
    hs = [plt.Line2D([], [], marker="s", ls="", ms=10, color=ENGINE_COLOR[e]) for e in ENGINE_COLOR]
    fig.legend(hs, [ENGINE_NAME[e] for e in ENGINE_COLOR], loc="lower center", ncol=3, frameon=False, bbox_to_anchor=(0.5, y))

# 1. headline: quality vs time for one full pass (all 35 tasks), log x
fig, ax = plt.subplots(figsize=(10.5, 5.8))
pts = {m: (summary[m]["all"]["pass_time_min"], summary[m]["all"]["pass_rate"]) for m in MODELS}
for m, (x, y) in pts.items():
    ax.scatter([x], [y], s=170, color=col(m), edgecolor=SURF, linewidth=2, zorder=3)
# labels right of the dot, placed top-down: a label whose span (in decades of
# the log axis) overlaps an already placed one closer than GAP moves down,
# joined to its dot by a leader line
GAP = 0.03
def text_of(m):
    x, y = pts[m]
    return f"{lab(m)}  {y:.0%} · {x:.1f} min" if x < 10 else f"{lab(m)}  {y:.0%} · {x:.0f} min"
lab_y, spans = {}, []
dots = [(np.log10(pts[o][0]) - 0.03, np.log10(pts[o][0]) + 0.03, pts[o][1]) for o in MODELS]   # labels avoid dots too
for m in sorted(MODELS, key=lambda m: (-pts[m][1], pts[m][0])):
    x, y = pts[m]; x0 = np.log10(x * 1.12); x1 = x0 + len(text_of(m)) * 0.0085
    ty = y
    while any(not (x1 < s0 or x0 > s1) and abs(sy - ty) < GAP for s0, s1, sy in spans + dots):
        ty -= 0.005
    lab_y[m] = ty; spans.append((x0, x1, ty))
for m in MODELS:
    x, y = pts[m]; ty = lab_y[m]
    ax.annotate(text_of(m), (x, y), xytext=(x * 1.12, ty),
                textcoords="data", fontsize=9.5, color=INK, va="center",
                arrowprops=dict(arrowstyle="-", color=INK2, lw=0.6, shrinkA=0, shrinkB=5) if abs(ty - y) > 0.004 else None)
ax.set_xscale("log")
xs = [p[0] for p in pts.values()]
ax.set_xlim(min(xs) / 1.6, max(xs) * 4.5)
ticks = [t for t in (1, 2, 5, 10, 20, 50, 100, 200, 500) if min(xs) / 1.6 <= t <= max(xs) * 4.5]
ax.set_xticks(ticks); ax.set_xticklabels([str(t) for t in ticks]); ax.xaxis.set_minor_locator(matplotlib.ticker.NullLocator())
ax.set_xlabel("minutes for one full pass of all 35 tasks (mean of 2 runs, log scale)")
ax.set_ylabel("tasks solved (pass@1)")
lo = min(p[1] for p in pts.values())
ax.yaxis.set_major_formatter(PercentFormatter(1.0, decimals=0)); ax.set_ylim(max(0, lo - 0.12), 1.03)
ax.set_yticks([t for t in np.arange(0, 1.001, 0.05) if t >= max(0, lo - 0.12)])
ax.set_title("Quality vs time to solution — up and to the left is better", loc="left")
for sp in ("top", "right"): ax.spines[sp].set_visible(False)
ax.grid(color=GRID, lw=0.8); ax.set_axisbelow(True); ax.tick_params(length=0)
legend(fig); fig.tight_layout(rect=(0, 0.06, 1, 1))
fig.savefig(os.path.join(OUT, "quality_vs_time.png"), dpi=160); plt.close(fig)

# 2. pass rate per suite, three small multiples, shared model order
fig, axes = plt.subplots(1, 3, figsize=(12, 1.4 + 0.5 * len(MODELS)), sharey=True)
ys = list(range(len(MODELS)))[::-1]
for ax, (suite, title) in zip(axes, SUITES):
    vals = [summary[m][suite]["pass_rate"] for m in MODELS]
    ax.barh(ys, vals, color=[col(m) for m in MODELS], height=0.62)
    for y, v, m in zip(ys, vals, MODELS):
        ax.text(v + 0.03, y, f"{v:.0%}", va="center", color=INK, fontsize=9.5)
    ax.set_yticks(ys); ax.set_yticklabels([lab(m) for m in MODELS])
    ax.set_xlim(0, 1.25); ax.xaxis.set_major_formatter(PercentFormatter(1.0)); ax.set_xticks([0, .5, 1])
    ax.set_title(title, loc="left", fontsize=11); clean(ax)
fig.suptitle("Tasks solved on the first try, by suite (2 runs each)", x=0.01, ha="left", fontweight="bold", color=INK)
legend(fig); fig.tight_layout(rect=(0, 0.1, 1, 1))
fig.savefig(os.path.join(OUT, "pass_rate.png"), dpi=160); plt.close(fig)

# 3. family heatmap (sequential blue)
cmap = LinearSegmentedColormap.from_list("blue", ["#eef4fc", "#9ec5f4", "#3987e5", "#1c5cab", "#0d366b"])
def heat(matrix, xlabels, title, fname, cell_text, width):
    fig, ax = plt.subplots(figsize=(width, 1.2 + 0.55 * len(MODELS)))
    ax.imshow(matrix, cmap=cmap, vmin=0, vmax=1, aspect="auto")
    for i in range(matrix.shape[0]):
        for j in range(matrix.shape[1]):
            v = matrix[i, j]
            ax.text(j, i, cell_text(i, j), ha="center", va="center", fontsize=8.5, color="white" if v > 0.6 else INK)
    ax.set_xticks(range(len(xlabels))); ax.set_xticklabels(xlabels, fontsize=8.5)
    ax.set_yticks(range(len(MODELS))); ax.set_yticklabels([lab(m) for m in MODELS])
    ax.tick_params(length=0)
    for sp in ax.spines.values(): sp.set_visible(False)
    ax.set_xticks(np.arange(-.5, len(xlabels)), minor=True); ax.set_yticks(np.arange(-.5, len(MODELS)), minor=True)
    ax.grid(which="minor", color=SURF, lw=2); ax.tick_params(which="minor", length=0)
    ax.set_title(title, loc="left"); fig.tight_layout(); fig.savefig(os.path.join(OUT, fname), dpi=160); plt.close(fig)
fams = list(FAM)
M = np.array([[summary[m]["families"][f] for f in fams] for m in MODELS])
def fam_txt(i, j):
    rs = sel(model=MODELS[i], family=fams[j]); return f"{M[i, j]:.0%}\n{sum(r['passed'] for r in rs)}/{len(rs)}"
heat(M, [FAM[f] for f in fams], "Pass rate by task family", "by_family.png", fam_txt, 10.5)

# 4. expert tier, task by task
xt = [t for t in tasks if t.startswith("X")]
E = np.array([[per_task[t][m]["passed"] / max(1, per_task[t][m]["attempts"]) for t in xt] for m in MODELS])
heat(E, [t.split("-", 1)[0] + "\n" + t.split("-", 1)[1].split("_")[0] for t in xt],
     "Expert tier, task by task (solved / attempts)", "expert_tasks.png",
     lambda i, j: f"{per_task[xt[j]][MODELS[i]]['passed']}/{per_task[xt[j]][MODELS[i]]['attempts']}", 13)

# 5. median seconds per task, by suite (log x), one row per model
fig, ax = plt.subplots(figsize=(10.5, 1.6 + 0.5 * len(MODELS)))
mark = {"base": "o", "hard": "s", "expert": "D"}
for k, m in enumerate(MODELS):
    y = len(MODELS) - 1 - k
    for suite, _ in SUITES:
        v = summary[m][suite]["median_s"]
        if v: ax.scatter([max(v, 0.3)], [y], marker=mark[suite], s=60, color=col(m), edgecolor=SURF, linewidth=1.5, zorder=3)
ax.set_xscale("log"); ax.set_yticks(range(len(MODELS))); ax.set_yticklabels([lab(m) for m in MODELS[::-1]])
ax.set_xticks([1, 3, 10, 30, 100, 300]); ax.set_xticklabels(["1 s", "3 s", "10 s", "30 s", "100 s", "300 s"])
ax.set_xlabel("median seconds per task (thinking + answer, wall clock; log scale)")
hs = [plt.Line2D([], [], marker=mark[s], ls="", ms=8, color=INK2) for s, _ in SUITES]
ax.legend(hs, [t for _, t in SUITES], loc="lower right", frameon=False, fontsize=9)
ax.set_title("Time to an answer, by suite", loc="left"); clean(ax)
legend(fig); fig.tight_layout(rect=(0, 0.07, 1, 1)); fig.savefig(os.path.join(OUT, "time_by_suite.png"), dpi=160); plt.close(fig)

# 6. tokens per task (local models only: the cloud runs report none)
loc = [m for m in MODELS if summary[m]["all"]["median_tokens"]]
fig, ax = plt.subplots(figsize=(10, 1.2 + 0.5 * len(loc)))
ys = list(range(len(loc)))[::-1]
vals = [summary[m]["all"]["median_tokens"] for m in loc]
ax.barh(ys, vals, color=[col(m) for m in loc], height=0.62)
for y, v in zip(ys, vals): ax.text(v + max(vals) * 0.015, y, f"{v:,.0f}", va="center", color=INK, fontsize=9.5)
ax.set_yticks(ys); ax.set_yticklabels([lab(m) for m in loc]); ax.set_xlim(0, max(vals) * 1.15)
ax.set_xlabel("median tokens generated per task (thinking + answer)")
ax.set_title("How much each local model thinks", loc="left"); clean(ax)
fig.tight_layout(); fig.savefig(os.path.join(OUT, "tokens.png"), dpi=160); plt.close(fig)
print("charts:", ", ".join(sorted(os.listdir(OUT))))
