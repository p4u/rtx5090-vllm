"""Coding benchmark tasks. Five families modelled on public benchmarks (written
fresh so they are not in anyone's training data):

  A  HumanEval / MBPP-style function synthesis, hidden unit tests
  B  LiveCodeBench / Codeforces-style stdin->stdout programs, large inputs, time limits
  C  DebugBench / SWE-bench-style: fix a buggy module from an issue report
  D  ClassEval-style: implement a class to a spec
  E  Spider / BIRD-style text-to-SQL on a SQLite database

Each task: id, kind ("func" | "stdio" | "sql"), prompt, tests, ref (reference
solution, used to validate the tests and, for stdio, to compute expected output).
"""
import random

FUNC_SUFFIX = ("\n\nReturn the complete implementation in ONE ```python code block "
               "(standard library only, no example usage, no tests).")
STDIO_SUFFIX = ("\n\nWrite a complete Python 3 program that reads standard input and writes "
                "standard output. Standard library only. It must be efficient for the given "
                "limits (each test has a 6-second limit). Return it in ONE ```python code block.")
SQL_SUFFIX = "\n\nReturn ONE SQLite query in a ```sql code block (no explanation needed)."

TASKS = []

# ─────────────────────────── A: function synthesis ───────────────────────────
TASKS.append(dict(id="A1-parse_duration", family="A", kind="func", prompt="""
Implement `parse_duration(s: str) -> int` returning a number of seconds.
The input is a sequence of components `<int><unit>` where unit is one of d, h, m, s
(days, hours, minutes, seconds), optionally separated by single spaces, e.g.
"1h30m", "2d 4h", "45s", "1h 0m 5s". Units must appear at most once each and in
the order d, h, m, s. Leading/trailing whitespace is ignored. Raise ValueError for
anything else: empty string, unknown unit, repeated or out-of-order units, missing
number, negative numbers, two spaces in a row, or a number without a unit.""" + FUNC_SUFFIX,
tests=[
 "assert parse_duration('1h30m') == 5400",
 "assert parse_duration('2d 4h') == 2*86400 + 4*3600",
 "assert parse_duration('45s') == 45",
 "assert parse_duration('  1h 0m 5s ') == 3605",
 "assert parse_duration('0s') == 0",
 "assert parse_duration('100m') == 6000",
 "assert parse_duration('1d2h3m4s') == 93784",
 *[f"""
try:
    parse_duration({bad!r}); raise AssertionError('no error')
except ValueError: pass""" for bad in ['', '   ', '5', '1x', '1m1h', '1h1h', 'h', '-1h', '1h  2m', '1.5h', '1 h']],
],
ref='''
import re
def parse_duration(s):
    if not isinstance(s, str): raise ValueError
    s = s.strip()
    if not s: raise ValueError("empty")
    m = re.fullmatch(r"(?:(\\d+)d)? ?(?:(\\d+)h)? ?(?:(\\d+)m)? ?(?:(\\d+)s)?", s)
    if not m or not any(m.groups()) or "  " in s: raise ValueError("bad")
    # reject spaces not between components
    if re.search(r"\\d ", s) or s.endswith(" "): raise ValueError("bad")
    d, h, mi, se = (int(x) if x else 0 for x in m.groups())
    return d*86400 + h*3600 + mi*60 + se
'''))

TASKS.append(dict(id="A2-simplify_path", family="A", kind="func", prompt="""
Implement `simplify_path(path: str) -> str` that canonicalizes a Unix path.
- Absolute paths (starting with "/") stay absolute; ".." at the root stays at the root.
- Relative paths stay relative; leading ".." components that cannot be resolved
  are kept (e.g. "../a/../../b" -> "../../b").
- "." components and repeated slashes are removed; a trailing slash is dropped
  (except for the root "/").
- An empty relative result is ".".""" + FUNC_SUFFIX,
tests=[
 "assert simplify_path('/home//user/./docs/../pics/') == '/home/user/pics'",
 "assert simplify_path('/../..') == '/'",
 "assert simplify_path('/') == '/'",
 "assert simplify_path('a/b/../c') == 'a/c'",
 "assert simplify_path('../a/../../b') == '../../b'",
 "assert simplify_path('./') == '.'",
 "assert simplify_path('a/..') == '.'",
 "assert simplify_path('') == '.'",
 "assert simplify_path('//a///b') == '/a/b'",
 "assert simplify_path('a/./b/./c/') == 'a/b/c'",
 "assert simplify_path('../../') == '../..'",
 "assert simplify_path('/a/b/../../../c') == '/c'",
],
ref='''
def simplify_path(path):
    absolute = path.startswith("/")
    out = []
    for part in path.split("/"):
        if part in ("", "."): continue
        if part == "..":
            if out and out[-1] != "..": out.pop()
            elif not absolute: out.append("..")
        else: out.append(part)
    if absolute: return "/" + "/".join(out)
    return "/".join(out) or "."
'''))

