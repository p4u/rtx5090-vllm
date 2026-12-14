#!/usr/bin/env python3
"""Re-grade every stored answer in results/*.jsonl with the current grader and tests;
prints every row whose verdict changes."""
import glob, json, os
import run

BY_ID = {t["id"]: t for t in run.tasks_for("all", "all")}
for f in sorted(glob.glob(os.path.join(os.path.dirname(os.path.abspath(__file__)), "results", "*.jsonl"))):
    rows = [json.loads(l) for l in open(f)]
    changed = False
    for r in rows:
        if not r.get("answer"):
            continue
        passed, score, n, fp, why = run.grade(BY_ID[r["task"]], r["answer"])
        if (passed, score, n, fp) != (r["passed"], r["score"], r["out_of"], r["fp"]):
            print(f"{os.path.basename(f):<34} {r['task']:<20} {r['score']}/{r['out_of']} fp={r['fp']} -> {score}/{n} fp={fp}  {why[:60]}")
            r.update(passed=passed, score=score, out_of=n, fp=fp, why=why)
            changed = True
    if changed:
        with open(f, "w") as fh:
            fh.writelines(json.dumps(x) + "\n" for x in rows)
print("regrade done")
