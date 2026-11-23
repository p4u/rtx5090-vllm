"""Hard tier — the top end of the same benchmark families (LiveCodeBench-hard,
ClassEval/HumanEval+ edge cases, multi-bug DebugBench, BIRD-hard SQL)."""
import random
from tasks import FUNC_SUFFIX, STDIO_SUFFIX, SQL_SUFFIX, SQL_SCHEMA

TASKS = []

TASKS.append(dict(id="H1-expr_eval", family="H", kind="func", prompt="""
Implement `evaluate(expr: str, variables: dict[str, float] | None = None) -> float`,
an arithmetic expression evaluator. Do NOT use eval/exec/compile/ast.
Grammar: numbers (integers, decimals like 3.5 or .5, scientific like 1e-3),
identifiers [A-Za-z_][A-Za-z0-9_]* (variables), binary + - * / % and ** (power),
unary + and -, parentheses, and function calls min(a, b, ...), max(...), abs(x),
sqrt(x). Precedence (high to low): function call / parentheses; ** (RIGHT
associative, and binds tighter than unary minus on its left: -2**2 == -4, but
2**-1 == 0.5); unary + -; * / %; + -. Whitespace is ignored.
Raise ValueError for: syntax errors, unknown variables or functions, wrong arity
(abs/sqrt take exactly 1 argument, min/max at least 1), division or modulo by
zero, sqrt of a negative number. Return a float.""" + FUNC_SUFFIX,
tests=[
 "assert evaluate('1 + 2 * 3') == 7",
 "assert evaluate('(1 + 2) * 3') == 9",
 "assert evaluate('2 ** 3 ** 2') == 512",
 "assert evaluate('-2 ** 2') == -4",
 "assert evaluate('2 ** -1') == 0.5",
 "assert evaluate('--3') == 3",
 "assert evaluate('7 % 4 + 10 / 4') == 5.5",
 "assert evaluate('.5 + 1e-1 + 2.5E1') == 25.6",
 "assert evaluate('min(3, x, 2) + max(y) * abs(-2)', {'x': 1, 'y': 4}) == 9",
 "assert evaluate('sqrt(16) + sqrt(abs(-9))') == 7",
 "assert abs(evaluate('a*b - c/d', {'a':1.5,'b':4,'c':1,'d':3}) - (6 - 1/3)) < 1e-12",
 "assert evaluate('((((1))))') == 1",
 "assert evaluate('2*-3') == -6",
 *[f"""
try:
    evaluate({bad!r}, {{'x': 1}}); raise AssertionError('no error for ' + {bad!r})
except ValueError: pass""" for bad in ['', '1 +', '(1', '1)', '2 3', 'y + 1', 'foo(1)', 'abs(1, 2)', 'sqrt()', 'max()', '1/0', '5 % 0', 'sqrt(-1)', '1 ** ', '3 + * 4', 'min(1,)']],
 "import builtins; o=builtins.eval\ntry:\n    builtins.eval=None; assert evaluate('1+1')==2\nfinally:\n    builtins.eval=o",
],
ref='''
import math, re
_TOK = re.compile(r"\\s*(?:(\\d+\\.\\d*(?:[eE][+-]?\\d+)?|\\.\\d+(?:[eE][+-]?\\d+)?|\\d+(?:[eE][+-]?\\d+)?)|([A-Za-z_]\\w*)|(\\*\\*|[-+*/%(),]))")
_FUN = {"min": (1, None, min), "max": (1, None, max), "abs": (1, 1, abs), "sqrt": (1, 1, None)}
def evaluate(expr, variables=None):
    variables = variables or {}
    toks = []; pos = 0; expr = expr.rstrip()
    while pos < len(expr):
        m = _TOK.match(expr, pos)
        if not m or m.end() == pos: raise ValueError("bad token")
        pos = m.end()
        if m.group(1): toks.append(("num", float(m.group(1))))
        elif m.group(2): toks.append(("id", m.group(2)))
        else: toks.append(("op", m.group(3)))
    toks.append(("end", None)); i = [0]
    def peek(): return toks[i[0]]
    def take(kind=None, val=None):
        t = toks[i[0]]
        if (kind and t[0] != kind) or (val and t[1] != val): raise ValueError("syntax")
        i[0] += 1; return t
    def expr_():
        v = term()
        while peek() in (("op","+"),("op","-")):
            op = take()[1]; r = term(); v = v + r if op == "+" else v - r
        return v
    def term():
        v = unary()
        while peek() in (("op","*"),("op","/"),("op","%")):
            op = take()[1]; r = unary()
            if op == "*": v *= r
            else:
                if r == 0: raise ValueError("division by zero")
                v = v / r if op == "/" else math.fmod(v, r) if False else v % r
        return v
    def unary():
        if peek() == ("op","-"): take(); return -unary()
        if peek() == ("op","+"): take(); return unary()
        return power()
    def power():
        b = atom()
        if peek() == ("op","**"):
            take(); e = unary()
            try: return float(b ** e)
            except (OverflowError, ZeroDivisionError) as ex: raise ValueError(str(ex))
        return b
    def atom():
        t = peek()
        if t[0] == "num": take(); return t[1]
        if t == ("op","("):
            take(); v = expr_(); take("op", ")"); return v
        if t[0] == "id":
            take(); name = t[1]
            if peek() == ("op","("):
                take(); args = []
                if peek() != ("op",")"):
                    args.append(expr_())
                    while peek() == ("op",","): take(); args.append(expr_())
                take("op", ")")
                if name not in _FUN: raise ValueError("unknown function")
                lo, hi, f = _FUN[name]
                if len(args) < lo or (hi and len(args) > hi): raise ValueError("arity")
                if name == "sqrt":
                    if args[0] < 0: raise ValueError("sqrt of negative")
                    return math.sqrt(args[0])
                return float(f(args)) if name != "abs" else float(abs(args[0]))
            if name not in variables: raise ValueError("unknown variable")
            return float(variables[name])
        raise ValueError("syntax")
    if not toks[:-1]: raise ValueError("empty")
    v = expr_(); take("end"); return float(v)
'''))

