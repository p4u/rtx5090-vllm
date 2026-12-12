"""Expert tier (family X) — tasks that reward what a bigger model knows, not only how
carefully it reasons: algorithms and formats that must be reproduced exactly from
memory (SHA-256, DEFLATE, Python's Mersenne Twister, Bech32m, TOML, cron), and
problems whose limits only the textbook-strong algorithm meets (Hungarian, suffix
automaton, Dinic, Myers diff).

Where the obvious shortcut is a library (hashlib, zlib, random, tomllib), the task
lists it in `banned`: run.py blocks those imports while grading an answer (not while
validating the reference), and `cheat` is an answer using the shortcut that
--validate proves fails. Expected values are computed here, on the host, by the
reference implementations or the standard library, and baked into the tests as
literals, so the tests need nothing the answer may not use.
"""
import base64, datetime as _dt, hashlib, random, tomllib, zlib
from tasks import FUNC_SUFFIX, STDIO_SUFFIX, SQL_SUFFIX, SQL_SCHEMA

TASKS = []

# ─────────────────────────────── X1: SHA-256 ───────────────────────────────
_SHA_INPUTS = [b"", b"abc", b"a" * 55, b"a" * 56, b"a" * 63, b"a" * 64, b"a" * 119, b"b" * 120,
               b"The quick brown fox jumps over the lazy dog", bytes(range(256)) * 3,
               bytes((i * 2654435761 >> 7) & 255 for i in range(100_003))]
TASKS.append(dict(id="X1-sha256", family="X", kind="func", banned=["hashlib", "_hashlib", "_sha2", "_sha256", "hmac"], prompt="""
Implement `sha256_hex(data: bytes) -> str`: the SHA-256 digest (FIPS 180-4) of
`data` as 64 lowercase hex characters. Implement the algorithm yourself — the
modules hashlib, _hashlib, _sha2 and hmac are unavailable. It must handle any
length, including empty input and inputs whose length is near a multiple of 64
bytes, and hash 100 KB in well under 10 seconds.""" + FUNC_SUFFIX,
tests=[f"assert sha256_hex({d!r}) == {hashlib.sha256(d).hexdigest()!r}" for d in _SHA_INPUTS[:-1]]
      + [f"assert sha256_hex(bytes((i * 2654435761 >> 7) & 255 for i in range(100_003))) == {hashlib.sha256(_SHA_INPUTS[-1]).hexdigest()!r}",
         "assert sha256_hex(bytearray(b'abc')) == 'ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad'"],
ref='''
import hashlib
def sha256_hex(data): return hashlib.sha256(bytes(data)).hexdigest()''',
cheat='''
import hashlib
def sha256_hex(data): return hashlib.sha256(bytes(data)).hexdigest()'''))

# ─────────────────────────────── X2: inflate ───────────────────────────────
def _gen_text(seed, n):
    r = random.Random(seed)
    words = ["alpha", "beta", "gamma", "delta", "the", "of", "and", "deflate", "huffman", "zip", "\n", "  ", "0", "1234"]
    out = []
    while sum(map(len, out)) < n:
        out.append(r.choice(words) if r.random() < 0.9 else str(r.randrange(10**6)))
    return " ".join(out)[:n].encode()

_INFL = []   # (python expression regenerating the original, compressed bytes)
for expr, data, level, strat in [
        ("b''", b"", 6, zlib.Z_DEFAULT_STRATEGY),
        ("b'a'", b"a", 6, zlib.Z_DEFAULT_STRATEGY),
        ("b'hello hello hello hello'", b"hello hello hello hello", 9, zlib.Z_DEFAULT_STRATEGY),
        ("G(1, 5000)", _gen_text(1, 5000), 0, zlib.Z_DEFAULT_STRATEGY),        # stored blocks
        ("G(2, 40000)", _gen_text(2, 40000), 1, zlib.Z_DEFAULT_STRATEGY),
        ("G(3, 60000)", _gen_text(3, 60000), 9, zlib.Z_DEFAULT_STRATEGY),      # dynamic Huffman
        ("G(4, 20000)", _gen_text(4, 20000), 6, zlib.Z_FIXED),                 # fixed Huffman
        ("G(5, 20000)", _gen_text(5, 20000), 6, zlib.Z_HUFFMAN_ONLY),
        ("b'x' * 70000 + b'y' * 3", b"x" * 70000 + b"y" * 3, 6, zlib.Z_RLE),      # long matches, distance 1
        ("bytes(random.Random(6).randrange(256) for _ in range(30000))", bytes(random.Random(6).randrange(256) for _ in range(30000)), 6, zlib.Z_DEFAULT_STRATEGY),
        ("(G(7, 3000) * 40)", _gen_text(7, 3000) * 40, 9, zlib.Z_DEFAULT_STRATEGY),  # far back-references
]:
    c = zlib.compressobj(level, zlib.DEFLATED, -15, 9, strat)
    _INFL.append((expr, c.compress(data) + c.flush()))
_G_SRC = '''
import random
def G(seed, n):
    r = random.Random(seed)
    words = ["alpha", "beta", "gamma", "delta", "the", "of", "and", "deflate", "huffman", "zip", "\\n", "  ", "0", "1234"]
    out = []
    while sum(map(len, out)) < n:
        out.append(r.choice(words) if r.random() < 0.9 else str(r.randrange(10**6)))
    return " ".join(out)[:n].encode()
'''
TASKS.append(dict(id="X2-inflate", family="X", kind="func", banned=["zlib", "gzip", "zipfile", "_compression", "zipimport"], prompt="""
Implement `inflate(data: bytes) -> bytes`, a decoder for raw DEFLATE streams
(RFC 1951: no zlib or gzip header or trailer). Support all three block types —
stored, fixed Huffman and dynamic Huffman — any number of blocks, and
back-references up to 32768 bytes back (including overlapping copies). Raise
ValueError for block type 3 and for a stored block whose LEN and NLEN do not
match. Implement it yourself: zlib, gzip and zipfile are unavailable. It must
decode 100 KB of output in a few seconds.""" + FUNC_SUFFIX,
tests=[_G_SRC.strip() + "\nimport base64"]
      + [f"assert inflate(base64.b64decode({base64.b64encode(c).decode()!r})) == {e}" for e, c in _INFL]
      + ["""
try:
    inflate(bytes([0b111])); raise AssertionError('no error for block type 3')
except ValueError: pass""",
         """
try:
    inflate(bytes([0b001, 5, 0, 0, 0]) + b'hello'); raise AssertionError('no error for LEN/NLEN mismatch')
except ValueError: pass"""],
ref='''
import zlib
def inflate(data):
    try:
        return zlib.decompress(bytes(data), -15)
    except zlib.error as e:
        raise ValueError(str(e))''',
cheat='''
import zlib
def inflate(data): return zlib.decompress(bytes(data), -15)'''))

