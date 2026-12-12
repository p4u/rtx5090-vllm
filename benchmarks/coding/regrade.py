#!/usr/bin/env python3
"""Re-grade every stored answer in results/*.jsonl with the current extractor and
tests (rows without a stored answer — the first runs before answers were kept —
are left as recorded). Prints every row whose verdict changes."""
import glob, json, os
import run
from tasks import TASKS as BASE
from tasks_hard import TASKS as HARD
from tasks_expert import TASKS as EXPERT

BY_ID = {t["id"]: t for t in BASE + HARD + EXPERT}
here = os.path.dirname(os.path.abspath(__file__))
for f in sorted(glob.glob(os.path.join(here, "results", "*.jsonl"))):
    rows = [json.loads(l) for l in open(f)]
    changed = False
    for r in rows:
        if not r.get("answer"):
            continue
        t = BY_ID[r["task"]]
        code = run.extract(t, r["answer"])
        p, n, why = run.grade(t, code) if code else (0, 1, "empty answer")
        if int(p == n) != r["passed"] or p != r["tests_passed"]:
            print(f"{os.path.basename(f):<40} {r['task']:<26} {r['tests_passed']}/{r['tests']} -> {p}/{n}  {why[:60]}")
            r.update(passed=int(p == n), tests_passed=p, tests=n, why=why)
            changed = True
    if changed:
        with open(f, "w") as fh:
            fh.writelines(json.dumps(x) + "\n" for x in rows)
print("regrade done")