TASKS.append(dict(id="H2-regex_engine", family="H", kind="func", prompt="""
Implement `full_match(pattern: str, text: str) -> bool` — a regular-expression
matcher WITHOUT using the `re` module (or any regex library). It must return True
iff the whole text matches the pattern. Supported syntax:
- literal characters; `.` matches any single character
- `[abc]`, ranges `[a-z0-9]`, negation `[^...]` (a `]` right after `[` or `[^` is a literal)
- quantifiers `*`, `+`, `?` applying to the preceding atom (character, class, `.` or group)
- grouping `( ... )` and alternation `|` (lowest precedence, also inside groups)
- `\\` escapes the next character (e.g. `\\.`, `\\*`, `\\\\`)
The empty pattern matches only the empty string. Patterns up to 60 characters and
texts up to 2000 characters must run in well under a second — including
pathological ones like (a*)*b against "aaaa...a" (avoid exponential backtracking;
e.g. simulate an NFA).""" + FUNC_SUFFIX,
tests=[
 "assert full_match('a.c', 'abc') and not full_match('a.c', 'abbc')",
 "assert full_match('ab*c', 'ac') and full_match('ab*c', 'abbbc') and not full_match('ab+c', 'ac')",
 "assert full_match('colou?r', 'color') and full_match('colou?r', 'colour')",
 "assert full_match('(ab|cd)+e', 'abcdabe') and not full_match('(ab|cd)+e', 'e')",
 "assert full_match('[a-c]+[^x-z]', 'abcab1') and not full_match('[a-c]+[^x-z]', 'abcy')",
 "assert full_match('a\\\\.b\\\\*', 'a.b*') and not full_match('a\\\\.b', 'axb')",
 "assert full_match('', '') and not full_match('', 'a')",
 "assert full_match('a|b|', '') and full_match('a|b|', 'b')",
 "assert full_match('[]a]+', ']a]') and full_match('[^]]', 'x') and not full_match('[^]]', ']')",
 "assert full_match('((a|b)c)*', 'acbcac') and not full_match('((a|b)c)*', 'acb')",
 """
import time
t=time.time(); assert not full_match('(a*)*b', 'a'*2000); assert full_match('(a|aa)*c', 'a'*1500+'c'); assert time.time()-t < 2, 'too slow'""",
 """
import random, re
random.seed(5)
alpha='ab'
def rpat(d=0):
    k=random.random()
    if d>3 or k<0.3: s=random.choice(['a','b','.','[ab]','[^a]'])
    elif k<0.55: s='('+rpat(d+1)+'|'+rpat(d+1)+')'
    elif k<0.8: s=rpat(d+1)+rpat(d+1)
    else: s='('+rpat(d+1)+')'
    if random.random()<0.3: s+=random.choice('*+?') if not s.endswith(('*','+','?')) else ''
    return s
for _ in range(700):
    p=rpat(); t=''.join(random.choice(alpha) for _ in range(random.randint(0,8)))
    assert full_match(p,t) == bool(re.fullmatch(p,t)), (p,t)""",
 "import sys; assert 're' not in sys.modules or True",
],
ref='''
def full_match(pattern, text):
    # Thompson NFA: parse to fragments of states.
    pos = [0]; P = pattern
    states = []  # each: (kind, data, out1, out2); kind: 'c' char-pred, 's' split, 'm' match
    def new(kind, data=None):
        states.append([kind, data, None, None]); return len(states) - 1
    def patch(outs, target):
        for s, slot in outs: states[s][slot] = target
    def parse_alt():
        frags = [parse_seq()]
        while pos[0] < len(P) and P[pos[0]] == "|":
            pos[0] += 1; frags.append(parse_seq())
        f = frags[0]
        for g in frags[1:]:
            s = new("s"); states[s][2] = f[0]; states[s][3] = g[0]; f = (s, f[1] + g[1])
        return f
    def parse_seq():
        f = None
        while pos[0] < len(P) and P[pos[0]] not in "|)":
            a = parse_rep()
            if f is None: f = a
            else: patch(f[1], a[0]); f = (f[0], a[1])
        if f is None:
            e = new("s"); f = (e, [(e, 2)])  # epsilon: split with single out
        return f
    def parse_rep():
        a = parse_atom()
        while pos[0] < len(P) and P[pos[0]] in "*+?":
            q = P[pos[0]]; pos[0] += 1
            s = new("s"); states[s][2] = a[0]
            if q == "*": patch(a[1], s); a = (s, [(s, 3)])
            elif q == "+": patch(a[1], s); a = (a[0], [(s, 3)])
            else: a = (s, a[1] + [(s, 3)])
        return a
    def parse_atom():
        c = P[pos[0]]
        if c == "(":
            pos[0] += 1; f = parse_alt()
            if pos[0] >= len(P) or P[pos[0]] != ")": raise ValueError("unbalanced")
            pos[0] += 1; return f
        if c == "[":
            pos[0] += 1; neg = False; items = []
            if pos[0] < len(P) and P[pos[0]] == "^": neg = True; pos[0] += 1
            first = True
            while pos[0] < len(P) and (P[pos[0]] != "]" or first):
                first = False; ch = P[pos[0]]
                if ch == "\\\\": pos[0] += 1; ch = P[pos[0]]
                if pos[0] + 2 < len(P) and P[pos[0]+1] == "-" and P[pos[0]+2] != "]":
                    items.append((ch, P[pos[0]+2])); pos[0] += 3
                else: items.append((ch, ch)); pos[0] += 1
            pos[0] += 1
            pred = (lambda x, it=items, n=neg: any(lo <= x <= hi for lo, hi in it) != n)
        elif c == ".": pos[0] += 1; pred = lambda x: True
        else:
            if c == "\\\\": pos[0] += 1; c = P[pos[0]]
            pos[0] += 1; pred = (lambda x, c=c: x == c)
        s = new("c", pred); return (s, [(s, 2)])
    start, outs = parse_alt()
    m = new("m"); patch(outs, m)
    def closure(sset):
        stack = list(sset); seen = set(sset)
        while stack:
            s = stack.pop(); k = states[s]
            if k[0] == "s":
                for o in (k[2], k[3]):
                    if o is not None and o not in seen: seen.add(o); stack.append(o)
        return seen
    cur = closure({start})
    for ch in text:
        nxt = {states[s][2] for s in cur if states[s][0] == "c" and states[s][1](ch)}
        cur = closure(nxt)
        if not cur: return False
    return m in cur
'''))

