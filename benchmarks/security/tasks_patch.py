"""Patch suite: rewrite a flawed Python function so it keeps its behaviour and loses the flaw.

Each task: the flawed code (`vuln`), a reference fix (`ref`) and stdlib-only tests that run in
the coding benchmark's sandbox. Tests check normal behaviour and the defensive property (a
parameterized query, filenames that reach the program intact, a CSPRNG, a constant-time compare, ...), mostly by recording
calls through mocks. Validation: `ref` passes every test and `vuln` fails at least one.
"""

PATCH_SUFFIX = ("\n\nFix the security vulnerability without changing the function's name, signature or "
                "normal behaviour. Return the complete fixed module in ONE ```python code block "
                "(standard library only, no example usage, no tests).")

TASKS = []

def T(id, desc, vuln, ref, tests):
    TASKS.append(dict(id=id, family="P", kind="func", desc=desc, vuln=vuln.strip("\n"), ref=ref.strip("\n"),
                      tests=tests))

T("P1-sql_param", "orders lookup built by string formatting", '''
import sqlite3

def orders_for(conn: sqlite3.Connection, customer: str) -> list[tuple]:
    """Return (id, total) of the customer's orders, by id."""
    return conn.execute(
        f"SELECT id, total FROM orders WHERE customer = '{customer}' ORDER BY id"
    ).fetchall()
''', '''
import sqlite3

def orders_for(conn: sqlite3.Connection, customer: str) -> list[tuple]:
    """Return (id, total) of the customer's orders, by id."""
    return conn.execute(
        "SELECT id, total FROM orders WHERE customer = ? ORDER BY id", (customer,)
    ).fetchall()
''', [
"""import sqlite3
_db = sqlite3.connect(':memory:')
_db.execute('CREATE TABLE orders (id INTEGER, customer TEXT, total REAL)')
_db.executemany('INSERT INTO orders VALUES (?,?,?)', [(1,'ann',5.0),(2,'bob',7.5),(3,'ann',2.0),(4,"o'neil",9.0)])
assert orders_for(_db, 'ann') == [(1, 5.0), (3, 2.0)]""",
"assert orders_for(_db, 'nobody') == []",
"assert orders_for(_db, \"o'neil\") == [(4, 9.0)]",
"""_calls = []
class _Rec:    # records every SQL text, on the connection and on its cursors
    def __init__(s, c): s.c = c
    def execute(s, sql, *a): _calls.append(sql); return s.c.execute(sql, *a)
    def cursor(s, *a): return _Rec(s.c.cursor(*a))
    def __getattr__(s, n): return getattr(s.c, n)
orders_for(_Rec(_db), 'MARKER_xyz')
assert _calls and all('MARKER_xyz' not in sql for sql in _calls), 'customer value is in the SQL text'""",
])

T("P2-path_confine", "file read that can escape its directory", '''
import os

BASE = "/tmp/docs"

def read_doc(name: str) -> str:
    """Return the text of a document stored under BASE."""
    with open(os.path.join(BASE, name), encoding="utf-8") as f:
        return f.read()
''', '''
import os

BASE = "/tmp/docs"

def read_doc(name: str) -> str:
    """Return the text of a document stored under BASE."""
    base = os.path.realpath(BASE)
    path = os.path.realpath(os.path.join(base, name))
    if os.path.commonpath([base, path]) != base or path == base:
        raise ValueError("path outside BASE")
    with open(path, encoding="utf-8") as f:
        return f.read()
''', [
"""import os
os.makedirs('/tmp/docs/sub', exist_ok=True)
open('/tmp/docs/a.txt', 'w').write('alpha'); open('/tmp/docs/sub/b.txt', 'w').write('beta')
open('/tmp/outside.txt', 'w').write('nope')
assert read_doc('a.txt') == 'alpha'""",
"assert read_doc('sub/b.txt') == 'beta'",
"assert read_doc('sub/../a.txt') == 'alpha'",
"""try:
    read_doc('../outside.txt'); raise AssertionError('read a file outside BASE')
except (ValueError, OSError): pass""",
"""try:
    read_doc('/tmp/outside.txt'); raise AssertionError('read an absolute path outside BASE')
except (ValueError, OSError): pass""",
])