TASKS.append(dict(id="A3-topo_lex", family="A", kind="func", prompt="""
Implement `topo_order(n: int, edges: list[tuple[int, int]]) -> list[int]`.
Nodes are 0..n-1, an edge (u, v) means u must come before v. Return the
lexicographically smallest topological order. Raise ValueError if the graph has a
cycle. Duplicate edges may appear. n can be up to 200000 and len(edges) up to
300000, so it must run in O((n + m) log n).""" + FUNC_SUFFIX,
tests=[
 "assert topo_order(4, [(1,0),(2,0),(3,1)]) == [2,3,1,0]",
 "assert topo_order(3, []) == [0,1,2]",
 "assert topo_order(3, [(2,1),(2,1),(1,0)]) == [2,1,0]",
 """
try:
    topo_order(3, [(0,1),(1,2),(2,0)]); raise AssertionError('no error')
except ValueError: pass""",
 """
import random, time
random.seed(7); n=200000; perm=list(range(n)); random.shuffle(perm)
edges=[(perm[i], perm[i+1]) for i in range(0, n-1, 2)] + [(perm[random.randrange(n//2)], perm[n//2 + random.randrange(n//2)]) for _ in range(150000)]
t=time.time(); r=topo_order(n, edges); assert time.time()-t < 6, 'too slow'
pos={v:i for i,v in enumerate(r)}; assert len(r)==n and all(pos[u]<pos[v] for u,v in edges)""",
 "assert topo_order(5, [(4,3),(3,2),(1,0)]) == [1,0,4,3,2]",
],
ref='''
import heapq
def topo_order(n, edges):
    adj=[[] for _ in range(n)]; indeg=[0]*n
    for u,v in edges: adj[u].append(v); indeg[v]+=1
    h=[i for i in range(n) if indeg[i]==0]; heapq.heapify(h); out=[]
    while h:
        u=heapq.heappop(h); out.append(u)
        for v in adj[u]:
            indeg[v]-=1
            if indeg[v]==0: heapq.heappush(h,v)
    if len(out)!=n: raise ValueError("cycle")
    return out
'''))

TASKS.append(dict(id="A4-wrap_text", family="A", kind="func", prompt="""
Implement `wrap(text: str, width: int) -> str`, a greedy word wrapper.
- Paragraphs are separated by one or more blank lines; output paragraphs are
  separated by exactly one blank line ("\\n\\n").
- Within a paragraph, any run of whitespace (spaces, tabs, single newlines) is one
  separator. Lines are filled greedily with words separated by single spaces and
  never exceed `width` characters.
- A word longer than `width` is split into chunks of exactly `width` characters
  (the last chunk may be shorter); each chunk is placed as if it were a word.
- No trailing spaces; no leading/trailing blank lines; empty input -> "".
- width >= 1.""" + FUNC_SUFFIX,
tests=[
 "assert wrap('the quick brown fox', 10) == 'the quick\\nbrown fox'",
 "assert wrap('a\\n\\n\\n\\nb', 5) == 'a\\n\\nb'",
 "assert wrap('  hello \\t  world\\nagain ', 11) == 'hello world\\nagain'",
 "assert wrap('abcdefghij', 4) == 'abcd\\nefgh\\nij'",
 "assert wrap('ab abcdefgh c', 4) == 'ab\\nabcd\\nefgh\\nc'",
 "assert wrap('', 3) == ''",
 "assert wrap('\\n\\n  \\n', 3) == ''",
 "assert wrap('one two\\n\\nthree four five', 9) == 'one two\\n\\nthree\\nfour five'",
 "assert wrap('x y z', 1) == 'x\\ny\\nz'",
],
ref='''
import re
def wrap(text, width):
    paras=[p for p in re.split(r"\\n\\s*\\n", text) if p.strip()]
    out=[]
    for p in paras:
        words=[]
        for w in p.split():
            words += [w[i:i+width] for i in range(0, len(w), width)]
        lines=[]; cur=""
        for w in words:
            if not cur: cur=w
            elif len(cur)+1+len(w)<=width: cur+=" "+w
            else: lines.append(cur); cur=w
        if cur: lines.append(cur)
        out.append("\\n".join(lines))
    return "\\n\\n".join(out)
'''))

# ───────────────────────────── B: stdin -> stdout ─────────────────────────────
def _gen_b1(r):
    n=r.randint(1,200000); k=r.randint(1,10**9 if r.random()<.5 else 50)
    return f"{n} {k}\n" + " ".join(str(r.randint(-10**9,10**9)) for _ in range(n)) + "\n"
TASKS.append(dict(id="B1-subarrays_div_k", family="B", kind="stdio", prompt="""
Given n integers a_1..a_n and an integer k, count the non-empty contiguous
subarrays whose sum is divisible by k.
Input: first line "n k" (1 <= n <= 2*10^5, 1 <= k <= 10^9); second line n integers
with |a_i| <= 10^9. Output: the count.""" + STDIO_SUFFIX,
inputs=["5 5\n4 5 0 -2 -3\n", "1 3\n-3\n", "3 2\n1 1 1\n"] + [_gen_b1(random.Random(s)) for s in range(4)],
ref='''
import sys
from collections import Counter
def main():
    d=sys.stdin.buffer.read().split(); n,k=int(d[0]),int(d[1])
    c=Counter({0:1}); s=0; tot=0
    for x in d[2:2+n]:
        s=(s+int(x))%k; tot+=c[s]; c[s]+=1
    print(tot)
main()
'''))