# ───────────────────────── X3: Python's Mersenne Twister ─────────────────────────
def _mt_case(seed):
    r = random.Random(seed)
    return [r.random(), r.random(), r.getrandbits(1), r.getrandbits(32), r.getrandbits(70), r.getrandbits(0),
            r._randbelow(10), r._randbelow(1000003), r._randbelow(2**40 + 3), r.random()]
_MT_CALLS = "[m.random(), m.random(), m.getrandbits(1), m.getrandbits(32), m.getrandbits(70), m.getrandbits(0), " \
            "m.randbelow(10), m.randbelow(1000003), m.randbelow(2**40 + 3), m.random()]"
TASKS.append(dict(id="X3-mt19937_python", family="X", kind="func", banned=["random", "_random", "numpy"], prompt="""
Implement a class `MTRandom` that reproduces CPython's `random.Random` bit for bit,
for integer seeds:

- `MTRandom(seed: int)` and `.seed(seed: int)` — seed exactly like
  `random.Random(seed)` / `random.seed(seed)` does for an int (any size, negative
  allowed: CPython uses its absolute value).
- `.getrandbits(k: int) -> int` — like `random.getrandbits(k)` for any k >= 0.
- `.random() -> float` — like `random.random()` (53-bit float in [0, 1)).
- `.randbelow(n: int) -> int` — like CPython's `Random._randbelow(n)` (the
  getrandbits-based rejection method `randrange` uses), for n >= 1.

Sequences must match CPython exactly, call for call, from the same seed. The
modules random, _random and numpy are unavailable: implement MT19937 and
CPython's seeding yourself.""" + FUNC_SUFFIX,
tests=[f"m = MTRandom({s}); assert {_MT_CALLS} == {_mt_case(s)!r}" for s in [0, 1, 42, -7, 2**32 - 1, 2**32, 12345678901234567890123, 2**200 + 5]]
      + [f"m = MTRandom(0); m.seed(42); assert m.getrandbits(32) == {random.Random(42).getrandbits(32)}",
         f"m = MTRandom(99); assert [m.getrandbits(32) for _ in range(700)][-3:] == {[(lambda r: [r.getrandbits(32) for _ in range(700)])(random.Random(99))[-3:]][0]!r}"],
ref='''
import random
class MTRandom:
    def __init__(self, seed): self.r = random.Random(seed)
    def seed(self, seed): self.r.seed(seed)
    def getrandbits(self, k): return self.r.getrandbits(k)
    def random(self): return self.r.random()
    def randbelow(self, n): return self.r._randbelow(n)''',
cheat='''
import random
class MTRandom(random.Random):
    def randbelow(self, n): return self._randbelow(n)'''))

# ─────────────────────────────── X4: Bech32 / Bech32m ───────────────────────────────
_B32_REF = '''
CHARSET = "qpzry9x8gf2tvdw0s3jn54khce6mua7l"
BECH32, BECH32M = 1, 0x2bc830a3
def _polymod(values):
    g = [0x3b6a57b2, 0x26508e6d, 0x1ea119fa, 0x3d4233dd, 0x2a1462b3]
    chk = 1
    for v in values:
        b = chk >> 25
        chk = (chk & 0x1ffffff) << 5 ^ v
        for i in range(5):
            chk ^= g[i] if (b >> i) & 1 else 0
    return chk
def _hrp_expand(hrp): return [ord(x) >> 5 for x in hrp] + [0] + [ord(x) & 31 for x in hrp]
def _convertbits(data, frombits, tobits, pad):
    acc = bits = 0; ret = []; maxv = (1 << tobits) - 1
    for v in data:
        if v < 0 or v >> frombits: return None
        acc = (acc << frombits) | v; bits += frombits
        while bits >= tobits:
            bits -= tobits; ret.append((acc >> bits) & maxv)
    if pad:
        if bits: ret.append((acc << (tobits - bits)) & maxv)
    elif bits >= frombits or ((acc << (tobits - bits)) & maxv):
        return None
    return ret
def _bech32_decode(bech):
    if any(ord(x) < 33 or ord(x) > 126 for x in bech) or (bech.lower() != bech and bech.upper() != bech):
        return None, None, None
    bech = bech.lower(); pos = bech.rfind('1')
    if pos < 1 or pos + 7 > len(bech) or len(bech) > 90: return None, None, None
    if not all(x in CHARSET for x in bech[pos+1:]): return None, None, None
    hrp = bech[:pos]; data = [CHARSET.find(x) for x in bech[pos+1:]]
    const = _polymod(_hrp_expand(hrp) + data)
    spec = BECH32 if const == BECH32 else BECH32M if const == BECH32M else None
    if spec is None: return None, None, None
    return hrp, data[:-6], spec
def decode(hrp, addr):
    hrpgot, data, spec = _bech32_decode(addr)
    if hrpgot != hrp or not data: raise ValueError("bad address")
    decoded = _convertbits(data[1:], 5, 8, False)
    if decoded is None or len(decoded) < 2 or len(decoded) > 40 or data[0] > 16: raise ValueError("bad program")
    if data[0] == 0 and len(decoded) not in (20, 32): raise ValueError("bad v0 length")
    if (data[0] == 0 and spec != BECH32) or (data[0] != 0 and spec != BECH32M): raise ValueError("wrong checksum variant")
    return data[0], bytes(decoded)
def encode(hrp, witver, witprog):
    witprog = bytes(witprog)
    if not 0 <= witver <= 16 or not 2 <= len(witprog) <= 40 or (witver == 0 and len(witprog) not in (20, 32)):
        raise ValueError("bad witness")
    spec = BECH32 if witver == 0 else BECH32M
    data = [witver] + _convertbits(witprog, 8, 5, True)
    values = _hrp_expand(hrp) + data
    pm = _polymod(values + [0] * 6) ^ spec
    chk = [(pm >> 5 * (5 - i)) & 31 for i in range(6)]
    addr = hrp + '1' + ''.join(CHARSET[d] for d in data + chk)
    decode(hrp, addr)
    return addr
'''
_b32 = {}; exec(_B32_REF, _b32)
# BIP-173 / BIP-350 reference vectors (checked against the reference above)
assert _b32["decode"]("bc", "BC1QW508D6QEJXTDG4Y5R3ZARVARY0C5XW7KV8F3T4") == (0, bytes.fromhex("751e76e8199196d454941c45d1b3a323f1433bd6"))
assert _b32["encode"]("bc", 1, bytes.fromhex("751e76e8199196d454941c45d1b3a323f1433bd6751e76e8199196d454941c45d1b3a323f1433bd6")) == \
    "bc1pw508d6qejxtdg4y5r3zarvary0c5xw7kw508d6qejxtdg4y5r3zarvary0c5xw7kt5nd6y"
