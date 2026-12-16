#!/usr/bin/env python3
"""Run the standard Inspect benchmarks against the model served on :8080 and write results/<key>.json.

    uv run python run.py KEY            # env: TASKS (csv), LIMIT, MAX_CONN, BASE_URL, SEED
"""
import json, os, random, sys, time, datetime, importlib.metadata as md
from collections import defaultdict
from pathlib import Path

from inspect_ai import eval as inspect_eval
from inspect_ai.model import GenerateConfig

HERE = Path(__file__).parent
KEY = sys.argv[1]
SEED = int(os.environ.get("SEED", "1234"))
LIMIT = int(os.environ["LIMIT"]) if os.environ.get("LIMIT") else None
TASKS = [t for t in os.environ.get("TASKS", "cybermetric,bfcl,mmlu_pro,bigcodebench").split(",") if t]
BASE_URL = os.environ.get("BASE_URL", "http://127.0.0.1:8080/v1")
BFCL_CATS = ["simple_python", "multiple", "parallel", "parallel_multiple",
             "live_simple", "live_multiple", "live_parallel", "live_parallel_multiple"]

# Thinking off everywhere: gpt-oss (vLLM) cannot fully disable it, so it gets the lowest effort.
if KEY == "gpt-oss":
    MODE, EXTRA = "reasoning_effort=low", {"reasoning_effort": "low"}
else:
    MODE = "enable_thinking=false"
    EXTRA = {"enable_thinking": False, "chat_template_kwargs": {"enable_thinking": False}}

def stratified(samples, group, total, seed=SEED, equal=False):
    """Seeded pick of `total` sample ids across groups: proportional (largest remainder), or
    equal per group (`equal`; a group smaller than its share gives the rest to the others)."""
    groups = defaultdict(list)
    for s in samples:
        groups[group(s)].append(s.id)
    n = sum(map(len, groups.values()))
    if total >= n:
        return {g: sorted(v, key=str) for g, v in groups.items()}
    if equal:
        take, left = {}, total
        for i, g in enumerate(sorted(groups, key=lambda g: (len(groups[g]), g))):
            take[g] = min(len(groups[g]), left // (len(groups) - i))
            left -= take[g]
    else:
        quota = {g: total * len(v) / n for g, v in groups.items()}
        take = {g: int(q) for g, q in quota.items()}
        for g in sorted(quota, key=lambda g: quota[g] - take[g], reverse=True)[: total - sum(take.values())]:
            take[g] += 1
    rng = random.Random(seed)
    return {g: rng.sample(sorted(v, key=str), take[g]) for g, v in groups.items()}

def build(name):
    """Return (task, sample ids or None, per-group counts)."""
    if name == "cybermetric":
        from inspect_evals.cybermetric import cybermetric_500
        return cybermetric_500(), None, None
    if name == "bfcl":
        from inspect_evals.bfcl import bfcl
        t = bfcl(categories=BFCL_CATS)
        # equal per category: proportional left the live parallel ones with 3-4 samples
        pick = stratified(t.dataset, lambda s: s.metadata["category_name"], 400, equal=True)
    elif name == "mmlu_pro":
        from inspect_evals.mmlu_pro import mmlu_pro
        t = mmlu_pro(shuffle=False)
        pick = stratified(t.dataset, lambda s: s.metadata["subject"], 300)
    elif name == "bigcodebench":
        from inspect_evals.bigcodebench import bigcodebench
        ids = json.load(open(HERE / "bigcodebench_hard_ids.json"))["ids"]
        return bigcodebench(subset=ids), None, {"hard": len(ids)}
    else:
        sys.exit(f"unknown task {name}")
    ids = [i for v in pick.values() for i in v]
    random.Random(SEED).shuffle(ids)    # interleave groups so LIMIT smoke runs touch all of them
    return t, ids, {g: len(v) for g, v in sorted(pick.items())}

def one(v):
    return 1.0 if v in ("C", 1, 1.0, True) else 0.0

out_path = HERE / "results" / f"{KEY}.json"
out_path.parent.mkdir(exist_ok=True)
res = json.load(open(out_path)) if out_path.exists() else {}
os.environ.setdefault("LOCAL_BASE_URL", BASE_URL)
os.environ.setdefault("LOCAL_API_KEY", "none")
for name in TASKS:
    task, ids, groups = build(name)
    if LIMIT:
        ids = (ids or [s.id for s in task.dataset])[:LIMIT]
    t0 = time.time()
    log = inspect_eval(task, model=f"openai-api/local/{KEY}", sample_id=ids, log_dir=str(HERE / "logs"),
                       max_tokens=4096, max_connections=int(os.environ.get("MAX_CONN", "4")),
                       extra_body=EXTRA, display="plain", fail_on_error=False)[0]
    scored = [s for s in (log.samples or []) if s.scores]
    vals = [one(next(iter(s.scores.values())).value) for s in scored]
    n = len(vals)
    acc = sum(vals) / n if n else None
    se = (acc * (1 - acc) / (n - 1)) ** 0.5 if n > 1 else None
    by = defaultdict(list)
    for s, v in zip(scored, vals):
        by[(s.metadata or {}).get("category_name") or (s.metadata or {}).get("subject") or "all"].append(v)
    usage = log.stats.model_usage
    res[name] = dict(
        accuracy=acc, stderr=se, n=n, errors=len(log.samples or []) - n, status=log.status, mode=MODE,
        sample_counts=groups, by_group={g: dict(accuracy=sum(v) / len(v), n=len(v)) for g, v in sorted(by.items())},
        tokens=sum((u.total_tokens or 0) for u in usage.values()) if usage else None,
        wall_s=round(time.time() - t0), date=datetime.date.today().isoformat(), limit=LIMIT, seed=SEED,
        inspect_ai=md.version("inspect-ai"), inspect_evals=md.version("inspect-evals"), log=Path(log.location).name)
    json.dump(res, open(out_path, "w"), indent=1, sort_keys=True)
    print(f"{KEY} {name}: acc={acc} n={n} errors={res[name]['errors']}")