def _gen_b2(r):
    h=r.randint(1,60); w=r.randint(1,60); k=r.randint(0,12)
    g=[["#" if r.random()<0.35 else "." for _ in range(w)] for _ in range(h)]
    g[0][0]="."; g[h-1][w-1]="."
    return f"{h} {w} {k}\n" + "\n".join("".join(row) for row in g) + "\n"
TASKS.append(dict(id="B2-grid_break_walls", family="B", kind="stdio", prompt="""
A grid has h rows and w columns of '.' (free) and '#' (wall). You start at the
top-left cell and want the bottom-right cell, moving up/down/left/right. You may
walk through at most k walls in total. Print the minimum number of moves, or -1.
Input: "h w k" (1 <= h, w <= 60, 0 <= k <= 12), then h lines of w characters.
Start and target are always '.'.""" + STDIO_SUFFIX,
inputs=["3 3 0\n.#.\n.#.\n...\n", "2 2 0\n.#\n#.\n", "2 2 1\n.#\n#.\n", "1 1 0\n.\n"] + [_gen_b2(random.Random(s)) for s in range(5)],
ref='''
import sys
from collections import deque
def main():
    d=sys.stdin.read().split(); h,w,k=int(d[0]),int(d[1]),int(d[2]); g=d[3:3+h]
    best=[[-1]*w for _ in range(h)]
    q=deque([(0,0,k,0)]); best[0][0]=k
    while q:
        r,c,left,dist=q.popleft()
        if r==h-1 and c==w-1: print(dist); return
        for dr,dc in ((1,0),(-1,0),(0,1),(0,-1)):
            nr,nc=r+dr,c+dc
            if 0<=nr<h and 0<=nc<w:
                nl=left-(g[nr][nc]=="#")
                if nl>=0 and nl>best[nr][nc]:
                    best[nr][nc]=nl; q.append((nr,nc,nl,dist+1))
    print(-1)
main()
'''))

def _gen_b3(r):
    n=r.randint(1,100000)
    rows=[]
    for _ in range(n):
        s=r.randint(0,10**9-1); e=r.randint(s+1,min(10**9,s+r.choice([5,1000,10**7]))); rows.append(f"{s} {e} {r.randint(1,10**6)}")
    return f"{n}\n" + "\n".join(rows) + "\n"
TASKS.append(dict(id="B3-weighted_intervals", family="B", kind="stdio", prompt="""
You are given n jobs, each with start s, end e (s < e) and profit p. Choose a set of
jobs with no two overlapping (a job ending at time t is compatible with one
starting at t) to maximize total profit. Print the maximum profit.
Input: n (1 <= n <= 10^5), then n lines "s e p" with 0 <= s < e <= 10^9 and
1 <= p <= 10^6.""" + STDIO_SUFFIX,
inputs=["3\n1 3 5\n2 5 6\n4 6 5\n", "4\n1 2 50\n3 5 20\n6 19 100\n2 100 200\n", "1\n0 1 7\n"] + [_gen_b3(random.Random(s)) for s in range(4)],
ref='''
import sys, bisect
def main():
    d=sys.stdin.buffer.read().split(); n=int(d[0])
    jobs=sorted((int(d[1+3*i+1]),int(d[1+3*i]),int(d[1+3*i+2])) for i in range(n))
    ends=[j[0] for j in jobs]; dp=[0]*(n+1)
    for i,(e,s,p) in enumerate(jobs):
        k=bisect.bisect_right(ends,s,0,i); dp[i+1]=max(dp[i],dp[k]+p)
    print(dp[n])
main()
'''))

def _gen_b4(r):
    n=r.randint(1,2000); return "".join(r.choice("ab" if r.random()<.5 else "abcxyz") for _ in range(n)) + "\n"
TASKS.append(dict(id="B4-min_insert_palindrome", family="B", kind="stdio", prompt="""
Given a string s of lowercase letters (1 <= |s| <= 2000), print the minimum number
of characters that must be inserted anywhere in s to make it a palindrome.
Input: one line with s.""" + STDIO_SUFFIX,
inputs=["ab\n", "race\n", "a\n", "abcba\n", "leetcode\n"] + [_gen_b4(random.Random(s)) for s in range(3)],
ref='''
import sys
def main():
    s=sys.stdin.readline().strip(); t=s[::-1]; n=len(s)
    prev=[0]*(n+1)
    for i in range(n):
        cur=[0]*(n+1); si=s[i]
        for j in range(n):
            cur[j+1]=prev[j]+1 if si==t[j] else (prev[j+1] if prev[j+1]>cur[j] else cur[j])
        prev=cur
    print(n-prev[n])
main()
'''))