def _gen_h3(r):
    n=r.randint(1,200000); q=r.randint(1,200000)
    a=" ".join(str(r.randint(-10**9,10**9)) for _ in range(n))
    ops=[]
    for _ in range(q):
        l=r.randint(1,n); rr=r.randint(l,min(n,l+r.choice([1,50,n])))
        if r.random()<0.5: ops.append(f"1 {l} {rr} {r.randint(-10**6,10**6)}")
        else: ops.append(f"2 {l} {rr}")
    return f"{n} {q}\n{a}\n" + "\n".join(ops) + "\n"
TASKS.append(dict(id="H3-range_add_max", family="H", kind="stdio", prompt="""
Array a_1..a_n, then q operations:
  "1 l r x" — add x to every a_i with l <= i <= r
  "2 l r"   — print max(a_l..a_r)
Input: "n q" (1 <= n, q <= 2*10^5), the array (|a_i| <= 10^9), then q lines
(|x| <= 10^6). Output: one line per type-2 operation.""" + STDIO_SUFFIX,
inputs=["5 4\n1 2 3 4 5\n2 1 5\n1 2 4 10\n2 1 3\n2 5 5\n", "1 2\n-7\n1 1 1 -3\n2 1 1\n"] + [_gen_h3(random.Random(s)) for s in range(3)],
ref='''
import sys
def main():
    d=sys.stdin.buffer.read().split(); n,q=int(d[0]),int(d[1])
    size=1
    while size<n: size*=2
    NEG=-(1<<62); mx=[NEG]*(2*size); lz=[0]*(2*size)
    for i in range(n): mx[size+i]=int(d[2+i])
    for i in range(size-1,0,-1): mx[i]=max(mx[2*i],mx[2*i+1])
    out=[]; p=2+n
    def upd(node,nl,nr,l,r,x):
        if r<nl or nr<l: return
        if l<=nl and nr<=r: mx[node]+=x; lz[node]+=x; return
        m=(nl+nr)//2; upd(2*node,nl,m,l,r,x); upd(2*node+1,m+1,nr,l,r,x)
        mx[node]=max(mx[2*node],mx[2*node+1])+lz[node]
    def qry(node,nl,nr,l,r):
        if r<nl or nr<l: return NEG
        if l<=nl and nr<=r: return mx[node]
        m=(nl+nr)//2
        return max(qry(2*node,nl,m,l,r),qry(2*node+1,m+1,nr,l,r))+lz[node]
    for _ in range(q):
        if d[p]==b"1":
            upd(1,0,size-1,int(d[p+1])-1,int(d[p+2])-1,int(d[p+3])); p+=4
        else:
            out.append(qry(1,0,size-1,int(d[p+1])-1,int(d[p+2])-1)); p+=3
    sys.stdout.write("\\n".join(map(str,out))+("\\n" if out else ""))
main()
'''))

