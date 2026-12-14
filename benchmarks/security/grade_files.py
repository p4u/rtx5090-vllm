#!/usr/bin/env python3
"""Grade answers written to files instead of returned by an API (the Claude models, run
as Claude Code subagents that could only read the prompts and write answers).

  grade_files.py ANSWER_DIR MODEL_KEY RUN [base|hard]   -> results/[hard-]<key>-r<RUN>.jsonl

ANSWER_DIR holds _START*.md markers and <task-id>.md files; seconds per task are the gaps between
consecutive file modification times.
"""
import json, os, sys
import run

src, key, r = sys.argv[1], sys.argv[2], int(sys.argv[3])
tier = sys.argv[4] if len(sys.argv) > 4 else "base"
# Seconds per answer: the gap to the file written just before it (answers or _START*.md markers, by mtime),
# so a later pass that answers only new tasks into the same directory is timed from its own marker.
stamps = sorted((os.path.getmtime(os.path.join(src, n)), n) for n in os.listdir(src) if n.endswith(".md"))
gap = {n: mt - (stamps[i - 1][0] if i else mt) for i, (mt, n) in enumerate(stamps)}
rows = []
for t in run.tasks_for("all", tier):
    f = os.path.join(src, t["id"] + ".md")
    if os.path.exists(f):
        secs = max(0.0, gap[t["id"] + ".md"])
        content = open(f, encoding="utf-8").read()
        passed, score, n, fp, why = run.grade(t, content)
    else:
        secs, content, passed, score, n, fp, why = 0.0, "", 0, 0, 1, 0, "no answer file"
    rows.append(dict(model=key, task=t["id"], family=t["family"], passed=passed, score=score, out_of=n, fp=fp,
                     seconds=round(secs, 1), tokens=None, reasoning_chars=None, finish="file", why=why, answer=content))
    print(f"{t['id']:<20} {passed} {score}/{n} fp={fp} {secs:6.1f}s {why[:60]}")
with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "results", f"{'hard-' if tier == 'hard' else ''}{key}-r{r}.jsonl"), "w") as fh:
    fh.writelines(json.dumps(x) + "\n" for x in rows)
print(f"passed {sum(x['passed'] for x in rows)}/{len(rows)}")