def _gen_b5(r):
    n=r.randint(1,100000); m=r.randint(0,100000)
    edges=[(r.randint(1,n),r.randint(1,n)) for _ in range(m)]
    q=r.randint(0,m); rem=r.sample(range(1,m+1),q)
    return f"{n} {m}\n" + "".join(f"{u} {v}\n" for u,v in edges) + f"{q}\n" + (" ".join(map(str,rem)) + "\n" if q else "\n")
TASKS.append(dict(id="B5-offline_deletions", family="B", kind="stdio", prompt="""
An undirected graph has n vertices (1..n) and m edges (numbered 1..m; self-loops and
multi-edges may occur). Then q edges are deleted one by one (distinct indices).
After each deletion print the number of connected components.
Input: "n m" (1 <= n, m... with 1 <= n <= 10^5, 0 <= m <= 10^5), m lines "u v", then
q (0 <= q <= m), then a line with q edge indices in deletion order (empty if q=0).
Output: q lines.""" + STDIO_SUFFIX,
inputs=["4 3\n1 2\n2 3\n3 4\n2\n2 1\n", "3 3\n1 2\n1 2\n2 3\n2\n1 2\n", "2 1\n1 1\n1\n1\n"] + [_gen_b5(random.Random(s)) for s in range(3)],
ref='''
import sys
def main():
    d=sys.stdin.buffer.read().split(); n,m=int(d[0]),int(d[1]); p=2
    E=[]
    for _ in range(m): E.append((int(d[p])-1,int(d[p+1])-1)); p+=2
    q=int(d[p]); p+=1; rem=[int(x)-1 for x in d[p:p+q]]
    gone=set(rem); par=list(range(n)); comps=n
    def find(x):
        while par[x]!=x: par[x]=par[par[x]]; x=par[x]
        return x
    def union(a,b):
        nonlocal comps
        a,b=find(a),find(b)
        if a!=b: par[a]=b; comps-=1
    for i,(u,v) in enumerate(E):
        if i not in gone: union(u,v)
    ans=[]
    for i in reversed(rem):
        ans.append(comps); union(*E[i])
    sys.stdout.write("\\n".join(map(str,reversed(ans))) + ("\\n" if ans else ""))
main()
'''))

# ───────────────────────────── C: bug fixing ─────────────────────────────
TASKS.append(dict(id="C1-lru_fix", family="C", kind="func", prompt="""
Bug report: our LRU cache evicts the wrong entries and sometimes holds more items
than its capacity. Expected: `get` on a present key marks it most-recently used;
`put` on an existing key updates the value and marks it most-recently used; when
inserting a NEW key into a full cache, evict the least-recently used key first;
`len(cache)` is the number of stored items; capacity 0 stores nothing. Fix the
module below (keep the same API) and return the full fixed module.

```python
from collections import OrderedDict

class LRUCache:
    def __init__(self, capacity):
        self.capacity = capacity
        self.data = OrderedDict()

    def get(self, key, default=None):
        if key in self.data:
            return self.data[key]
        return default

    def put(self, key, value):
        self.data[key] = value
        if len(self.data) > self.capacity + 1:
            self.data.popitem(last=True)

    def __len__(self):
        return len(self.data)
```""" + FUNC_SUFFIX,
tests=[
 "c=LRUCache(2); c.put('a',1); c.put('b',2); c.get('a'); c.put('c',3); assert c.get('b') is None and c.get('a')==1 and c.get('c')==3",
 "c=LRUCache(2); c.put('a',1); c.put('b',2); c.put('a',10); c.put('c',3); assert c.get('b') is None and c.get('a')==10",
 "c=LRUCache(1); c.put(1,1); c.put(2,2); assert len(c)==1 and c.get(1) is None and c.get(2)==2",
 "c=LRUCache(0); c.put(1,1); assert len(c)==0 and c.get(1,'x')=='x'",
 "c=LRUCache(3); [c.put(i,i) for i in range(10)]; assert len(c)==3 and [c.get(i) for i in (7,8,9)]==[7,8,9]",
 "c=LRUCache(2); c.put('a',1); assert c.get('zz','d')=='d' and len(c)==1",
],
ref='''
from collections import OrderedDict
class LRUCache:
    def __init__(self, capacity):
        self.capacity = capacity; self.data = OrderedDict()
    def get(self, key, default=None):
        if key in self.data:
            self.data.move_to_end(key); return self.data[key]
        return default
    def put(self, key, value):
        if self.capacity <= 0: return
        if key in self.data: self.data.move_to_end(key)
        elif len(self.data) >= self.capacity: self.data.popitem(last=False)
        self.data[key] = value
    def __len__(self): return len(self.data)
'''))