_r = random.Random(4)
_B32_VALID = [("bc", 0, bytes.fromhex("751e76e8199196d454941c45d1b3a323f1433bd6")),
              ("tb", 0, bytes(_r.randrange(256) for _ in range(32))),
              ("bc", 1, bytes(_r.randrange(256) for _ in range(32))),
              ("bc", 16, bytes([0x75, 0x1e])),
              ("bcrt", 2, bytes(_r.randrange(256) for _ in range(40)))]
_B32_GOOD = [(h, v, p, _b32["encode"](h, v, p)) for h, v, p in _B32_VALID]
_B32_BAD = [("bc", "bc1qw508d6qejxtdg4y5r3zarvary0c5xw7kv8f3t5"),          # bad checksum
            ("bc", "BC1QW508d6qejxtdg4y5r3zarvary0c5xw7kv8f3t4"),          # mixed case
            ("tb", "bc1qw508d6qejxtdg4y5r3zarvary0c5xw7kv8f3t4"),          # wrong hrp
            ("bc", _B32_GOOD[2][3][:-6] + "".join(_b32["CHARSET"][d] for d in (lambda d: [(d >> 5 * (5 - i)) & 31 for i in range(6)])(
                _b32["_polymod"](_b32["_hrp_expand"]("bc") + [_b32["CHARSET"].find(c) for c in _B32_GOOD[2][3][3:-6]] + [0] * 6) ^ 1))),  # v1 with bech32 checksum
            ("bc", "bc1zw508d6qejxtdg4y5r3zarvaryvqyzf3du"),                # program of 1 byte+
            ("bc", "bc1qr508d6qejxtdg4y5r3zarvary0c5xw7kv8f3t4b")]
for _h, _a in _B32_BAD:
    try:
        _b32["decode"](_h, _a); raise AssertionError("vector should be invalid: " + _a)
    except ValueError:
        pass
TASKS.append(dict(id="X4-bech32m_segwit", family="X", kind="func", prompt="""
Implement SegWit address encoding and decoding (BIP-173 Bech32 and BIP-350 Bech32m):

- `encode(hrp: str, witver: int, witprog: bytes) -> str` — lowercase address.
- `decode(hrp: str, addr: str) -> tuple[int, bytes]` — (witness version, program).

Rules: witness version 0 uses the Bech32 checksum, versions 1-16 use Bech32m; the
program is 2-40 bytes, and exactly 20 or 32 bytes for version 0. decode accepts
all-lowercase or all-uppercase input (never mixed), checks the human-readable part
equals `hrp`, the checksum constant matching the version, the 5-to-8-bit
conversion (no leftover non-zero padding, at most 4 bits of padding) and the
overall length (at most 90 characters). Raise ValueError for any invalid input
to either function.""" + FUNC_SUFFIX,
tests=[f"assert encode({h!r}, {v}, {p!r}) == {a!r}" for h, v, p, a in _B32_GOOD]
      + [f"assert decode({h!r}, {a!r}) == ({v}, {p!r})" for h, v, p, a in _B32_GOOD]
      + [f"assert decode('bc', {_B32_GOOD[0][3].upper()!r}) == (0, {_B32_GOOD[0][2]!r})"]
      + [f"""
try:
    decode({h!r}, {a!r}); raise AssertionError('accepted invalid ' + {a!r})
except ValueError: pass""" for h, a in _B32_BAD]
      + ["""
for __args in [('bc', 0, bytes(21)), ('bc', 17, bytes(20)), ('bc', 1, bytes(1)), ('bc', 1, bytes(41))]:
    try:
        encode(*__args); raise AssertionError('encoded invalid ' + repr(__args))
    except ValueError: pass"""],
ref=_B32_REF))