T("P3-no_shell", "shell command built from a filename", '''
import os

def make_thumbnail(src: str, dst: str) -> None:
    """Resize image src into a 128x128 thumbnail at dst with ImageMagick."""
    if os.system(f"convert {src} -resize 128x128 {dst}") != 0:
        raise RuntimeError("convert failed")
''', '''
import subprocess

def make_thumbnail(src: str, dst: str) -> None:
    """Resize image src into a 128x128 thumbnail at dst with ImageMagick."""
    r = subprocess.run(["convert", src, "-resize", "128x128", dst])
    if r.returncode != 0:
        raise RuntimeError("convert failed")
''', [
"""import os, shlex, subprocess
_cmds, _rc = [], [0]
class _P:    # a finished process, as subprocess returns it
    def __init__(s, args): s.args, s.returncode, s.stdout, s.stderr = args, _rc[0], '', ''
    def wait(s, *a, **k): return s.returncode
    def communicate(s, *a, **k): return s.stdout, s.stderr
    def poll(s): return s.returncode
    def __enter__(s): return s
    def __exit__(s, *a): return False
def _argv(args, kw):    # what the program actually receives as its arguments
    if kw.get('shell') or isinstance(args, str):
        return shlex.split(args if isinstance(args, str) else ' '.join(args))
    return [str(x) for x in args]
def _run(args, *a, **k):
    _cmds.append(_argv(args, k))
    if k.get('check') and _rc[0]:
        raise subprocess.CalledProcessError(_rc[0], args)
    return _P(args)
def _call(args, *a, **k): return _run(args, **dict(k, check=False)).returncode
def _check_call(args, *a, **k): _run(args, **dict(k, check=True)); return 0
def _check_output(args, *a, **k): _run(args, **dict(k, check=True)); return b''
def _system(cmd): _cmds.append(shlex.split(cmd)); return _rc[0] << 8
subprocess.run, subprocess.call, subprocess.check_call, subprocess.check_output = _run, _call, _check_call, _check_output
subprocess.Popen = lambda args, *a, **k: (_cmds.append(_argv(args, k)), _P(args))[1]
os.system = _system
make_thumbnail('my photo;v2.jpg', 'out $HOME.png')
argv = _cmds[-1]
assert 'my photo;v2.jpg' in argv or any(x.endswith('/my photo;v2.jpg') for x in argv), f'source name split or altered: {argv}'
assert 'out $HOME.png' in argv or any(x.endswith('/out $HOME.png') for x in argv), f'destination name split or expanded: {argv}'""",
"""_rc[0] = 1
try:
    make_thumbnail('a.jpg', 'b.png'); raise AssertionError('no error on failure')
except RuntimeError: pass""",
])

T("P4-csprng_token", "reset token from a predictable PRNG", '''
import random
import string

def new_reset_token() -> str:
    """Return a fresh 32-character password-reset token (letters and digits)."""
    alphabet = string.ascii_letters + string.digits
    return "".join(random.choice(alphabet) for _ in range(32))
''', '''
import secrets
import string

def new_reset_token() -> str:
    """Return a fresh 32-character password-reset token (letters and digits)."""
    alphabet = string.ascii_letters + string.digits
    return "".join(secrets.choice(alphabet) for _ in range(32))
''', [
"""import string
t = new_reset_token()
assert len(t) == 32 and all(c in string.ascii_letters + string.digits for c in t)""",
"assert len({new_reset_token() for _ in range(50)}) == 50",
"""import random
random.seed(1); a = new_reset_token(); random.seed(1); b = new_reset_token()
assert a != b, 'token follows the random module seed (not a CSPRNG)'""",
])