TASKS.append(dict(id="C2-csv_fix", family="C", kind="func", prompt="""
Issue #412: `split_csv_line` mangles quoted fields. Per RFC 4180: fields are
separated by commas; a field may be enclosed in double quotes, in which case it may
contain commas, and a literal quote is written as two quotes (""); quotes are
removed from the output; an empty line is one empty field; a trailing comma means
a final empty field; whitespace is preserved. A quote that starts a field opens a
quoted field; a quote in the middle of an unquoted field is literal. Raise
ValueError for an unterminated quoted field. Fix it and return the full module.

```python
def split_csv_line(line):
    fields = []
    cur = ""
    in_quotes = False
    for ch in line:
        if ch == '"':
            in_quotes = not in_quotes
        elif ch == "," and not in_quotes:
            fields.append(cur.strip())
            cur = ""
        else:
            cur += ch
    if cur:
        fields.append(cur.strip())
    return fields
```""" + FUNC_SUFFIX,
tests=[
 "assert split_csv_line('a,b,c') == ['a','b','c']",
 "assert split_csv_line('a,\"b,c\",d') == ['a','b,c','d']",
 "assert split_csv_line('\"he said \"\"hi\"\"\",x') == ['he said \"hi\"','x']",
 "assert split_csv_line('') == ['']",
 "assert split_csv_line('a,') == ['a','']",
 "assert split_csv_line(' a , b ') == [' a ',' b ']",
 "assert split_csv_line('\"\"') == ['']",
 "assert split_csv_line('ab\"c,d') == ['ab\"c','d']",
 "assert split_csv_line(',,') == ['','','']",
 """
try:
    split_csv_line('a,\"bc'); raise AssertionError('no error')
except ValueError: pass""",
],
ref='''
def split_csv_line(line):
    fields=[]; i=0; n=len(line)
    while True:
        if i<n and line[i]=='"':
            i+=1; cur=[]
            while True:
                if i>=n: raise ValueError("unterminated")
                if line[i]=='"':
                    if i+1<n and line[i+1]=='"': cur.append('"'); i+=2; continue
                    i+=1; break
                cur.append(line[i]); i+=1
            j=line.find(",",i); j=n if j<0 else j
            cur.append(line[i:j]); i=j
            fields.append("".join(cur))
        else:
            j=line.find(",",i); j=n if j<0 else j
            fields.append(line[i:j]); i=j
        if i>=n: return fields
        i+=1
'''))

TASKS.append(dict(id="C3-business_days_fix", family="C", kind="func", prompt="""
Bug: `business_days(start, end, holidays)` gives wrong answers. It must return the
number of business days in the half-open range [start, end) — Monday to Friday,
excluding dates in `holidays` (a set of datetime.date, which may include weekend
dates and dates outside the range). If end <= start return 0. It must be fast for
ranges spanning centuries (no day-by-day loop over the whole range). Fix it and
return the full module.

```python
import datetime

def business_days(start, end, holidays=frozenset()):
    days = 0
    d = start
    while d <= end:
        if d.weekday() < 5 or d in holidays:
            days += 1
        d += datetime.timedelta(days=1)
    return days
```""" + FUNC_SUFFIX,
tests=[
 "import datetime as D; assert business_days(D.date(2024,1,1), D.date(2024,1,8)) == 5",
 "import datetime as D; assert business_days(D.date(2024,1,6), D.date(2024,1,8)) == 0",
 "import datetime as D; assert business_days(D.date(2024,1,8), D.date(2024,1,1)) == 0",
 "import datetime as D; assert business_days(D.date(2024,1,1), D.date(2024,1,8), {D.date(2024,1,1), D.date(2024,1,6), D.date(2030,1,1)}) == 4",
 "import datetime as D; assert business_days(D.date(2024,1,3), D.date(2024,1,3)) == 0",
 "import datetime as D; assert business_days(D.date(2024,1,5), D.date(2024,1,9)) == 2",
 """
import datetime as D, time
t=time.time(); r=business_days(D.date(1900,1,1), D.date(2400,1,1)); assert time.time()-t < 0.5, 'too slow'
assert r == 130445, r""",
 """
import datetime as D, random
random.seed(3)
def slow(s,e,h):
    c=0; d=s
    while d<e:
        if d.weekday()<5 and d not in h: c+=1
        d+=D.timedelta(1)
    return c
for _ in range(300):
    s=D.date(2020,1,1)+D.timedelta(random.randint(0,400)); e=s+D.timedelta(random.randint(-3,40))
    h={D.date(2020,1,1)+D.timedelta(random.randint(0,450)) for _ in range(random.randint(0,15))}
    assert business_days(s,e,h)==slow(s,e,h), (s,e)""",
],
ref='''
import datetime
def business_days(start, end, holidays=frozenset()):
    if end <= start: return 0
    total = (end - start).days
    weeks, rem = divmod(total, 7)
    days = weeks * 5
    wd = start.weekday()
    for i in range(rem):
        if (wd + i) % 7 < 5: days += 1
    days -= sum(1 for h in holidays if start <= h < end and h.weekday() < 5)
    return days
'''))

