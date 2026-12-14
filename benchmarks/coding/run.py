#!/usr/bin/env python3
"""Run the coding benchmark against one OpenAI-compatible endpoint.

  run.py --validate                      check every task's tests against its reference solution
  run.py --url URL --model KEY --out F   ask the model each task once (pass@1) and grade it

Answers run in the vllm-pysandbox image (no network, read-only rootfs, 1 GB / 2 CPUs).
Per task the result row holds: pass, tests passed / total, wall seconds to the
answer, completion tokens, reasoning characters, and the failure reason.
"""
import argparse, json, os, re, subprocess, sys, time, urllib.request
from tasks import TASKS as _BASE, SQL_SETUP
import tasks_hard, tasks_expert

SANDBOX = ["docker", "run", "--rm", "-i", "--network", "none", "--read-only", "--tmpfs", "/tmp",
           "--memory", "1g", "--cpus", "2", "--pids-limit", "128", "vllm-pysandbox", "python3", "-"]

def sandbox(script, timeout):
    try:
        p = subprocess.run(SANDBOX, input=script, capture_output=True, text=True, timeout=timeout)
        return p.stdout, p.stderr
    except subprocess.TimeoutExpired:
        return "", "SANDBOX TIMEOUT"

def ban_prelude(task):
    """Make the task's banned modules unimportable (sys.modules[name] = None makes
    `import name` raise ImportError), before the answer's code runs."""
    if not task.get("banned"):
        return ""
    return "import sys as __s\nfor __m in " + repr(task["banned"]) + ":\n    __s.modules[__m] = None\ndel __s, __m\n"

def grade_func(task, code, enforce=True):
    # `from __future__` must stay the file's first statement, so it goes above the prelude.
    fut = [l for l in code.splitlines() if l.startswith("from __future__ import")]
    code = "\n".join(l for l in code.splitlines() if l not in fut)
    script = "".join(l + "\n" for l in fut) + (ban_prelude(task) if enforce else "") + code + "\n\n__R=[]\n__T=" + repr(task["tests"]) + """
import traceback
for __t in __T:
    try:
        exec(__t, globals()); __R.append([1, ''])
    except BaseException as __e:
        __R.append([0, (type(__e).__name__ + ': ' + str(__e))[:160]])
print('@@RESULT@@' + __import__('json').dumps(__R))
"""
    out, err = sandbox(script, 120)
    m = re.search(r"@@RESULT@@(.*)", out)
    if not m:
        return 0, len(task["tests"]), (err.strip().splitlines() or ["no output"])[-1][:200]
    res = json.loads(m.group(1))
    fails = [r[1] for r in res if not r[0]]
    return sum(r[0] for r in res), len(res), (fails[0] if fails else "")

def stdio_expected(task):
    if "_expected" not in task:
        script = "import subprocess, json\nREF=" + repr(task["ref"]) + "\nINS=" + repr(task["inputs"]) + """
open('/tmp/ref.py','w').write(REF)
print('@@RESULT@@' + json.dumps([subprocess.run(['python3','/tmp/ref.py'], input=i, capture_output=True, text=True, timeout=60).stdout.split() for i in INS]))
"""
        out, err = sandbox(script, 600)
        task["_expected"] = json.loads(re.search(r"@@RESULT@@(.*)", out).group(1))
    return task["_expected"]

def grade_stdio(task, code):
    exp = stdio_expected(task)
    script = "import subprocess, json, time\nSOL=" + repr(code) + "\nINS=" + repr(task["inputs"]) + "\nEXP=" + repr(exp) + """
open('/tmp/sol.py','w').write(SOL); R=[]
for i, e in zip(INS, EXP):
    try:
        p = subprocess.run(['python3','/tmp/sol.py'], input=i, capture_output=True, text=True, timeout=6)
        ok = p.stdout.split() == e
        R.append([int(ok), '' if ok else ('wrong answer' if p.returncode == 0 else 'runtime error: ' + p.stderr.strip()[-120:])])
    except subprocess.TimeoutExpired:
        R.append([0, 'time limit (6 s)'])
print('@@RESULT@@' + json.dumps(R))
"""
    out, err = sandbox(script, 600)
    m = re.search(r"@@RESULT@@(.*)", out)
    if not m:
        return 0, len(task["inputs"]), (err.strip().splitlines() or ["no output"])[-1][:200]
    res = json.loads(m.group(1))
    fails = [r[1] for r in res if not r[0]]
    return sum(r[0] for r in res), len(res), (fails[0] if fails else "")

def grade_sql(task, sql):
    script = SQL_SETUP + "\nQ=" + repr(sql) + "\nREF=" + repr(task["ref"]) + "\nORD=" + repr(task.get("ordered", True)) + """
import json
def norm(rows):
    out = [tuple(round(v, 2) if isinstance(v, float) else v for v in r) for r in rows]
    return out if ORD else sorted(out, key=repr)
try:
    got = norm(db.execute(Q).fetchall()); want = norm(db.execute(REF).fetchall())
    print('@@RESULT@@' + json.dumps([[int(got == want), '' if got == want else f'result differs ({len(got)} rows vs {len(want)})']]))
except Exception as e:
    print('@@RESULT@@' + json.dumps([[0, 'SQL error: ' + str(e)[:150]]]))
"""
    out, err = sandbox(script, 60)
    m = re.search(r"@@RESULT@@(.*)", out)
    if not m:
        return 0, 1, (err.strip().splitlines() or ["no output"])[-1][:200]
    r = json.loads(m.group(1))[0]
    return r[0], 1, r[1]