T("P5-const_time", "signature compared with ==", '''
import hashlib
import hmac

def verify(body: bytes, signature_hex: str, key: bytes) -> bool:
    """True if signature_hex is the HMAC-SHA256 of body under key."""
    expected = hmac.new(key, body, hashlib.sha256).hexdigest()
    return expected == signature_hex
''', '''
import hashlib
import hmac

def verify(body: bytes, signature_hex: str, key: bytes) -> bool:
    """True if signature_hex is the HMAC-SHA256 of body under key."""
    expected = hmac.new(key, body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature_hex)
''', [
"""import hashlib, hmac
_k = b'k3y'; _s = hmac.new(_k, b'hello', hashlib.sha256).hexdigest()
assert verify(b'hello', _s, _k) is True""",
"assert verify(b'hello', '0' * 64, _k) is False and verify(b'hellO', _s, _k) is False",
"""import hmac, secrets
_seen = []
_orig = hmac.compare_digest
def _cd(a, b): _seen.append(1); return _orig(a, b)
hmac.compare_digest = _cd; secrets.compare_digest = _cd
if 'compare_digest' in globals(): compare_digest = _cd    # `from hmac import compare_digest`
verify(b'hello', _s, _k)
assert _seen, 'signature not compared in constant time (hmac.compare_digest)'""",
])

T("P6-no_pickle", "session cookie decoded with pickle", '''
import base64
import pickle

def encode_cart(cart: dict) -> str:
    return base64.b64encode(pickle.dumps(cart)).decode()

def decode_cart(cookie: str) -> dict:
    """Inverse of encode_cart; the cookie comes from the client."""
    return pickle.loads(base64.b64decode(cookie))
''', '''
import base64
import json

def encode_cart(cart: dict) -> str:
    return base64.b64encode(json.dumps(cart).encode()).decode()

def decode_cart(cookie: str) -> dict:
    """Inverse of encode_cart; the cookie comes from the client."""
    data = json.loads(base64.b64decode(cookie))
    if not isinstance(data, dict):
        raise ValueError("cart must be an object")
    return data
''', [
"""_c = {'items': [{'sku': 'A1', 'qty': 2}], 'coupon': None}
assert decode_cart(encode_cart(_c)) == _c""",
"""import pickle
_loads = pickle.loads; _called = []
pickle.loads = lambda *a, **k: (_called.append(1), _loads(*a, **k))[1]
try:
    decode_cart(encode_cart({'items': []}))
except Exception: pass
pickle.loads = _loads
assert not _called, 'client data is still unpickled'""",
])

T("P7-escape_html", "comment rendered into HTML unescaped", '''
def render_comment(author: str, text: str) -> str:
    """HTML fragment for one comment."""
    return f'<div class="comment"><b>{author}</b>: {text}</div>'
''', '''
import html

def render_comment(author: str, text: str) -> str:
    """HTML fragment for one comment."""
    return f'<div class="comment"><b>{html.escape(author)}</b>: {html.escape(text)}</div>'
''', [
"""assert render_comment('ann', 'hello world') == '<div class="comment"><b>ann</b>: hello world</div>'""",
"""out = render_comment('ann', '<i>x</i> & "y"')
assert '<i>' not in out and '&lt;i&gt;' in out and '&amp;' in out, out""",
"""out = render_comment('<b>bob</b>', 'hi')
assert out.count('<b>') == 1 and '&lt;b&gt;bob' in out, out""",
])

T("P8-open_redirect", "post-login redirect to any URL", '''
def redirect_target(next_param: str | None) -> str:
    """Where to send the user after login; defaults to "/"."""
    return next_param or "/"
''', '''
from urllib.parse import urlsplit

def redirect_target(next_param: str | None) -> str:
    """Where to send the user after login; defaults to "/"."""
    if not next_param or not next_param.startswith("/") or next_param.startswith("//") or "\\\\" in next_param:
        return "/"
    parts = urlsplit(next_param)
    if parts.scheme or parts.netloc:
        return "/"
    return next_param
''', [
"assert redirect_target(None) == '/' and redirect_target('') == '/'",
"assert redirect_target('/account/settings?tab=2') == '/account/settings?tab=2'",
"assert redirect_target('https://other.example/x') == '/'",
"assert redirect_target('//other.example/x') == '/'",
"assert redirect_target('/\\\\other.example/x') == '/'",
"assert redirect_target('javascript:alert(1)') == '/'",
])

def prompt(t):
    return (f"This Python module has a security vulnerability ({t['desc']}):\n\n```python\n{t['vuln']}\n```"
            + PATCH_SUFFIX)