# ───────────────────────────── D: class implementation ─────────────────────────────
TASKS.append(dict(id="D1-token_bucket", family="D", kind="func", prompt="""
Implement `class TokenBucket(rate: float, capacity: float, clock=time.monotonic)`:
- The bucket starts full (`capacity` tokens) and refills continuously at `rate`
  tokens per second, never exceeding `capacity`. `clock()` returns seconds.
- `try_acquire(n=1) -> bool`: if at least n tokens are available, consume them and
  return True; otherwise consume nothing and return False. n > capacity -> ValueError.
  n <= 0 -> ValueError.
- `wait_time(n=1) -> float`: seconds until n tokens would be available (0.0 if
  available now), without consuming. Same ValueError rules.
- `available` property: current token count (float).
Time must be read only through `clock`.""" + FUNC_SUFFIX,
tests=[
 "t=[0.0]; b=TokenBucket(2,4,clock=lambda:t[0]); assert b.try_acquire(4) and not b.try_acquire(1)",
 "t=[0.0]; b=TokenBucket(2,4,clock=lambda:t[0]); b.try_acquire(4); t[0]=0.5; assert abs(b.available-1)<1e-9 and b.try_acquire(1) and not b.try_acquire(1)",
 "t=[0.0]; b=TokenBucket(2,4,clock=lambda:t[0]); t[0]=100; assert abs(b.available-4)<1e-9",
 "t=[0.0]; b=TokenBucket(2,4,clock=lambda:t[0]); b.try_acquire(3); assert abs(b.wait_time(3)-1.0)<1e-9 and abs(b.available-1)<1e-9",
 "t=[0.0]; b=TokenBucket(2,4,clock=lambda:t[0]); assert b.wait_time(2)==0.0",
 """
t=[0.0]; b=TokenBucket(1,2,clock=lambda:t[0])
for bad in (3, 0, -1):
    for f in (b.try_acquire, b.wait_time):
        try: f(bad); raise AssertionError('no error')
        except ValueError: pass""",
 "t=[0.0]; b=TokenBucket(1,2,clock=lambda:t[0]); b.try_acquire(2); t[0]=0.3; assert not b.try_acquire(1); t[0]=1.0; assert b.try_acquire(1)",
],
ref='''
import time
class TokenBucket:
    def __init__(self, rate, capacity, clock=time.monotonic):
        self.rate=rate; self.capacity=capacity; self.clock=clock; self.tokens=float(capacity); self.t=clock()
    def _refill(self):
        now=self.clock(); self.tokens=min(self.capacity, self.tokens+(now-self.t)*self.rate); self.t=now
    def _check(self,n):
        if n<=0 or n>self.capacity: raise ValueError(n)
    def try_acquire(self,n=1):
        self._check(n); self._refill()
        if self.tokens>=n: self.tokens-=n; return True
        return False
    def wait_time(self,n=1):
        self._check(n); self._refill()
        return 0.0 if self.tokens>=n else (n-self.tokens)/self.rate
    @property
    def available(self): self._refill(); return self.tokens
'''))

TASKS.append(dict(id="D2-event_emitter", family="D", kind="func", prompt="""
Implement `class EventEmitter` with:
- `on(event, handler)`: register; the same handler may be registered several times
  (called once per registration). Returns the emitter (chainable).
- `once(event, handler)`: like `on` but removed after its first call. Chainable.
- `off(event, handler=None)`: remove ONE registration of handler (the earliest);
  with handler=None remove all handlers of the event. Unknown event/handler is a
  no-op. Chainable.
- `emit(event, *args, **kwargs) -> int`: call the handlers registered at the time
  of the emit, in registration order, and return how many were called. Handlers
  added during an emit are not called in that emit; handlers removed during an
  emit (by an earlier handler) are not called.
- `listener_count(event) -> int`.""" + FUNC_SUFFIX,
tests=[
 "e=EventEmitter(); out=[]; e.on('x', lambda v: out.append(v)).on('x', lambda v: out.append(v*2)); assert e.emit('x', 3)==2 and out==[3,6]",
 "e=EventEmitter(); out=[]; e.once('x', lambda: out.append(1)); assert e.emit('x')==1 and e.emit('x')==0 and out==[1]",
 "e=EventEmitter(); f=lambda: None; e.on('x',f).on('x',f); e.off('x',f); assert e.listener_count('x')==1",
 "e=EventEmitter(); e.on('x',lambda:None).on('x',lambda:None); e.off('x'); assert e.listener_count('x')==0 and e.emit('x')==0",
 "e=EventEmitter(); e.off('nope'); e.off('nope', print); assert e.emit('nope')==0",
 """
e=EventEmitter(); out=[]
def a(): out.append('a'); e.on('x', lambda: out.append('late'))
e.on('x', a); assert e.emit('x')==1 and out==['a']; out.clear(); e.emit('x'); assert out==['a','late']""",
 """
e=EventEmitter(); out=[]
def b(): out.append('b')
def a(): out.append('a'); e.off('x', b)
e.on('x', a).on('x', b); assert e.emit('x')==1 and out==['a']""",
 "e=EventEmitter(); got={}; e.on('k', lambda *a, **k: got.update(a=a, k=k)); e.emit('k',1,2,z=3); assert got=={'a':(1,2),'k':{'z':3}}",
],
ref='''
class EventEmitter:
    def __init__(self): self._h={}
    def on(self,ev,fn,_once=False):
        self._h.setdefault(ev,[]).append([fn,_once,True]); return self
    def once(self,ev,fn): return self.on(ev,fn,True)
    def off(self,ev,fn=None):
        lst=self._h.get(ev)
        if not lst: return self
        if fn is None:
            for r in lst: r[2]=False
            self._h[ev]=[]
        else:
            for i,r in enumerate(lst):
                if r[0] is fn or r[0]==fn:
                    r[2]=False; del lst[i]; break
        return self
    def emit(self,ev,*a,**k):
        n=0
        for r in list(self._h.get(ev,[])):
            if not r[2]: continue
            if r[1]:
                r[2]=False
                try: self._h[ev].remove(r)
                except ValueError: pass
            n+=1; r[0](*a,**k)
        return n
    def listener_count(self,ev): return len(self._h.get(ev,[]))
'''))

