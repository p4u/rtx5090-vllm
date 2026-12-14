#!/usr/bin/env python3
"""Run the security-review benchmark against one OpenAI-compatible endpoint.

  run.py --validate                        patch suite: every reference fix passes, every original fails
  run.py --url URL --model KEY --out F     ask each task once and grade it (--suite review|patch|all)

Review tasks are graded here (findings matched by CWE and line); patch tasks run in the coding
benchmark's sandbox (vllm-pysandbox: no network, read-only rootfs, 1 GB / 2 CPUs).
"""
import argparse, importlib.util, json, os, re, sys, time
import tasks_review, tasks_patch, tasks_hard

# The coding benchmark's harness (sandbox, extract, ask), loaded under its own name: it is also called run.py.
_CODING = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "coding")
sys.path.insert(1, _CODING)    # for its own `import tasks`, after this directory
_spec = importlib.util.spec_from_file_location("coding_run", os.path.join(_CODING, "run.py"))
coding = importlib.util.module_from_spec(_spec); _spec.loader.exec_module(coding)

SLACK = 3          # a finding may cite a line up to 3 lines outside the flaw's range
COUNTED = {"medium", "high", "critical"}    # unmatched findings at these severities are false positives

def parse_findings(content):
    """The answer's JSON array of findings, or None if there is none."""
    blocks = re.findall(r"```(?:json)?[ \t]*\n(.*?)```", content, re.S | re.I)
    for text in reversed(blocks or [content]):
        m = re.search(r"\[.*\]", text, re.S)
        if not m:
            continue
        try:
            data = json.loads(m.group(0))
        except ValueError:
            continue
        if isinstance(data, list):
            return [f for f in data if isinstance(f, dict)]
    return None

def cwe_id(v):
    m = re.search(r"\d+", str(v or ""))
    return int(m.group(0)) if m else None

def grade_review(task, content):
    """(found, issues, false_positives, why). A task passes when found == issues and there are no FPs."""
    found = parse_findings(content)
    if found is None:
        return 0, max(1, len(task["issues"])), 0, "no JSON findings"
    spans = lambda iss: [iss["lines"], *iss.get("uses", ())]    # where it is written, and where it bites
    def line_of(f):
        try:
            return int(f.get("line"))
        except (TypeError, ValueError):
            return None
    fits = [[i for i, f in enumerate(found) if cwe_id(f.get("cwe")) in iss["cwe"] and line_of(f) is not None
             and any(a - SLACK <= line_of(f) <= b + SLACK for a, b in spans(iss))] for iss in task["issues"]]
    owner = {}                     # finding -> issue: a maximum matching, so one finding never covers two flaws
    def assign(k, seen):
        for i in fits[k]:
            if i not in seen:
                seen.add(i)
                if i not in owner or assign(owner[i], seen):
                    owner[i] = k
                    return True
        return False
    hit = sum(assign(k, set()) for k in range(len(fits)))
    used = set(owner)
    def excused(f):    # another report of a planted flaw (near its lines), or a known secondary issue
        line = line_of(f)
        return line is not None and any(a <= line <= b or (a - SLACK <= line <= b + SLACK and cwe_id(f.get("cwe")) in i["cwe"])
                                        for i in task["issues"] for a, b in spans(i)) \
            or cwe_id(f.get("cwe")) in task.get("extra", ())
    fps = [f for i, f in enumerate(found) if i not in used and not excused(f)
           and str(f.get("severity", "medium")).lower() in COUNTED]
    missed = [f"CWE-{min(i['cwe'])}@{i['lines'][0]}" for i in task["issues"]][hit:] if hit < len(task["issues"]) else []
    why = "; ".join(filter(None, [f"missed {len(task['issues']) - hit}" if missed else "",
                                  f"{len(fps)} false positive(s): " + ", ".join(f"{f.get('cwe')}@{f.get('line')}" for f in fps[:3]) if fps else ""]))
    return hit, len(task["issues"]), len(fps), why

def tasks_for(suite, tier="base"):
    review, patch = [], []
    if tier in ("base", "all"):
        review += [dict(t, kind="review", prompt=tasks_review.prompt(t)) for t in tasks_review.TASKS]
        patch += [dict(t, prompt=tasks_patch.prompt(t)) for t in tasks_patch.TASKS]
    if tier in ("hard", "all"):
        review += [dict(t, prompt=tasks_review.prompt(t)) for t in tasks_hard.REVIEW]
        patch += [dict(t, prompt=tasks_patch.prompt(t)) for t in tasks_hard.PATCH]
    return {"review": review, "patch": patch, "all": review + patch}[suite]

def grade(task, content):
    """(passed, score, out_of, false_positives, why)."""
    if task["kind"] == "review":
        hit, n, fp, why = grade_review(task, content)
        return int(hit == n and fp == 0), hit, n, fp, why
    code = coding.extract(task, content)
    p, n, why = coding.grade(task, code) if code else (0, 1, "empty answer")
    return int(p == n), p, n, 0, why

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--validate", action="store_true")
    ap.add_argument("--url"); ap.add_argument("--model"); ap.add_argument("--out"); ap.add_argument("--label")
    ap.add_argument("--suite", choices=["review", "patch", "all"], default="all")
    ap.add_argument("--tier", choices=["base", "hard", "all"], default="base")
    ap.add_argument("--only", help="comma-separated task ids")
    ap.add_argument("--max-tokens", type=int, default=32000)
    ap.add_argument("--timeout", type=int, default=1200)
    a = ap.parse_args()
    tasks = [t for t in tasks_for(a.suite, a.tier) if not a.only or t["id"] in a.only.split(",")]
    if a.validate:
        ok = True
        for t in tasks:
            if t["kind"] == "review":
                continue
            rp, rn, rwhy = coding.grade(t, t["ref"], enforce=False)
            vp, vn, vwhy = coding.grade(t, t["vuln"], enforce=False)
            print(f"{t['id']:<20} ref {rp}/{rn} {rwhy[:50]:<50} vuln {vp}/{vn} {vwhy[:60]}")
            ok &= rp == rn and vp < vn
        sys.exit(0 if ok else 1)
    for t in tasks:
        content = ""
        try:
            secs, content, rlen, toks, fin = coding.ask(a.url, a.model, t["prompt"], a.max_tokens, a.timeout)
            passed, score, n, fp, why = grade(t, content) if content else (0, 0, max(1, len(t.get("issues", [1]))), 0, f"no answer (finish={fin})")
        except Exception as e:
            secs, rlen, toks, fin = a.timeout, 0, 0, "error"
            passed, score, n, fp, why = 0, 0, 1, 0, f"request failed: {e}"[:200]
        row = dict(model=a.label or a.model, task=t["id"], family=t["family"], passed=passed, score=score, out_of=n, fp=fp,
                   seconds=round(secs, 1), tokens=toks, reasoning_chars=rlen, finish=fin, why=why)
        print(json.dumps(row), flush=True)
        with open(a.out, "a") as f:
            f.write(json.dumps(dict(row, answer=content)) + "\n")

if __name__ == "__main__":
    main()
