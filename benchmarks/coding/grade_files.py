#!/usr/bin/env python3
"""Grade answers that were written to files instead of returned by an API —
used for the Claude models, which ran as Claude Code subagents (no tool use,
no code execution; one answer file per task, written as soon as it was done).

  grade_files.py ANSWER_DIR MODEL_KEY RUN

ANSWER_DIR holds _START.md and <task-id>.md files. Seconds per task are the
gaps between consecutive file modification times (the first task counts from
_START.md), i.e. thinking + writing time as the agent experienced it.
Writes results/<key>-r<RUN>.jsonl, results/hard-<key>-r<RUN>.jsonl and
results/expert-<key>-r<RUN>.jsonl.
"""
import json, os, sys
import run
from tasks import TASKS as BASE
from tasks_hard import TASKS as HARD
from tasks_expert import TASKS as EXPERT

src, key, r = sys.argv[1], sys.argv[2], int(sys.argv[3])
order = BASE + HARD + EXPERT
prev = os.path.getmtime(os.path.join(src, "_START.md"))
rows = {"base": [], "hard": [], "expert": []}
for t in order:
    f = os.path.join(src, t["id"] + ".md")
    if os.path.exists(f):
        mt = os.path.getmtime(f); secs = max(0.0, mt - prev); prev = mt
        content = open(f, encoding="utf-8").read()
        code = run.extract(t, content)
        p, n, why = run.grade(t, code) if code else (0, 1, "empty answer")
    else:
        secs, content, p, n, why = 0.0, "", 0, 1, "no answer file"
    row = dict(model=key, task=t["id"], family=t["family"], passed=int(p == n), tests_passed=p, tests=n,
               seconds=round(secs, 1), tokens=None, reasoning_chars=None, finish="file", why=why, answer=content)
    rows["hard" if t["family"] == "H" else "expert" if t["family"] == "X" else "base"].append(row)
    print(f"{t['id']:<26} {p}/{n} {secs:7.1f}s {why[:60]}")
for suite, rs in rows.items():
    out = os.path.join(os.path.dirname(__file__) or ".", "results", f"{'' if suite == 'base' else suite + '-'}{key}-r{r}.jsonl")
    with open(out, "w") as fh:
        fh.writelines(json.dumps(x) + "\n" for x in rs)
print(" | ".join(f"{s} {sum(x['passed'] for x in rs)}/{len(rs)}" for s, rs in rows.items()))