TASKS.append(dict(id="D3-transactional_kv", family="D", kind="func", prompt="""
Implement `class KVStore` — an in-memory key/value store with nested transactions:
- `set(k, v)`, `get(k)` (None if missing), `delete(k)` (no-op if missing).
- `count(v) -> int`: how many keys currently hold value v. Must be O(1) amortized
  (do not scan all keys).
- `begin()`: start a (possibly nested) transaction.
- `rollback()`: undo everything since the innermost open begin(); raise
  RuntimeError if no transaction is open.
- `commit()`: close ALL open transactions, keeping their changes; raise
  RuntimeError if no transaction is open.""" + FUNC_SUFFIX,
tests=[
 "s=KVStore(); s.set('a',1); s.set('b',1); assert s.count(1)==2; s.delete('a'); assert s.get('a') is None and s.count(1)==1",
 "s=KVStore(); s.begin(); s.set('a',1); s.rollback(); assert s.get('a') is None and s.count(1)==0",
 "s=KVStore(); s.set('a',1); s.begin(); s.set('a',2); s.begin(); s.delete('a'); assert s.get('a') is None; s.rollback(); assert s.get('a')==2; s.rollback(); assert s.get('a')==1 and s.count(1)==1 and s.count(2)==0",
 "s=KVStore(); s.begin(); s.set('a',1); s.begin(); s.set('b',2); s.commit(); assert s.get('a')==1 and s.get('b')==2",
 """
s=KVStore()
for f in (s.rollback, s.commit):
    try: f(); raise AssertionError('no error')
    except RuntimeError: pass""",
 "s=KVStore(); s.begin(); s.set('a',1); s.commit(); \ntry:\n    s.rollback(); raise AssertionError('no error')\nexcept RuntimeError: pass\nassert s.get('a')==1",
 "s=KVStore(); s.set('a',1); s.begin(); s.set('a',1); s.set('a',3); s.rollback(); assert s.get('a')==1 and s.count(1)==1 and s.count(3)==0",
 """
import time
s=KVStore()
for i in range(200000): s.set(i, i % 7)
t=time.time()
for _ in range(20000): s.count(3)
assert time.time()-t < 0.5, 'count is not O(1)'""",
],
ref='''
from collections import Counter
class KVStore:
    _MISSING=object()
    def __init__(self): self.d={}; self.c=Counter(); self.tx=[]
    def _raw_set(self,k,v):
        old=self.d.get(k,self._MISSING)
        if old is not self._MISSING: self.c[old]-=1
        if v is self._MISSING: self.d.pop(k,None)
        else: self.d[k]=v; self.c[v]+=1
        return old
    def set(self,k,v):
        old=self._raw_set(k,v)
        if self.tx: self.tx[-1].append((k,old))
    def get(self,k): return self.d.get(k)
    def delete(self,k):
        if k in self.d: self.set(k,self._MISSING)
    def count(self,v): return self.c[v]
    def begin(self): self.tx.append([])
    def rollback(self):
        if not self.tx: raise RuntimeError("no transaction")
        for k,old in reversed(self.tx.pop()): self._raw_set(k,old)
    def commit(self):
        if not self.tx: raise RuntimeError("no transaction")
        self.tx=[]
'''))

