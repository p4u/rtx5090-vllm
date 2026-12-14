#!/usr/bin/env python3
"""Aggregate results/[hard-]<key>-r<N>.jsonl into summary.json + charts (run inside the vllm-pysandbox
image, which has matplotlib): python3 analyze.py RESULTS_DIR OUT_DIR

Model labels and the engine colours are the coding benchmark's (colour = where a model runs;
every chart names each model directly).
"""
import json, glob, os, re, sys, statistics as st
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.ticker import PercentFormatter
import numpy as np
from matplotlib.colors import LinearSegmentedColormap

RES, OUT = sys.argv[1], sys.argv[2]
META = {
    "qwen4-uncensored":         dict(engine="Basalt", label="qwen4-uncensored"),
    "qwen4-uncensored-fast":    dict(engine="Basalt", label="qwen4-uncensored-fast"),
    "qwen38-uncensored-basalt": dict(engine="Basalt", label="qwen38-uncensored-basalt"),
    "qwen38-flash-next":        dict(engine="Basalt", label="qwen38-flash-next"),
    "defender":                 dict(engine="Basalt", label="defender"),
    "inkling2-mini":            dict(engine="Basalt", label="inkling2-mini"),
    "deepseek-uncensored":      dict(engine="Basalt", label="deepseek-uncensored"),
    "gemma4":                   dict(engine="vLLM", label="gemma4"),
    "gpt-oss":                  dict(engine="vLLM", label="gpt-oss"),
    "claude-sonnet-5.5":        dict(engine="Claude", label="Claude Sonnet 5.5"),
    "claude-haiku-5.5":         dict(engine="Claude", label="Claude Haiku 5.5"),
}
ENGINE_COLOR = {"Basalt": "#257de0", "vLLM": "#f47230", "Claude": "#00b894"}
ENGINE_NAME = {"Basalt": "RTX 5090 · Basalt", "vLLM": "RTX 5090 · vLLM", "Claude": "Anthropic cloud"}
INK, INK2, GRID, SURF = "#0b0b0b", "#52514e", "#e4e3df", "#fcfcfb"
plt.rcParams.update({"font.family": "DejaVu Sans", "font.size": 10, "axes.edgecolor": GRID, "axes.labelcolor": INK2,
                     "xtick.color": INK2, "ytick.color": INK2, "axes.titlecolor": INK, "axes.titleweight": "bold",
                     "axes.titlesize": 12, "figure.facecolor": SURF, "axes.facecolor": SURF, "savefig.facecolor": SURF})

rows = []
for f in sorted(glob.glob(os.path.join(RES, "*.jsonl"))):
    m = re.match(r"(hard-)?(.+)-r(\d+)\.jsonl$", os.path.basename(f))
    if not m:
        continue
    for line in open(f):
        r = json.loads(line); r.pop("answer", None); r["run"] = int(m.group(3))
        r["tier"] = "hard" if m.group(1) else "base"
        t = r["task"].removeprefix("H")
        r["suite"] = "patch" if t.startswith("P") else "clean" if t.startswith("C") else "review"
        rows.append(r)

def sel(**kw): return [r for r in rows if all(r[k] == v for k, v in kw.items())]
def rate(rs): return sum(r["passed"] for r in rs) / len(rs) if rs else float("nan")

def stats(rs):
    runs = sorted({r["run"] for r in rs})
    rev, cln, pat = [r for r in rs if r["suite"] == "review"], [r for r in rs if r["suite"] == "clean"], \
                    [r for r in rs if r["suite"] == "patch"]
    per_run = [sum(r["seconds"] for r in rs if r["run"] == k) for k in runs]
    toks = [r["tokens"] for r in rs if r.get("tokens")]
    return dict(runs=len(runs), attempts=len(rs), passed=sum(r["passed"] for r in rs), pass_rate=rate(rs),
                review=dict(passed=sum(r["passed"] for r in rev), attempts=len(rev), pass_rate=rate(rev),
                            found=sum(r["score"] for r in rev), planted=sum(r["out_of"] for r in rev),
                            recall=sum(r["score"] for r in rev) / max(1, sum(r["out_of"] for r in rev))),
                clean=dict(passed=sum(r["passed"] for r in cln), attempts=len(cln)),
                false_positives=sum(r["fp"] for r in rev + cln) / max(1, len(runs)),
                patch=dict(passed=sum(r["passed"] for r in pat), attempts=len(pat), pass_rate=rate(pat)),
                pass_time_min=st.mean(per_run) / 60 if per_run else None,
                median_s=st.median(r["seconds"] for r in rs), median_tokens=st.median(toks) if toks else None,
                errors=sum(r["finish"] == "error" for r in rs), capped=sum(r["finish"] == "length" for r in rs),
                failures=[dict(task=r["task"], run=r["run"], why=r["why"]) for r in rs if not r["passed"]])