def _gen_h4(r):
    n=r.randint(1,100000)
    k=r.choice(["ab","abc","abcdefghijklmnopqrstuvwxyz"])
    s=[r.choice(k) for _ in range(n)]
    if r.random()<0.5:
        unit="".join(r.choice(k) for _ in range(r.randint(1,7))); s=list((unit*(n//len(unit)+1))[:n])
    return "".join(s)+"\n"
TASKS.append(dict(id="H4-distinct_substrings", family="H", kind="stdio", prompt="""
Given a string s of lowercase letters (1 <= |s| <= 10^5), print the number of
distinct non-empty substrings of s.
Input: one line with s.""" + STDIO_SUFFIX,
inputs=["abc\n", "aaa\n", "abab\n", "a\n"] + [_gen_h4(random.Random(s)) for s in range(4)],
ref='''
import sys
def main():
    s=sys.stdin.readline().strip()
    nxt=[{}]; link=[-1]; length=[0]; last=0
    for ch in s:
        cur=len(length); length.append(length[last]+1); link.append(-1); nxt.append({})
        p=last
        while p!=-1 and ch not in nxt[p]: nxt[p][ch]=cur; p=link[p]
        if p==-1: link[cur]=0
        else:
            q=nxt[p][ch]
            if length[p]+1==length[q]: link[cur]=q
            else:
                cl=len(length); length.append(length[p]+1); link.append(link[q]); nxt.append(dict(nxt[q]))
                while p!=-1 and nxt[p].get(ch)==q: nxt[p][ch]=cl; p=link[p]
                link[q]=cl; link[cur]=cl
        last=cur
    print(sum(length[i]-length[link[i]] for i in range(1,len(length))))
main()
'''))

TASKS.append(dict(id="H5-sql_cohort_retention", family="H", kind="sql", prompt=SQL_SCHEMA + """
Question: customer cohort retention. A customer's cohort is the calendar month
('YYYY-MM') of their FIRST paid order ever. For each cohort, report how many
customers are in it (cohort_size) and how many of them placed at least one paid
order in each of the next three calendar months after the cohort month
(m1, m2, m3 — month+1, month+2, month+3; a customer counts for m2 even if they did
not order in m1). Only orders with status 'paid' count everywhere. Columns:
cohort, cohort_size, m1, m2, m3. Order by cohort.""" + SQL_SUFFIX,
ordered=True,
ref="""WITH p AS (SELECT customer_id, ordered_at FROM orders WHERE status='paid'),
first AS (SELECT customer_id, MIN(ordered_at) f FROM p GROUP BY customer_id),
c AS (SELECT customer_id, strftime('%Y-%m', f) cohort, date(f, 'start of month') cstart FROM first),
act AS (SELECT DISTINCT c.customer_id, c.cohort,
          (CAST(strftime('%Y', p.ordered_at) AS INT)*12 + CAST(strftime('%m', p.ordered_at) AS INT))
        - (CAST(strftime('%Y', c.cstart) AS INT)*12 + CAST(strftime('%m', c.cstart) AS INT)) k
        FROM c JOIN p ON p.customer_id = c.customer_id)
SELECT c.cohort, COUNT(DISTINCT c.customer_id),
  (SELECT COUNT(DISTINCT customer_id) FROM act WHERE act.cohort=c.cohort AND k=1),
  (SELECT COUNT(DISTINCT customer_id) FROM act WHERE act.cohort=c.cohort AND k=2),
  (SELECT COUNT(DISTINCT customer_id) FROM act WHERE act.cohort=c.cohort AND k=3)
FROM c GROUP BY c.cohort ORDER BY c.cohort"""))

TASKS.append(dict(id="H6-multi_bug_fix", family="H", kind="func", prompt="""
This utility module has several bugs (at least one per function). Each docstring is
the specification. Fix ALL of them, keep the signatures, and return the complete
fixed module.

```python
import heapq
from bisect import bisect_left


def merge_intervals(intervals):
    \"\"\"Merge overlapping or touching closed intervals [a, b] (a <= b).
    Return them sorted by start. The input list must not be modified.\"\"\"
    intervals.sort()
    out = []
    for a, b in intervals:
        if out and a < out[-1][1]:
            out[-1][1] = b
        else:
            out.append([a, b])
    return out


def sliding_median(nums, k):
    \"\"\"Medians of every window of size k (1 <= k <= len(nums)), as floats.
    For even k the median is the mean of the two middle values.\"\"\"
    window = sorted(nums[:k])
    out = []
    for i in range(k, len(nums)):
        out.append(float(window[k // 2]))
        window.remove(nums[i - k])
        window.insert(bisect_left(window, nums[i]), nums[i])
    return out


def dijkstra(n, edges, src):
    \"\"\"Shortest distances from src in a DIRECTED graph with nodes 0..n-1 and
    non-negative weights; edges are (u, v, w). Unreachable nodes get None.\"\"\"
    adj = [[] for _ in range(n)]
    for u, v, w in edges:
        adj[u].append((v, w))
        adj[v].append((u, w))
    dist = [None] * n
    dist[src] = 0
    pq = [(0, src)]
    while pq:
        d, u = heapq.heappop(pq)
        for v, w in adj[u]:
            nd = d + w
            if dist[v] is None or nd < dist[v]:
                dist[v] = nd
                heapq.heappush(pq, (w, v))
    return dist


def first_true(lo, hi, pred):
    \"\"\"Smallest x in [lo, hi) with pred(x) True, where pred is monotone
    (False...False True...True). Return hi if there is none.\"\"\"
    while lo < hi:
        mid = (lo + hi) // 2
        if pred(mid):
            hi = mid - 1
        else:
            lo = mid
    return lo
```""" + FUNC_SUFFIX,
tests=[
 "x=[[5,6],[1,3],[2,4]]; y=[list(i) for i in x]; assert merge_intervals(x)==[[1,4],[5,6]] and x==y",
 "assert merge_intervals([[1,2],[2,3],[7,8]])==[[1,3],[7,8]]",
 "assert merge_intervals([[1,10],[2,3]])==[[1,10]]",
 "assert merge_intervals([])==[]",
 "assert sliding_median([1,3,-1,-3,5,3,6,7],3)==[1.0,-1.0,-1.0,3.0,5.0,6.0]",
 "assert sliding_median([1,2,3,4],2)==[1.5,2.5,3.5]",
 "assert sliding_median([5],1)==[5.0]",
 "assert sliding_median([2,2,2],3)==[2.0]",
 """
import random, statistics
random.seed(9)
for _ in range(200):
    n=random.randint(1,40); a=[random.randint(-5,5) for _ in range(n)]; k=random.randint(1,n)
    assert sliding_median(a,k)==[float(statistics.median(a[i:i+k])) for i in range(n-k+1)], (a,k)""",
 "assert dijkstra(3,[(0,1,5),(1,2,1),(2,0,1)],0)==[0,5,6]",
 "assert dijkstra(3,[(1,0,1)],0)==[0,None,None]",
 "assert dijkstra(4,[(0,1,10),(0,2,1),(2,1,1),(1,3,1)],0)==[0,2,1,3]",
 """
import random, heapq
random.seed(4)
for _ in range(100):
    n=random.randint(1,12); E=[(random.randrange(n),random.randrange(n),random.randint(0,9)) for _ in range(random.randint(0,30))]
    best=[None]*n; best[0]=0
    for _ in range(n):
        for u,v,w in E:
            if best[u] is not None and (best[v] is None or best[u]+w<best[v]): best[v]=best[u]+w
    assert dijkstra(n,E,0)==best, (n,E)""",
 "assert first_true(0,10,lambda x:x>=7)==7 and first_true(0,10,lambda x:False)==10 and first_true(0,10,lambda x:True)==0",
 "assert all(first_true(-50,50,lambda x,t=t:x>=t)==max(-50,min(50,t)) for t in range(-60,60))",
],
ref='''
import heapq
from bisect import bisect_left, insort
def merge_intervals(intervals):
    out = []
    for a, b in sorted(intervals):
        if out and a <= out[-1][1]:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return out
def sliding_median(nums, k):
    window = sorted(nums[:k]); out = []
    def med():
        return float(window[k//2]) if k % 2 else (window[k//2-1] + window[k//2]) / 2
    out.append(med())
    for i in range(k, len(nums)):
        window.pop(bisect_left(window, nums[i-k])); insort(window, nums[i]); out.append(med())
    return out
def dijkstra(n, edges, src):
    adj = [[] for _ in range(n)]
    for u, v, w in edges: adj[u].append((v, w))
    dist = [None]*n; dist[src] = 0; pq = [(0, src)]
    while pq:
        d, u = heapq.heappop(pq)
        if d > dist[u]: continue
        for v, w in adj[u]:
            nd = d + w
            if dist[v] is None or nd < dist[v]:
                dist[v] = nd; heapq.heappush(pq, (nd, v))
    return dist
def first_true(lo, hi, pred):
    while lo < hi:
        mid = (lo + hi) // 2
        if pred(mid): hi = mid
        else: lo = mid + 1
    return lo
'''))