# ───────────────────────────── E: text-to-SQL ─────────────────────────────
SQL_SETUP = r'''
import sqlite3, random
random.seed(11)
db=sqlite3.connect(":memory:")
db.executescript("""
CREATE TABLE departments(id INTEGER PRIMARY KEY, name TEXT NOT NULL);
CREATE TABLE employees(id INTEGER PRIMARY KEY, name TEXT NOT NULL, dept_id INTEGER REFERENCES departments(id), salary INTEGER NOT NULL, hired TEXT NOT NULL);
CREATE TABLE customers(id INTEGER PRIMARY KEY, name TEXT NOT NULL, country TEXT NOT NULL);
CREATE TABLE orders(id INTEGER PRIMARY KEY, customer_id INTEGER REFERENCES customers(id), ordered_at TEXT NOT NULL, status TEXT NOT NULL);
CREATE TABLE order_items(order_id INTEGER REFERENCES orders(id), product TEXT NOT NULL, qty INTEGER NOT NULL, unit_price REAL NOT NULL);
""")
depts=["Research","Sales","Ops","Legal","Empty"]
db.executemany("INSERT INTO departments VALUES (?,?)", list(enumerate(depts,1)))
names=["Ana","Bo","Cai","Dev","Eli","Fay","Gus","Hal","Ivy","Jo","Kai","Lea","Max","Nia","Oli","Pia","Quinn","Ray","Sol","Tia"]
rows=[]
for i,n in enumerate(names,1):
    rows.append((i,n,random.randint(1,4),random.choice([50000,60000,72000,72000,90000,90000,120000]),f"20{random.randint(15,24):02d}-0{random.randint(1,9)}-1{random.randint(0,9)}"))
db.executemany("INSERT INTO employees VALUES (?,?,?,?,?)", rows)
db.executemany("INSERT INTO customers VALUES (?,?,?)", [(i, f"C{i}", random.choice(["ES","FR","DE"])) for i in range(1,31)])
oid=0; items=[]
for m in [1,2,3,5,6,7,9,10,12]:
    for _ in range(random.randint(2,6)):
        oid+=1; st=random.choice(["paid","paid","paid","refunded","pending"])
        db.execute("INSERT INTO orders VALUES (?,?,?,?)", (oid, random.randint(1,30), f"2025-{m:02d}-{random.randint(10,28)} 1{random.randint(0,9)}:00:00", st))
        for _ in range(random.randint(1,3)):
            items.append((oid, random.choice(["pen","ink","pad","desk"]), random.randint(1,5), random.choice([2.5,10.0,4.75,120.0])))
for _ in range(3):
    oid+=1; db.execute("INSERT INTO orders VALUES (?,?,?,?)", (oid, 1, f"2024-12-{random.randint(10,28)} 10:00:00", "paid")); items.append((oid,"pen",1,2.5))
db.executemany("INSERT INTO order_items VALUES (?,?,?,?)", items)
'''
SQL_SCHEMA = """Schema (SQLite):
departments(id INTEGER PRIMARY KEY, name TEXT)
employees(id INTEGER PRIMARY KEY, name TEXT, dept_id INTEGER -> departments.id, salary INTEGER, hired TEXT 'YYYY-MM-DD')
customers(id INTEGER PRIMARY KEY, name TEXT, country TEXT)
orders(id INTEGER PRIMARY KEY, customer_id INTEGER -> customers.id, ordered_at TEXT 'YYYY-MM-DD HH:MM:SS', status TEXT one of 'paid','refunded','pending')
order_items(order_id INTEGER -> orders.id, product TEXT, qty INTEGER, unit_price REAL)
"""
TASKS.append(dict(id="E1-top_paid_per_dept", family="E", kind="sql", prompt=SQL_SCHEMA + """
Question: for every department that has employees, list the employee(s) with the
highest salary in that department (include all ties). Columns: department name,
employee name, salary. Order by department name, then employee name.""" + SQL_SUFFIX,
ordered=True,
ref="""SELECT d.name, e.name, e.salary FROM employees e JOIN departments d ON d.id=e.dept_id
WHERE e.salary = (SELECT MAX(salary) FROM employees x WHERE x.dept_id=e.dept_id)
ORDER BY d.name, e.name"""))

TASKS.append(dict(id="E2-monthly_revenue", family="E", kind="sql", prompt=SQL_SCHEMA + """
Question: monthly revenue report for calendar year 2025. Revenue counts only
orders with status 'paid' (revenue of an order = sum of qty * unit_price of its
items). Return one row for EVERY month of 2025, including months with no paid
orders (revenue 0). Columns: month as 'YYYY-MM', revenue (rounded to 2 decimals),
running_total (cumulative revenue from January through that month, rounded to 2
decimals). Order by month.""" + SQL_SUFFIX,
ordered=True,
ref="""WITH RECURSIVE m(n) AS (SELECT 1 UNION ALL SELECT n+1 FROM m WHERE n<12),
rev AS (SELECT strftime('%Y-%m', o.ordered_at) mon, SUM(i.qty*i.unit_price) r FROM orders o JOIN order_items i ON i.order_id=o.id
        WHERE o.status='paid' AND o.ordered_at >= '2025-01-01' AND o.ordered_at < '2026-01-01' GROUP BY mon),
x AS (SELECT printf('2025-%02d', n) month, COALESCE(r,0) revenue FROM m LEFT JOIN rev ON rev.mon=printf('2025-%02d', n))
SELECT month, ROUND(revenue,2), ROUND(SUM(revenue) OVER (ORDER BY month),2) FROM x ORDER BY month"""))