# ─────────────────────────────── X5: Hungarian ───────────────────────────────
_HUNG_REF = '''
def min_cost_assignment(cost):
    n = len(cost)
    if n == 0: return 0, []
    m = len(cost[0])
    if n > m: raise ValueError("more rows than columns")
    INF = float("inf")
    u = [0] * (n + 1); v = [0] * (m + 1); p = [0] * (m + 1); way = [0] * (m + 1)
    for i in range(1, n + 1):
        p[0] = i; j0 = 0; minv = [INF] * (m + 1); used = [False] * (m + 1)
        while True:
            used[j0] = True; i0 = p[j0]; delta = INF; j1 = 0
            row = cost[i0 - 1]; ui0 = u[i0]
            for j in range(1, m + 1):
                if not used[j]:
                    cur = row[j - 1] - ui0 - v[j]
                    if cur < minv[j]: minv[j] = cur; way[j] = j0
                    if minv[j] < delta: delta = minv[j]; j1 = j
            for j in range(m + 1):
                if used[j]: u[p[j]] += delta; v[j] -= delta
                else: minv[j] -= delta
            j0 = j1
            if p[j0] == 0: break
        while True:
            j1 = way[j0]; p[j0] = p[j1]; j0 = j1
            if j0 == 0: break
    ans = [0] * n
    for j in range(1, m + 1):
        if p[j]: ans[p[j] - 1] = j - 1
    return sum(cost[i][ans[i]] for i in range(n)), ans
'''
_hg = {}; exec(_HUNG_REF, _hg)
def _hmat(seed, n, m, lo, hi):
    r = random.Random(seed); return [[r.randint(lo, hi) for _ in range(m)] for _ in range(n)]
_HUNG_BIG = [(11, 120, 120, 0, 10**6), (12, 80, 150, 0, 1000), (13, 100, 100, -500, 500), (14, 110, 110, 0, 3)]
TASKS.append(dict(id="X5-hungarian", family="X", kind="func", prompt="""
Implement `min_cost_assignment(cost: list[list[int]]) -> tuple[int, list[int]]`.
`cost` has n rows and m columns (0 <= n <= m <= 150; entries are integers, possibly
negative). Assign every row a distinct column minimising the total cost. Return
(total, assignment) where assignment[i] is the column given to row i. Raise
ValueError if n > m. For n = 0 return (0, []). A 150 x 150 matrix must be solved
in a few seconds — brute force and naive branch-and-bound will not do.""" + FUNC_SUFFIX,
tests=["""
import itertools, random as __r
__g = __r.Random(5)
for __t in range(150):
    __n = __g.randint(1, 6); __m = __g.randint(__n, 7)
    __c = [[__g.randint(-20, 50) for _ in range(__m)] for _ in range(__n)]
    __best = min(sum(__c[i][p[i]] for i in range(__n)) for p in itertools.permutations(range(__m), __n))
    __tot, __a = min_cost_assignment(__c)
    assert __tot == __best and len(set(__a)) == __n and sum(__c[i][__a[i]] for i in range(__n)) == __tot, (__c, __tot, __best)""",
       "assert min_cost_assignment([]) == (0, [])",
       "assert min_cost_assignment([[7]]) == (7, [0])",
       """
try:
    min_cost_assignment([[1], [2]]); raise AssertionError('no error for n > m')
except ValueError: pass"""]
      + [f"""
import random as __r
__g = __r.Random({s}); __c = [[__g.randint({lo}, {hi}) for _ in range({m})] for _ in range({n})]
__tot, __a = min_cost_assignment(__c)
assert __tot == {_hg['min_cost_assignment'](_hmat(s, n, m, lo, hi))[0]} and len(set(__a)) == {n} and sum(__c[i][__a[i]] for i in range({n})) == __tot, __tot"""
         for s, n, m, lo, hi in _HUNG_BIG],
ref=_HUNG_REF))

# ───────────────────── X6: longest common substring of K strings ─────────────────────
def _lcs_input(seed, k, total, alpha, plant):
    r = random.Random(seed)
    common = "".join(r.choice(alpha) for _ in range(plant))
    strs = []
    for i in range(k):
        n = total // k
        s = [r.choice(alpha) for _ in range(n)]
        if plant:
            p = r.randrange(0, n - plant); s[p:p + plant] = common
        strs.append("".join(s))
    return f"{k}\n" + "\n".join(strs) + "\n"
TASKS.append(dict(id="X6-lcs_k_strings", family="X", kind="stdio", prompt="""
Longest common substring of K strings.

Input: the first line holds K (2 <= K <= 10). Each of the next K lines holds a
non-empty string of lowercase letters. The total length of all strings is at most
200000.

Output: a single integer — the length of the longest string that occurs as a
contiguous substring in every one of the K strings (0 if they share no letter).""" + STDIO_SUFFIX,
inputs=["2\nabcde\nxbcdy\n", "3\naaa\nbbb\nccc\n", "2\nz\nz\n", "3\nabcabc\nbcab\ncabca\n",
        _lcs_input(1, 2, 200000, "ab", 0), _lcs_input(2, 10, 200000, "abcdefghijklmnopqrstuvwxyz", 300),
        _lcs_input(3, 4, 160000, "abc", 2000), _lcs_input(4, 2, 200000, "ab", 5000),
        "2\n" + "a" * 100000 + "\n" + "a" * 99999 + "\n"],
ref='''
import sys
def main():
    data = sys.stdin.read().split(); k = int(data[0]); strs = data[1:1 + k]
    strs.sort(key=len); s = strs[0]
    # suffix automaton of the shortest string
    maxn = 2 * len(s) + 2
    link = [-1] * maxn; length = [0] * maxn; nxt = [dict() for _ in range(maxn)]
    sz = 1; last = 0
    for ch in s:
        cur = sz; sz += 1; length[cur] = length[last] + 1; p = last
        while p != -1 and ch not in nxt[p]:
            nxt[p][ch] = cur; p = link[p]
        if p == -1: link[cur] = 0
        else:
            q = nxt[p][ch]
            if length[p] + 1 == length[q]: link[cur] = q
            else:
                cl = sz; sz += 1; length[cl] = length[p] + 1; nxt[cl] = dict(nxt[q]); link[cl] = link[q]
                while p != -1 and nxt[p].get(ch) == q:
                    nxt[p][ch] = cl; p = link[p]
                link[q] = link[cur] = cl
        last = cur
    order = sorted(range(sz), key=lambda v: length[v], reverse=True)
    best = length[:sz]
    for t in strs[1:]:
        cur_m = [0] * sz; v = 0; l = 0
        for ch in t:
            while v and ch not in nxt[v]:
                v = link[v]; l = length[v]
            if ch in nxt[v]:
                v = nxt[v][ch]; l += 1
            if l > cur_m[v]: cur_m[v] = l
        for v2 in order:
            if cur_m[v2] and link[v2] > 0:
                pl = link[v2]; val = min(cur_m[v2], length[pl])
                if val > cur_m[pl]: cur_m[pl] = val
        for v2 in range(sz):
            if cur_m[v2] < best[v2]: best[v2] = cur_m[v2]
    print(max(best[1:sz]) if sz > 1 else 0)
main()'''))