TIERS = [t for t in ("hard", "base") if any(r["tier"] == t for r in rows)]
present = [m for m in META if sel(model=m)]
summary = {m: dict(META[m], **{t: stats(sel(model=m, tier=t)) for t in TIERS if sel(model=m, tier=t)}) for m in present}
RANK = TIERS[0]    # models are ordered by the hard tier when it exists
MODELS = sorted([m for m in present if RANK in summary[m]],
                key=lambda m: (-summary[m][RANK]["pass_rate"], summary[m][RANK]["pass_time_min"]))
def order_key(t):
    k = t.removeprefix("H")
    return t.startswith("H"), "RCP".index(k[0] if k[0] in "CP" else "R"), int(re.search(r"(\d+)", t).group(1))
tasks = sorted({r["task"] for r in rows}, key=order_key)
per_task = {t: {m: dict(passed=sum(r["passed"] for r in sel(model=m, task=t)), attempts=len(sel(model=m, task=t)))
                for m in MODELS} for t in tasks}
os.makedirs(OUT, exist_ok=True)
json.dump(dict(models=summary, order=MODELS, tasks=per_task), open(os.path.join(OUT, "summary.json"), "w"), indent=1)

col = lambda m: ENGINE_COLOR[META[m]["engine"]]
lab = lambda m: META[m]["label"]
def legend(ax, **kw):
    from matplotlib.patches import Patch
    engines = [e for e in ENGINE_COLOR if any(META[m]["engine"] == e for m in MODELS)]
    ax.legend(handles=[Patch(color=ENGINE_COLOR[e], label=ENGINE_NAME[e]) for e in engines], frameon=False, **kw)
def tidy(ax, axis="x"):
    for s in ("top", "right", "left" if axis == "x" else "bottom"):
        ax.spines[s].set_visible(False)
    ax.grid(axis=axis, color=GRID, lw=0.8); ax.set_axisbelow(True)

def place_labels(fig, ax, pts):
    """Label each dot at the first of several spots around it that overlaps no other label or dot."""
    fig.canvas.draw(); r = fig.canvas.get_renderer()
    dots = [ax.transData.transform((x, y)) for x, y, _ in pts]
    boxes = []
    for (x, y, m), (dx, dy) in zip(pts, dots):
        for ox, oy, ha in ((9, 0, "left"), (-9, 0, "right"), (9, 11, "left"), (9, -11, "left"),
                           (-9, 11, "right"), (-9, -11, "right"), (0, 15, "center"), (0, -15, "center")):
            t = ax.annotate(lab(m), (x, y), xytext=(ox, oy), textcoords="offset points", fontsize=9, color=INK,
                            ha=ha, va="center")
            bb = t.get_window_extent(r).expanded(1.04, 1.15)
            hit = any(bb.overlaps(b) for b in boxes) or any(
                bb.x0 - 5 <= px <= bb.x1 + 5 and bb.y0 - 5 <= py <= bb.y1 + 5 for px, py in dots)
            if not hit:
                boxes.append(bb); break
            t.remove()
        else:
            t = ax.annotate(lab(m), (x, y), xytext=(9, 0), textcoords="offset points", fontsize=9, color=INK, va="center")
            boxes.append(t.get_window_extent(r))

def hbars(ax, vals, fmt, xmax):
    y = np.arange(len(MODELS))[::-1]
    ax.barh(y, vals, height=0.62, color=[col(m) for m in MODELS], edgecolor=SURF, linewidth=2)
    for yi, v in zip(y, vals):
        ax.text(v + xmax * 0.015, yi, fmt(v), va="center", fontsize=9, color=INK)
    ax.set_xlim(0, xmax * 1.12); tidy(ax); ax.tick_params(axis="y", length=0)
    return y

def n_tasks(tier, suite):
    return len({r["task"] for r in rows if r["tier"] == tier and r["suite"] == suite})

# 1. Pass rate: the base tier overall, then the hard tier by suite; same model order.
panels = ([("base", None, f"Base tier: all {sum(n_tasks('base', x) for x in ('review', 'clean', 'patch'))} tasks")]
          if "base" in TIERS else []) + \
         ([("hard", "review", f"Hard: every flaw, no false alarm ({n_tasks('hard', 'review')})"),
           ("hard", "clean", f"Hard: clean code ({n_tasks('hard', 'clean')})"),
           ("hard", "patch", f"Hard: patch passes attacks ({n_tasks('hard', 'patch')})")] if "hard" in TIERS else [])
fig, axes = plt.subplots(1, len(panels), figsize=(4.3 * len(panels) + 1.5, 0.42 * len(MODELS) + 1.6), sharey=True)
axes = np.atleast_1d(axes)
for ax, (tier, suite, title) in zip(axes, panels):
    vals = [rate([r for r in sel(model=m, tier=tier) if suite is None or r["suite"] == suite]) for m in MODELS]
    y = hbars(ax, vals, lambda v: f"{v:.0%}", 1)
    ax.xaxis.set_major_formatter(PercentFormatter(1, decimals=0)); ax.set_xticks([0, .5, 1])
    ax.set_title(title, loc="left", fontsize=11)