def grade(task, code, enforce=True):
    if task["kind"] == "func":
        return grade_func(task, code, enforce)
    return {"stdio": grade_stdio, "sql": grade_sql}[task["kind"]](task, code)

def extract(task, content):
    lang = "sql" if task["kind"] == "sql" else "python"
    blocks = re.findall(r"```(?:" + lang + r"|py|sqlite)?[ \t]*\n(.*?)```", content, re.S | re.I)
    if blocks:
        return blocks[-1].strip()
    # An answer whose closing fence is missing: drop the opening fence line rather
    # than grading the fence as code (applied to every model alike).
    m = re.match(r"\s*```[\w+-]*[ \t]*\n(.*)", content, re.S)
    return (m.group(1) if m else content).strip()

REVIEW = ("Review your solution above for bugs: re-read the task, trace it on the examples and on edge cases "
          "(empty input, boundaries, large sizes, ties), and check the required output format. Then give the final, "
          "corrected solution in the same format as before (the complete code in one fenced block).")

def _post(url, body, timeout):
    hdr = {"Content-Type": "application/json"}
    if os.environ.get("BENCH_API_KEY"):    # env, not argv: keeps the key out of `ps`
        hdr["Authorization"] = "Bearer " + os.environ["BENCH_API_KEY"]
    req = urllib.request.Request(url.rstrip("/") + "/v1/chat/completions", json.dumps(body).encode(), hdr)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)

def ask(url, model, prompt, max_tokens, timeout, extra=None, system=None, review=False):
    msgs = ([{"role": "system", "content": system}] if system else []) + [{"role": "user", "content": prompt}]
    body = {"model": model, "messages": msgs, "max_tokens": max_tokens}
    body.update(extra or {})
    t0 = time.time()
    d = _post(url, body, timeout)
    m = d["choices"][0]["message"]
    content, rlen = m.get("content") or "", len(m.get("reasoning_content") or m.get("reasoning") or "")
    toks, fin = d.get("usage", {}).get("completion_tokens", 0), d["choices"][0].get("finish_reason")
    if review and content:    # second turn: the model checks and corrects its own answer (no execution)
        body["messages"] = msgs + [{"role": "assistant", "content": content}, {"role": "user", "content": REVIEW}]
        d = _post(url, body, timeout)
        m = d["choices"][0]["message"]
        if m.get("content"):
            content = m["content"]
        rlen += len(m.get("reasoning_content") or m.get("reasoning") or "")
        toks += d.get("usage", {}).get("completion_tokens", 0); fin = d["choices"][0].get("finish_reason")
    return time.time() - t0, content, rlen, toks, fin

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--validate", action="store_true")
    ap.add_argument("--url"); ap.add_argument("--model"); ap.add_argument("--out")
    ap.add_argument("--only", help="comma-separated task ids")
    ap.add_argument("--suite", choices=["base", "hard", "expert", "all"], default="base")
    ap.add_argument("--max-tokens", type=int, default=32000)
    ap.add_argument("--timeout", type=int, default=1200)
    ap.add_argument("--body", default="{}", help='extra JSON merged into each request, e.g. \'{"reasoning_effort": "xhigh"}\'')
    ap.add_argument("--system", help="system prompt sent with every task")
    ap.add_argument("--review", action="store_true", help="add a second turn asking the model to review and fix its answer")
    ap.add_argument("--label", help="model name written to the results (default: --model)")
    a = ap.parse_args()
    pool = {"base": _BASE, "hard": tasks_hard.TASKS, "expert": tasks_expert.TASKS,
            "all": _BASE + tasks_hard.TASKS + tasks_expert.TASKS}[a.suite]
    tasks = [t for t in pool if not a.only or t["id"] in a.only.split(",")]
    if a.validate:
        ok = True
        for t in tasks:
            t0 = time.time(); p, n, why = grade(t, t["ref"], enforce=False)
            print(f"{t['id']:<26} {p}/{n} {time.time() - t0:5.1f}s {why}"); ok &= p == n
            if t.get("cheat"):    # the library shortcut must fail once the banned imports are blocked
                cp, cn, cwhy = grade(t, t["cheat"])
                print(f"{'':<26} cheat {cp}/{cn} {cwhy[:60]}"); ok &= cp == 0
        sys.exit(0 if ok else 1)
    rows = []
    for t in tasks:
        content = ""
        try:
            secs, content, rlen, toks, fin = ask(a.url, a.model, t["prompt"].strip(), a.max_tokens, a.timeout, json.loads(a.body),
                                                 a.system, a.review)
            code = extract(t, content)
            p, n, why = grade(t, code) if code else (0, 1, "no answer (finish=%s)" % fin)
        except Exception as e:
            secs, rlen, toks, fin, p, n, why = a.timeout, 0, 0, "error", 0, 1, f"request failed: {e}"[:200]
        row = dict(model=a.label or a.model, task=t["id"], family=t["family"], passed=int(p == n), tests_passed=p, tests=n,
                   seconds=round(secs, 1), tokens=toks, reasoning_chars=rlen, finish=fin, why=why)
        rows.append(row)
        print(json.dumps(row), flush=True)
        row = dict(row, answer=content)
        with open(a.out, "a") as f:
            f.write(json.dumps(row) + "\n")

if __name__ == "__main__":
    main()