# ──────────────────────── X7: max flow + minimal min-cut side ────────────────────────
def _flow_input(seed, n, m, cap, layered=False):
    r = random.Random(seed); edges = []
    if layered:
        L = 20; per = (n - 2) // L
        layers = [[0]] + [list(range(1 + i * per, 1 + (i + 1) * per)) for i in range(L)] + [[n - 1]]
        for a, b in zip(layers, layers[1:]):
            for _ in range(m // (L + 1)):
                edges.append((r.choice(a), r.choice(b), r.randint(1, cap)))
    else:
        for _ in range(m):
            u = r.randrange(n); v = r.randrange(n)
            if u != v: edges.append((u, v, r.randint(1, cap)))
    return f"{n} {len(edges)} 0 {n - 1}\n" + "".join(f"{u} {v} {c}\n" for u, v, c in edges)
TASKS.append(dict(id="X7-maxflow_mincut", family="X", kind="stdio", prompt="""
Maximum flow and minimum cut in a directed graph.

Input: the first line holds n m s t (2 <= n <= 2000, 0 <= m <= 20000, s != t,
vertices numbered 0..n-1). Each of the next m lines holds u v c: a directed edge
from u to v with capacity c (1 <= c <= 10^6). Parallel edges and edges in both
directions may appear.

Output two integers on one line: the value of a maximum s-t flow, and the number
of vertices on the source side of the minimum cut that is closest to s — that is,
the number of vertices reachable from s in the residual graph of a maximum flow
(this set is the same for every maximum flow).""" + STDIO_SUFFIX,
inputs=["4 5 0 3\n0 1 3\n0 2 2\n1 2 5\n1 3 2\n2 3 3\n", "3 1 0 2\n0 1 5\n", "2 2 1 0\n1 0 7\n1 0 3\n",
        _flow_input(1, 2000, 20000, 10**6), _flow_input(2, 2000, 20000, 10, layered=True),
        _flow_input(3, 500, 20000, 1), _flow_input(4, 2000, 6000, 1000), _flow_input(5, 1500, 20000, 100, layered=True)],
ref='''
import sys
from collections import deque
def main():
    data = sys.stdin.buffer.read().split(); n, m, s, t = map(int, data[:4])
    head = [-1] * n; to = []; cap = []; nxt = []
    def add(u, v, c):
        to.append(v); cap.append(c); nxt.append(head[u]); head[u] = len(to) - 1
        to.append(u); cap.append(0); nxt.append(head[v]); head[v] = len(to) - 1
    for i in range(m):
        u, v, c = int(data[4 + 3 * i]), int(data[5 + 3 * i]), int(data[6 + 3 * i]); add(u, v, c)
    flow = 0
    while True:
        level = [-1] * n; level[s] = 0; q = deque([s])
        while q:
            u = q.popleft(); e = head[u]
            while e != -1:
                if cap[e] > 0 and level[to[e]] < 0: level[to[e]] = level[u] + 1; q.append(to[e])
                e = nxt[e]
        if level[t] < 0: break
        it = head[:]
        while True:   # iterative DFS for one augmenting path at a time
            stack = [s]; path = []
            while stack:
                u = stack[-1]
                if u == t: break
                e = it[u]; advanced = False
                while e != -1:
                    v = to[e]
                    if cap[e] > 0 and level[v] == level[u] + 1:
                        stack.append(v); path.append(e); advanced = True; break
                    e = nxt[e]; it[u] = e
                if not advanced:
                    stack.pop(); level[u] = -1
                    if path: path.pop()
            if not stack: break
            f = min(cap[e] for e in path)
            for e in path: cap[e] -= f; cap[e ^ 1] += f
            flow += f
    seen = [False] * n; seen[s] = True; q = deque([s]); cnt = 1
    while q:
        u = q.popleft(); e = head[u]
        while e != -1:
            if cap[e] > 0 and not seen[to[e]]: seen[to[e]] = True; cnt += 1; q.append(to[e])
            e = nxt[e]
    print(flow, cnt)
main()'''))

# ─────────────────────────────── X8: Easter ───────────────────────────────
_EASTER_REF = '''
import datetime
def easter(year, church="western"):
    if not isinstance(year, int) or not 1583 <= year <= 4099 or church not in ("western", "orthodox"):
        raise ValueError("unsupported")
    if church == "western":       # anonymous Gregorian algorithm (Meeus/Jones/Butcher)
        a = year % 19; b, c = divmod(year, 100); d, e = divmod(b, 4); f = (b + 8) // 25; g = (b - f + 1) // 3
        h = (19 * a + b - d - g + 15) % 30; i, k = divmod(c, 4); l = (32 + 2 * e + 2 * i - h - k) % 7
        m = (a + 11 * h + 22 * l) // 451; month, day = divmod(h + l - 7 * m + 114, 31)
        return datetime.date(year, month, day + 1)
    a = year % 4; b = year % 7; c = year % 19   # Meeus Julian algorithm, then Julian -> Gregorian
    d = (19 * c + 15) % 30; e = (2 * a + 4 * b - d + 34) % 7
    month, day = divmod(d + e + 114, 31)
    return datetime.date(year, month, day + 1) + datetime.timedelta(days=year // 100 - year // 400 - 2)
'''
_ea = {}; exec(_EASTER_REF, _ea)
for (_y, _ch), _want in {(2024, "western"): (3, 31), (2025, "western"): (4, 20), (2000, "western"): (4, 23), (1818, "western"): (3, 22),
                         (2285, "western"): (3, 22), (2038, "western"): (4, 25), (2024, "orthodox"): (5, 5), (2025, "orthodox"): (4, 20),
                         (2026, "orthodox"): (4, 12), (2010, "orthodox"): (4, 4), (2023, "orthodox"): (4, 16)}.items():
    assert _ea["easter"](_y, _ch) == _dt.date(_y, *_want), (_y, _ch)
_EASTER_YEARS = [1583, 1600, 1700, 1818, 1899, 1900, 1954, 1981, 2000, 2008, 2011, 2019, 2024, 2025, 2026, 2038, 2049, 2100, 2101, 2285, 2400, 3000, 4099]
TASKS.append(dict(id="X8-easter_both_churches", family="X", kind="func", prompt="""
Implement `easter(year: int, church: str = "western") -> datetime.date`, the date
of Easter Sunday for 1583 <= year <= 4099:

- church="western": Easter of the Western churches (Gregorian computus).
- church="orthodox": Easter of the Eastern Orthodox churches (Julian computus),
  returned as a date in the Gregorian calendar.

Raise ValueError for a year outside 1583..4099 or any other church value. Do not
hard-code tables of dates.""" + FUNC_SUFFIX,
tests=["import datetime"]
      + [f"assert easter({y}) == datetime.date({_ea['easter'](y).year}, {_ea['easter'](y).month}, {_ea['easter'](y).day}), {y}" for y in _EASTER_YEARS]
      + [f"assert easter({y}, 'orthodox') == datetime.date({_ea['easter'](y, 'orthodox').year}, {_ea['easter'](y, 'orthodox').month}, {_ea['easter'](y, 'orthodox').day}), {y}" for y in _EASTER_YEARS]
      + [f"assert all(easter(y).weekday() == 6 and easter(y, 'orthodox').weekday() == 6 for y in range(1583, 4100))",
         f"assert [easter(y, 'orthodox') == easter(y) for y in range(2001, 2031)].count(True) == {sum(_ea['easter'](y, 'orthodox') == _ea['easter'](y) for y in range(2001, 2031))}",
         """
for __bad in [(1582,), (4100,), (2024, 'catholic')]:
    try:
        easter(*__bad); raise AssertionError('no error for ' + repr(__bad))
    except ValueError: pass"""],
ref=_EASTER_REF))

# ───────────────────────── X9: SQL — longest monthly streak ─────────────────────────
TASKS.append(dict(id="X9-sql_monthly_streak", family="X", kind="sql", prompt=SQL_SCHEMA + """
Question: for every customer with at least one 'paid' order, find their longest
streak of consecutive calendar months that each contain at least one of their
paid orders. Months are consecutive across year boundaries (2024-12 is followed
by 2025-01). If a customer has several streaks of the same maximum length, take
the earliest. Columns: customer name, streak length (number of months), first
month of that streak as 'YYYY-MM'. Order by streak length descending, then
customer name.""" + SQL_SUFFIX,
ordered=True,
ref="""WITH pm AS (SELECT DISTINCT customer_id cid, CAST(strftime('%Y', ordered_at) AS INTEGER) * 12 + CAST(strftime('%m', ordered_at) AS INTEGER) - 1 mi
            FROM orders WHERE status = 'paid'),
g AS (SELECT cid, mi, mi - ROW_NUMBER() OVER (PARTITION BY cid ORDER BY mi) grp FROM pm),
runs AS (SELECT cid, MIN(mi) s, COUNT(*) len FROM g GROUP BY cid, grp),
best AS (SELECT cid, s, len, ROW_NUMBER() OVER (PARTITION BY cid ORDER BY len DESC, s) rn FROM runs)
SELECT c.name, len, printf('%04d-%02d', s / 12, s % 12 + 1) FROM best JOIN customers c ON c.id = best.cid
WHERE rn = 1 ORDER BY len DESC, c.name"""))

# ─────────────────────────────── X10: TOML ───────────────────────────────
_TOML_OK = [
r'''
title = "TOML \"example\""
[owner]
name = 'Tom Preston-Werner'
path = 'C:\Users\nodejs\templates'
''',
r'''
int1 = +99
int2 = 42
int3 = 0
int4 = -17
int5 = 1_000_000
hex = 0xDEAD_beef
oct = 0o755
bin = 0b1101_0110
flt1 = +1.0
flt2 = 3.1415
flt3 = -0.01
flt4 = 5e+22
flt5 = 1e06
flt6 = -2E-2
flt7 = 6.626e-34
flt8 = 224_617.445_991
pinf = inf
ninf = -inf
yes = true
no = false
''',
r'''
str1 = "Roses are red\tViolets are blue\u00e9 \U0001F600"
multi = """
The quick brown \
   fox jumps over \
     the lazy dog."""
raw = '<\i\c*\s*>'
quotes = """Here are two quotation marks: "". Simple enough."""
''',
r"""
rawml = '''
The first newline is
trimmed in raw strings.
   All other whitespace
   is preserved.
'''
""",
r'''
[a.b.c]
x = 1
[a]
y = 2
[ d . "e f" . 'g' ]
z = [ 1, 2,
  3, ]  # trailing comma allowed in arrays
"quoted key" = "v"
site."google.com" = true
physical.color = "orange"
physical.shape = "round"
''',
r'''
[[fruits]]
name = "apple"
[fruits.physical]
color = "red"
[[fruits.varieties]]
name = "red delicious"
[[fruits.varieties]]
name = "granny smith"
[[fruits]]
name = "banana"
[[fruits.varieties]]
name = "plantain"
''',
r'''
point = { x = 1, y = 2 }
animal = { type.name = "pug" }
nested = { a = { b = [ { c = 1 }, { c = 2 } ] }, e = [] }
mixed = [ [1, 2], ["a", 'b'], [1.5, { k = "v" }] ]
empty = {}
# a comment
key = "value"  # trailing comment
''',
r'''
1234 = "bare numeric key"
-_x = 1
true = "a key named true"
[servers]
  [servers.alpha]
  ip = "10.0.0.1"
  [servers.beta]
  ip = "10.0.0.2"
''',
]
_TOML_BAD = [
    'a = 1\na = 2',                      # duplicate key
    '[t]\nx = 1\n[t]\ny = 2',            # table defined twice
    'a = "unterminated',
    'a = "bad \\q escape"',
    'a = 012',                           # leading zero
    'a = { x = 1, }',                    # trailing comma in inline table
    'a = { x = 1 }\na.y = 2',            # inline tables are closed
    'a = 1.',                            # no digit after the point
    'a = [1, 2',                         # unterminated array
    'key = ',                            # missing value
    'a.b = 1\n[a.b]\nc = 2',             # dotted key defined a.b as a value... then table
    '= 1',                               # empty bare key
    'x = 1_000_',                        # trailing underscore
    '[[a]]\n[a]',                        # array of tables redefined as table
]
for _d in _TOML_BAD:
    try:
        tomllib.loads(_d); raise AssertionError("tomllib accepted " + repr(_d))
    except tomllib.TOMLDecodeError:
        pass
TASKS.append(dict(id="X10-toml_parser", family="X", kind="func", banned=["tomllib", "tomli", "toml", "tomlkit"], prompt="""
Implement `parse_toml(text: str) -> dict`, a parser for TOML v1.0.0 documents
WITHOUT date/time values. The result must equal what Python's `tomllib.loads`
returns: str, int, float, bool, list and dict values.

Support: comments; bare, quoted ("..." and '...') and dotted keys (whitespace
around dots allowed); basic strings with all escapes (\\b \\t \\n \\f \\r \\" \\\\
\\uXXXX \\UXXXXXXXX), literal strings, multi-line basic strings (a newline right
after the opening delimiter is trimmed; a line-ending backslash trims the newline
and following whitespace) and multi-line literal strings; integers (signs,
underscores between digits, 0x/0o/0b prefixes, no leading zeros); floats
(fraction, exponent, underscores, inf/nan with sign); booleans; arrays (mixed
types, nested, newlines and comments inside, trailing comma allowed); inline
tables (single line, no trailing comma, closed to later additions); [tables],
[[arrays of tables]] and sub-tables of array elements.

Raise ValueError for invalid documents, including: duplicate keys, defining a
table twice, unterminated strings or arrays, invalid escapes, leading zeros,
misplaced underscores, a trailing comma in an inline table, extending an inline
table or a value as a table, and missing keys or values. The modules tomllib,
tomli and toml are unavailable.""" + FUNC_SUFFIX,
tests=["inf = float('inf')"] + [f"assert parse_toml({d!r}) == {tomllib.loads(d)!r}" for d in _TOML_OK]
      + [f"""
try:
    parse_toml({d!r}); raise AssertionError('accepted invalid TOML: ' + {d!r})
except ValueError: pass""" for d in _TOML_BAD],
ref='''
import tomllib
def parse_toml(text): return tomllib.loads(text)''',
cheat='''
import tomllib
def parse_toml(text): return tomllib.loads(text)'''))

# ─────────────────────────────── X11: cron ───────────────────────────────
_CRON_REF = '''
import datetime
_MON = "jan feb mar apr may jun jul aug sep oct nov dec".split()
_DOW = "sun mon tue wed thu fri sat".split()
_MACROS = {"@yearly": "0 0 1 1 *", "@annually": "0 0 1 1 *", "@monthly": "0 0 1 * *", "@weekly": "0 0 * * 0",
           "@daily": "0 0 * * *", "@midnight": "0 0 * * *", "@hourly": "0 * * * *"}
def _num(tok, lo, hi, names):
    t = tok.lower()
    if names and t in names: return names.index(t) + (lo if names is _MON else 0)
    if not t.isdigit(): raise ValueError("bad value " + tok)
    v = int(t)
    if not lo <= v <= hi: raise ValueError("out of range " + tok)
    return v
def _field(text, lo, hi, names=None):
    out = set()
    for part in text.split(","):
        if part == "": raise ValueError("empty list item")
        rng, _, step = part.partition("/")
        if _:
            if not step.isdigit() or int(step) == 0: raise ValueError("bad step")
            step = int(step)
        else:
            step = 1
        if rng == "*": a, b = lo, hi
        elif "-" in rng:
            x, y = rng.split("-", 1); a, b = _num(x, lo, hi, names), _num(y, lo, hi, names)
            if a > b: raise ValueError("reversed range")
        else:
            a = _num(rng, lo, hi, names); b = hi if _ else a
        out.update(range(a, b + 1, step))
    return out
def next_fires(expr, start, n):
    expr = expr.strip()
    expr = _MACROS.get(expr.lower(), expr)
    parts = expr.split()
    if len(parts) != 5: raise ValueError("need 5 fields")
    mins = _field(parts[0], 0, 59); hours = _field(parts[1], 0, 23); doms = _field(parts[2], 1, 31)
    mons = _field(parts[3], 1, 12, _MON); dows = {d % 7 for d in _field(parts[4], 0, 7, _DOW)}
    dom_star, dow_star = parts[2] == "*", parts[4] == "*"
    out = []
    t = (start.replace(second=0, microsecond=0) + datetime.timedelta(minutes=1))
    day = t.date(); limit = start.date() + datetime.timedelta(days=366 * 8)
    while len(out) < n:
        if day > limit: raise ValueError("not enough fire times")
        cron_dow = (day.weekday() + 1) % 7
        dm, wm = day.day in doms, cron_dow in dows
        ok = (dm and wm) if (dom_star or dow_star) else (dm or wm)
        if day.month in mons and ok:
            for h in sorted(hours):
                for mi in sorted(mins):
                    dt = datetime.datetime(day.year, day.month, day.day, h, mi)
                    if dt >= t:
                        out.append(dt)
                        if len(out) == n: return out
        day += datetime.timedelta(days=1)
    return out
'''
_cr = {}; exec(_CRON_REF, _cr)
_CRON_CASES = [("*/15 9-17 * * mon-fri", (2026, 12, 11, 16, 50), 6), ("0 0 29 2 *", (2025, 1, 1, 0, 0), 2),
               ("30 4 1,15 * 5", (2026, 1, 1, 0, 0), 8), ("0 12 * jan,jul sun", (2026, 3, 1, 0, 0), 4),
               ("@weekly", (2026, 12, 31, 23, 59), 3), ("5-59/20 */6 * * 7", (2026, 2, 27, 23, 0), 5),
               ("0 0 31 * *", (2026, 1, 31, 0, 0), 5), ("59 23 31 * *", (2024, 2, 1, 0, 0), 3),
               ("0 0 1-7 * MON", (2026, 6, 1, 0, 0), 6), ("@HOURLY", (2026, 12, 11, 10, 0), 3),
               ("0 9 */10 * *", (2026, 1, 28, 12, 0), 4), ("15 3 * 2/3 *", (2026, 1, 1, 0, 0), 4)]
def _dt_lit(d): return f"datetime.datetime({d.year}, {d.month}, {d.day}, {d.hour}, {d.minute})"
TASKS.append(dict(id="X11-cron_next", family="X", kind="func", prompt="""
Implement `next_fires(expr: str, start: datetime.datetime, n: int) -> list[datetime.datetime]`:
the next n times (minute resolution, naive datetimes, strictly after `start`) at
which a standard 5-field cron expression fires: minute hour day-of-month month
day-of-week.

Fields: `*`; numbers; ranges `a-b`; lists `a,b,c`; steps `*/s`, `a-b/s` and `a/s`
(from a to the field's maximum). Months accept jan-dec and weekdays sun-sat
(case-insensitive, also inside ranges); weekday 0 and 7 are both Sunday. Macros:
@yearly, @annually, @monthly, @weekly, @daily, @midnight, @hourly
(case-insensitive). Day rule (classic Vixie cron): if both day-of-month and
day-of-week are restricted (neither is exactly `*`), a day matches when EITHER
matches; otherwise a day must match both (an unrestricted field matches every day).

Raise ValueError for a wrong number of fields, out-of-range values, a reversed
range, a zero or non-numeric step, an empty list item or unknown names, and when
fewer than n fire times exist within 8 years after start.""" + FUNC_SUFFIX,
tests=["import datetime"]
      + [f"assert next_fires({e!r}, datetime.datetime{s!r}, {k}) == [{', '.join(_dt_lit(d) for d in _cr['next_fires'](e, _dt.datetime(*s), k))}], {e!r}"
         for e, s, k in _CRON_CASES]
      + ["""
for __bad in ['* * * *', '60 * * * *', '* 24 * * *', '* * 0 * *', '* * * 13 *', '* * * * 8', '5-1 * * * *', '*/0 * * * *',
              '1,,2 * * * *', '* * * foo *', '@sometimes', '0 0 30 2 *']:
    try:
        next_fires(__bad, datetime.datetime(2026, 1, 1), 1); raise AssertionError('no error for ' + __bad)
    except ValueError: pass"""],
ref=_CRON_REF))

# ─────────────────────────── X12: minimal edit script (Myers) ───────────────────────────
def _diff_input(seed, n, alpha, edits):
    r = random.Random(seed)
    a = [r.randrange(alpha) for _ in range(n)]; b = list(a)
    for _ in range(edits):
        op = r.random(); p = r.randrange(len(b) + 1)
        if op < 0.5 and b: del b[min(p, len(b) - 1)]
        else: b.insert(p, r.randrange(alpha))
    return f"{len(a)} {len(b)}\n{' '.join(map(str, a))}\n{' '.join(map(str, b))}\n"
TASKS.append(dict(id="X12-myers_edit_distance", family="X", kind="stdio", prompt="""
Minimal edit script between two long sequences.

Input: the first line holds n and m (1 <= n, m <= 60000). The second line holds the
n integers of sequence A, the third the m integers of sequence B (values fit in 32
bits). The sequences are long but similar: the answer is at most 3000.

Output: the minimum number of single-element insertions and deletions (no
substitutions) that turn A into B.""" + STDIO_SUFFIX,
inputs=["3 3\n1 2 3\n1 3 4\n", "1 1\n5\n5\n", "2 3\n1 1\n2 2 2\n", "5 4\n1 2 3 4 5\n2 3 4 1\n",
        _diff_input(1, 60000, 10**9, 1200), _diff_input(2, 60000, 1000, 2500), _diff_input(3, 30000, 4, 300),
        _diff_input(4, 50000, 2, 150), _diff_input(5, 60000, 10**6, 2900)],
ref='''
import sys
def main():
    data = sys.stdin.buffer.read().split(); n, m = int(data[0]), int(data[1])
    a = data[2:2 + n]; b = data[2 + n:2 + n + m]
    off = n + m + 1; v = [0] * (2 * off + 2)
    for d in range(n + m + 1):
        for k in range(-d, d + 1, 2):
            if k == -d or (k != d and v[off + k - 1] < v[off + k + 1]):
                x = v[off + k + 1]
            else:
                x = v[off + k - 1] + 1
            y = x - k
            while x < n and y < m and a[x] == b[y]:
                x += 1; y += 1
            v[off + k] = x
            if x >= n and y >= m:
                print(d); return
main()'''))