axes[0].set_yticks(y, [lab(m) for m in MODELS])
legend(fig, loc="lower center", ncol=3, fontsize=9, bbox_to_anchor=(0.5, 0))
fig.suptitle("Security review: tasks passed (2 runs each)", x=0.01, ha="left", fontweight="bold", color=INK)
fig.tight_layout(rect=(0, 0.05, 1, 1)); fig.savefig(os.path.join(OUT, "pass_rate.png"), dpi=130); plt.close(fig)

# 2. Planted flaws found and false alarms per run on the ranking tier, side by side.
fig, axes = plt.subplots(1, 2, figsize=(11, 0.42 * len(MODELS) + 1.6), sharey=True)
rec = [summary[m][RANK]["review"]["recall"] for m in MODELS]
fps = [summary[m][RANK]["false_positives"] for m in MODELS]
planted = summary[MODELS[0]][RANK]["review"]["planted"] // max(1, summary[MODELS[0]][RANK]["runs"])
y = hbars(axes[0], rec, lambda v: f"{v:.0%}", 1)
axes[0].xaxis.set_major_formatter(PercentFormatter(1, decimals=0)); axes[0].set_xticks([0, .5, 1])
axes[0].set_title(f"{RANK.capitalize()} tier: planted flaws found ({planted} per run)", loc="left", fontsize=11)
hbars(axes[1], fps, lambda v: f"{v:g}", max(fps + [1]))
axes[1].set_title("False alarms per run (fewer is better)", loc="left", fontsize=11)
axes[0].set_yticks(y, [lab(m) for m in MODELS])
legend(fig, loc="lower center", ncol=3, fontsize=9, bbox_to_anchor=(0.5, 0))
fig.tight_layout(rect=(0, 0.05, 1, 1)); fig.savefig(os.path.join(OUT, "recall_vs_false_alarms.png"), dpi=130); plt.close(fig)

# 3. Task by task, one heatmap per tier: attempts passed.
seq = LinearSegmentedColormap.from_list("seq", ["#eef3fb", "#257de0", "#0b3d7a"])
for tier in TIERS:
    tl = [t for t in tasks if t.startswith("H") == (tier == "hard")]
    fig, ax = plt.subplots(figsize=(0.62 * len(MODELS) + 3, 0.3 * len(tl) + 1.8))
    mat = np.array([[per_task[t][m]["passed"] / max(1, per_task[t][m]["attempts"]) for m in MODELS] for t in tl])
    ax.imshow(mat, cmap=seq, vmin=0, vmax=1, aspect="auto")
    for i, t in enumerate(tl):
        for j, m in enumerate(MODELS):
            c = per_task[t][m]
            ax.text(j, i, f"{c['passed']}/{c['attempts']}" if c["attempts"] else "–", ha="center", va="center",
                    fontsize=7.5, color="white" if mat[i, j] > 0.6 else INK)
    ax.set_xticks(range(len(MODELS)), [lab(m) for m in MODELS], rotation=40, ha="right", fontsize=8.5)
    ax.set_yticks(range(len(tl)), tl, fontsize=8.5)
    for sp in ax.spines.values():
        sp.set_visible(False)
    ax.set_title(f"{tier.capitalize()} tier, task by task (attempts passed)", loc="left")
    fig.tight_layout(); fig.savefig(os.path.join(OUT, "tasks.png" if tier == "base" else "tasks_hard.png"), dpi=130)
    plt.close(fig)

# 4. Quality vs time for one full pass of the ranking tier (log x).
fig, ax = plt.subplots(figsize=(9, 5.5))
pts = [(summary[m][RANK]["pass_time_min"], summary[m][RANK]["pass_rate"], m) for m in MODELS]
for x, yv, m in pts:
    ax.scatter(x, yv, s=90, color=col(m), edgecolor=SURF, linewidth=2, zorder=3)
ax.set_xscale("log"); ax.xaxis.set_minor_locator(matplotlib.ticker.NullLocator())
ticks = [t for t in (0.5, 1, 2, 5, 10, 20, 50, 100, 200) if min(p[0] for p in pts) / 1.5 <= t <= max(p[0] for p in pts) * 1.5]
ax.set_xticks(ticks, [f"{t:g} min" for t in ticks])
ax.set_xlim(min(p[0] for p in pts) / 1.5, max(p[0] for p in pts) * 3)
lo = np.floor((min(p[1] for p in pts) - 0.03) * 10) / 10
ax.yaxis.set_major_formatter(PercentFormatter(1, decimals=0)); ax.set_yticks(np.arange(lo, 1.001, 0.1))
ax.set_ylim(lo, 1.02)
n = summary[MODELS[0]][RANK]["attempts"] // max(1, summary[MODELS[0]][RANK]["runs"])
ax.set_xlabel(f"minutes for one pass of the {n} {RANK}-tier tasks"); ax.set_ylabel("tasks passed")
ax.set_title(f"Security review ({RANK} tier): quality vs time", loc="left"); tidy(ax, "both")
place_labels(fig, ax, pts)
legend(ax, loc="lower right", fontsize=8)
fig.tight_layout(); fig.savefig(os.path.join(OUT, "quality_vs_time.png"), dpi=130); plt.close(fig)
print("charts:", ", ".join(sorted(os.listdir(OUT))))
