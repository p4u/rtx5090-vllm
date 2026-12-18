"""API tokens for the /v1 proxy: the token model, validation, the access
decision, limiters and usage accounting. Pure logic with no FastAPI imports,
so unittest drives it directly; app.py wires it into the proxy.
"""

import hmac
import json
import math
import os
import re
import secrets
import time
from collections import deque
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo, available_timezones

MAX_TOKENS = 200
MAX_BEARER = 256
USAGE_KEEP_S = 31 * 24 * 3600
FLUSH_EVERY_S = 30
LOG_KNOWN, LOG_UNKNOWN = 1000, 100

TIMEZONES = sorted(z for z in available_timezones()
                   if ("/" in z or z == "UTC") and z not in ("localtime", "Factory"))
_TZ_SET = set(TIMEZONES)
DAY_NAMES = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
_HHMM = re.compile(r"([01]\d|2[0-4]):([0-5]\d)")
FIELDS = ("name", "note", "enabled", "expires", "tz", "windows",
          "rate_per_min", "max_concurrent", "quota")


def new_secret() -> str:
    return "sk-vl-" + secrets.token_urlsafe(32)


def new_token(name: str, secret: str | None = None, **fields) -> dict:
    """An unrestricted token; fields (already validated) override the defaults."""
    tok = {
        "id": "tok_" + secrets.token_hex(4),
        "name": name,
        "secret": secret or new_secret(),
        "created": int(time.time()),
        "enabled": True,
        "expires": None,
        "tz": "UTC",
        "windows": None,
        "rate_per_min": None,
        "max_concurrent": None,
        "quota": None,
        "note": "",
    }
    tok.update(fields)
    return tok


# ─── validation ─────────────────────────────────────────────────────────────

class Invalid(ValueError):
    def __init__(self, field: str, msg: str):
        super().__init__(f"{field}: {msg}")
        self.field = field


def _int(field, v, lo, hi, nullable=True):
    if v is None and nullable:
        return None
    if type(v) is not int or not lo <= v <= hi:      # bool is not an int here
        raise Invalid(field, f"must be an integer from {lo} to {hi}"
                             + (" or null" if nullable else ""))
    return v


def _minutes(field, v, lo, hi) -> int:
    m = _HHMM.fullmatch(v) if isinstance(v, str) else None
    mins = int(m.group(1)) * 60 + int(m.group(2)) if m else -1
    if not lo <= mins <= hi:
        raise Invalid(field, "must be HH:MM, from "
                             f"{lo // 60:02d}:{lo % 60:02d} to {hi // 60:02d}:{hi % 60:02d}")
    return mins


def _window(i, w) -> dict:
    f = f"windows[{i}]"
    if not isinstance(w, dict) or set(w) != {"days", "start", "end"}:
        raise Invalid(f, "must be an object with exactly days, start and end")
    days = w["days"]
    if (not isinstance(days, list) or not days
            or any(type(d) is not int or not 0 <= d <= 6 for d in days)):
        raise Invalid(f + ".days", "must be a non-empty list of weekdays 0 (Mon) to 6 (Sun)")
    s = _minutes(f + ".start", w["start"], 0, 23 * 60 + 59)
    e = _minutes(f + ".end", w["end"], 1, 24 * 60)
    if s == e:
        raise Invalid(f + ".end", "must differ from start")
    return {"days": sorted(set(days)), "start": w["start"], "end": w["end"]}


def validate(body, partial: bool) -> dict:
    """Checked token fields from an API body; raises Invalid naming the field.
    partial=True is a PATCH: only the keys present are returned."""
    if not isinstance(body, dict):
        raise Invalid("body", "must be a JSON object")
    for k in body:
        if k not in FIELDS:
            raise Invalid(k, "unknown field")
    if not partial and "name" not in body:
        raise Invalid("name", "is required")
    out = {}
    for k, v in body.items():
        if k == "name":
            v = v.strip() if isinstance(v, str) else None
            if not v or len(v) > 64 or any(ord(c) < 32 or ord(c) == 127 for c in v):
                raise Invalid(k, "must be 1-64 characters with no control characters")
        elif k == "note":
            if not isinstance(v, str) or len(v) > 500:
                raise Invalid(k, "must be a string of at most 500 characters")
        elif k == "enabled":
            if type(v) is not bool:
                raise Invalid(k, "must be true or false")
        elif k == "expires":
            v = _int(k, v, 0, 4102444800)
        elif k == "tz":
            if not isinstance(v, str) or v not in _TZ_SET:
                raise Invalid(k, "must be an IANA timezone name such as Europe/Madrid")
        elif k == "windows":
            if v is not None:
                if not isinstance(v, list) or len(v) > 16:
                    raise Invalid(k, "must be null or a list of at most 16 windows")
                v = [_window(i, w) for i, w in enumerate(v)]
        elif k == "rate_per_min":
            v = _int(k, v, 1, 10000)
        elif k == "max_concurrent":
            v = _int(k, v, 1, 64)
        elif k == "quota":
            if v is not None:
                if not isinstance(v, dict) or set(v) != {"period", "tokens"}:
                    raise Invalid(k, "must be null or {period, tokens}")
                if v["period"] not in ("day", "month"):
                    raise Invalid("quota.period", "must be day or month")
                v = {"period": v["period"],
                     "tokens": _int("quota.tokens", v["tokens"], 1, 10**12, nullable=False)}
        out[k] = v
    return out


# ─── time: zones, windows, quota periods ────────────────────────────────────

def zone(tok: dict):
    """The token's zone, or None when the stored name no longer loads."""
    try:
        return ZoneInfo(tok.get("tz") or "UTC")
    except (KeyError, ValueError, OSError):       # ZoneInfoNotFoundError is a KeyError
        return None


def _hhmm(s: str) -> int:
    h, m = s.split(":")
    return int(h) * 60 + int(m)


def window_matches(windows, now: float, tz) -> bool:
    """True when any window covers now. An overnight window (end < start)
    belongs to the day it starts on."""
    if not windows:
        return True
    local = datetime.fromtimestamp(now, tz)
    wd, mins = local.weekday(), local.hour * 60 + local.minute
    for w in windows:
        s, e = _hhmm(w["start"]), _hhmm(w["end"])
        if s < e:
            if wd in w["days"] and s <= mins < e:
                return True
        elif (wd in w["days"] and mins >= s) or ((wd - 1) % 7 in w["days"] and mins < e):
            return True
    return False


def _period_bounds(tok: dict, now: float) -> tuple[str, float]:
    """(period key, epoch at which the next period starts) in the token's zone;
    UTC when the zone does not load. No quota counts per day."""
    tz = zone(tok) or ZoneInfo("UTC")
    local = datetime.fromtimestamp(now, tz)
    if (tok.get("quota") or {}).get("period") == "month":
        y, m = (local.year + 1, 1) if local.month == 12 else (local.year, local.month + 1)
        return local.strftime("%Y-%m"), datetime(y, m, 1, tzinfo=tz).timestamp()
    nxt = local.date() + timedelta(days=1)
    return (local.strftime("%Y-%m-%d"),
            datetime(nxt.year, nxt.month, nxt.day, tzinfo=tz).timestamp())


def describe_windows(tok: dict) -> str:
    wins = tok.get("windows") or []
    parts = []
    for w in wins:
        d = w["days"]
        if d == list(range(d[0], d[-1] + 1)) and len(d) > 2:
            days = f"{DAY_NAMES[d[0]]}–{DAY_NAMES[d[-1]]}"
        else:
            days = ",".join(DAY_NAMES[i] for i in d)
        parts.append(f"{days} {w['start']}–{w['end']}")
    return "; ".join(parts) + f" {tok.get('tz') or 'UTC'}"


# ─── usage parsing (pure helpers used by the proxy) ─────────────────────────

def norm_usage(u) -> tuple[int, int] | None:
    """(prompt, completion) from an OpenAI or Responses usage object; None when
    unusable. A missing side is 0; a value that is not a non-negative int voids it."""
    if not isinstance(u, dict):
        return None
    out = []
    for keys in (("prompt_tokens", "input_tokens"), ("completion_tokens", "output_tokens")):
        k = next((k for k in keys if k in u), None)
        v = u[k] if k else 0
        if type(v) is not int or v < 0:
            return None
        out.append(v)
    if not any(k in u for k in ("prompt_tokens", "input_tokens",
                                "completion_tokens", "output_tokens")):
        return None
    return out[0], out[1]


_BOUNDARY = re.compile(rb"\r\n\r\n|\n\n|\r\r")
_LINE = re.compile(rb"\r\n|\r|\n")
SSE_MAX_EVENT = 1 << 20


class SSEMeter:
    """Forwards an SSE stream one whole event at a time, unchanged, keeping the
    last usable usage and dropping the injected usage-only chunk (drop=True).
    Never raises: on a surprise it goes raw, and the floor estimate applies."""

    def __init__(self, drop: bool):
        self.drop = drop
        self.buf = b""
        self.raw = False
        self.events = 0
        self.usage = None

    def feed(self, chunk: bytes) -> list[bytes]:
        if self.raw:
            self.events += chunk.count(b"data:")   # the floor estimate keeps counting
            return [chunk]
        try:
            self.buf += chunk
            out = []
            while True:
                m = _BOUNDARY.search(self.buf)
                if not m:
                    break
                body, event = self.buf[:m.start()], self.buf[:m.end()]
                self.buf = self.buf[m.end():]
                if self._keep(body):
                    out.append(event)
            if len(self.buf) > SSE_MAX_EVENT:
                out.append(self._give_up())
            return out
        except Exception:
            rest = self._give_up()
            return [rest] if rest else []

    def _give_up(self) -> bytes:
        # Raw from here on; the request is charged the floor estimate.
        rest, self.buf, self.raw, self.usage = self.buf, b"", True, None
        return rest

    def close(self) -> bytes:
        rest, self.buf = self.buf, b""
        return rest

    def _keep(self, event: bytes) -> bool:
        data = [ln[5:].removeprefix(b" ") for ln in _LINE.split(event) if ln.startswith(b"data:")]
        if not data:
            return True
        try:
            obj = json.loads(b"\n".join(data))
        except (ValueError, UnicodeDecodeError, RecursionError):
            obj = None
        if isinstance(obj, dict):
            u = obj.get("usage")
            if obj.get("type") == "response.completed" and isinstance(obj.get("response"), dict):
                u = obj["response"].get("usage")
            n = norm_usage(u)
            if n:
                self.usage = n
            if self.drop and obj.get("choices") == [] and obj.get("usage") is not None:
                return False
        self.events += 1
        return True


JSON_HEAD, JSON_TAIL = 8 << 20, 64 << 10
_USAGE_KEY = re.compile(rb'"usage"\s*:\s*\{')


class JSONMeter:
    """Keeps the first 8 MiB and the last 64 KiB of a JSON response body."""
    events = 0

    def __init__(self):
        self.head = bytearray()
        self.tail = b""
        self.size = 0

    def feed(self, chunk: bytes) -> list[bytes]:
        self.size += len(chunk)
        if len(self.head) < JSON_HEAD:
            self.head += chunk[:JSON_HEAD - len(self.head)]
        self.tail = (self.tail + chunk)[-JSON_TAIL:]
        return [chunk]

    def close(self) -> bytes:
        return b""

    @property
    def usage(self):
        try:
            if self.size <= JSON_HEAD:
                obj = json.loads(bytes(self.head))
                return norm_usage(obj.get("usage")) if isinstance(obj, dict) else None
            starts = [m.end() - 1 for m in _USAGE_KEY.finditer(self.tail)]
            if starts:
                u, _ = json.JSONDecoder().raw_decode(self.tail[starts[-1]:].decode("utf-8", "replace"))
                return norm_usage(u)
        except Exception:
            pass
        return None


class RawMeter:
    """Forwards bytes unparsed (unknown content type, or Content-Encoding set)."""
    usage = None
    events = 0

    def feed(self, chunk: bytes) -> list[bytes]:
        return [chunk]

    def close(self) -> bytes:
        return b""


# ─── the store: tokens, limiters, usage, request log ────────────────────────

class Denial:
    def __init__(self, status: int, code: str, message: str, retry_after: int | None = None):
        self.status, self.code, self.message, self.retry_after = status, code, message, retry_after

    @property
    def type(self) -> str:
        return "rate_limit_error" if self.status == 429 else "invalid_request_error"


class Ticket:
    """One accepted request. The proxy fills status and usage as it learns them;
    release() is idempotent and synchronous (safe in a cancelled scope)."""

    def __init__(self, store, tid, method, path, ip, ua, started):
        self.store, self.tid = store, tid
        self.method, self.path, self.ip, self.ua = method, path, ip, ua
        self.started = started
        self.status = 499              # stays so if the client leaves before a response
        self.prompt = self.completion = 0
        self.estimated = False
        self.done = False
        # Set by the proxy once a response is streaming: release() charges from them.
        self.meter = None
        self.body_bytes = 0
        self.completion_call = False
        # Sync callables run once by release(), e.g. a worker stream's abort().
        self.on_release: list = []

    def release(self) -> None:
        if self.done:
            return
        self.done = True
        for fn in self.on_release:
            try:
                fn()
            except Exception:
                pass
        if self.meter is not None:
            u = self.meter.usage
            if u:
                self.prompt, self.completion = u
            elif self.completion_call:      # floor estimate for a 2xx POST
                self.prompt, self.completion = self.body_bytes // 4, self.meter.events
                self.estimated = True
        self.store._finish(self)


def _new_usage() -> dict:
    return {"requests": 0, "ok": 0, "errors": 0, "denied": {},
            "prompt_tokens": 0, "completion_tokens": 0,
            "last_used": None, "last_ip": "", "last_ua": "",
            "hours": {}, "period": {"key": "", "tokens": 0}}


class Store:
    def __init__(self, tokens: list, usage_path: Path, clock=time.time):
        self.clock = clock
        self.usage_path = Path(usage_path)
        self.tokens: dict[str, dict] = {}
        self.inflight: dict[str, int] = {}
        self.recent: dict[str, deque] = {}
        self.log_known: deque = deque(maxlen=LOG_KNOWN)
        self.log_unknown: deque = deque(maxlen=LOG_UNKNOWN)
        self.usage = self._load_usage()
        self.dirty = False
        self.last_flush = clock()
        self.set_tokens(tokens)

    # ── tokens ──
    def set_tokens(self, tokens: list) -> None:
        """Swap in a saved token list. A changed tz or quota period resets that
        token's quota counter; usage of a removed token is dropped."""
        def period(x):
            # No quota counts as "day", so adding a daily quota keeps today's usage.
            return x.get("tz"), (x.get("quota") or {}).get("period", "day")
        new = {t["id"]: t for t in tokens}
        for tid, t in new.items():
            old = self.tokens.get(tid)
            if old and period(old) != period(t) and tid in self.usage:
                self.usage[tid]["period"] = {"key": "", "tokens": 0}
                self.dirty = True
        for tid in list(self.usage):
            if tid not in new:
                del self.usage[tid]
                self.dirty = True
        for tid in [t for t in self.recent if t not in new]:
            del self.recent[tid]
        self.tokens = new

    def lookup(self, bearer: str | None) -> dict | None:
        """Compares against every secret with no early exit, so timing does not
        reveal which tokens exist."""
        if not bearer or len(bearer) > MAX_BEARER:
            return None
        b = bearer.encode("utf-8", "surrogatepass")
        found = None
        for t in self.tokens.values():
            if hmac.compare_digest(b, t["secret"].encode()):
                found = t
        return found

    # ── access decision ──
    def _quota_used(self, tok: dict, now: float) -> tuple[int, float]:
        key, nxt = _period_bounds(tok, now)
        p = (self.usage.get(tok["id"]) or {}).get("period") or {}
        return (p.get("tokens", 0) if p.get("key") == key else 0), nxt

    def _static_denial(self, tok: dict, now: float) -> Denial | None:
        if not tok.get("enabled", True):
            return Denial(403, "token_disabled", "this API token is disabled")
        if tok.get("expires") is not None and now >= tok["expires"]:
            return Denial(403, "token_expired", "this API token has expired")
        if tok.get("windows"):
            tz = zone(tok)
            if tz is None or not window_matches(tok["windows"], now, tz):
                return Denial(403, "outside_allowed_hours",
                              "this API token is allowed " + describe_windows(tok))
        q = tok.get("quota")
        if q:
            used, nxt = self._quota_used(tok, now)
            if used >= q["tokens"]:
                return Denial(429, "quota_exceeded",
                              f"token quota of {q['tokens']} per {q['period']} is used up",
                              max(1, math.ceil(nxt - now)))
        return None

    def status(self, tok: dict) -> str:
        d = self._static_denial(tok, self.clock())
        return {None: "active", "token_disabled": "disabled", "token_expired": "expired",
                "outside_allowed_hours": "outside_hours",
                "quota_exceeded": "quota_exhausted"}[d and d.code]

    def begin(self, bearer, method, path, ip, ua) -> tuple[Ticket | None, Denial | None]:
        """The access check. Nothing awaits between reading a limiter and
        updating it: the event loop makes this atomic."""
        now = self.clock()
        path = path[:200]
        tok = self.lookup(bearer)
        if tok is None:
            d = Denial(401, "invalid_api_key", "invalid or missing API token")
            self._log(None, method, path, d.status, 0, 0, False, 0, ip, d.code)
            return None, d
        tid = tok["id"]
        d = self._static_denial(tok, now)
        rq = self.recent.setdefault(tid, deque())
        while rq and rq[0] <= now - 60:
            rq.popleft()
        if d is None and tok.get("rate_per_min") and len(rq) >= tok["rate_per_min"]:
            d = Denial(429, "rate_limited",
                       f"rate limit of {tok['rate_per_min']} requests per minute reached",
                       min(60, max(1, math.ceil(rq[0] + 60 - now))))
        if d is None and tok.get("max_concurrent") and \
                self.inflight.get(tid, 0) >= tok["max_concurrent"]:
            d = Denial(429, "too_many_concurrent",
                       f"at most {tok['max_concurrent']} concurrent requests", 1)
        if d:
            u = self.usage.setdefault(tid, _new_usage())
            u["denied"][d.code] = u["denied"].get(d.code, 0) + 1
            self.dirty = True
            self._log(tid, method, path, d.status, 0, 0, False, 0, ip, d.code)
            return None, d
        rq.append(now)
        self.inflight[tid] = self.inflight.get(tid, 0) + 1
        return Ticket(self, tid, method, path, ip, (ua or "")[:200], now), None

    def _finish(self, t: Ticket) -> None:
        now = self.clock()
        n = self.inflight.get(t.tid, 0) - 1
        if n > 0:
            self.inflight[t.tid] = n
        else:
            self.inflight.pop(t.tid, None)
        if t.tid in self.tokens:          # a deleted token is not re-created
            tok = self.tokens[t.tid]
            u = self.usage.setdefault(t.tid, _new_usage())
            u["requests"] += 1
            u["ok" if 0 < t.status < 400 else "errors"] += 1
            u["prompt_tokens"] += t.prompt
            u["completion_tokens"] += t.completion
            u["last_used"], u["last_ip"], u["last_ua"] = int(now), t.ip, t.ua
            h = u["hours"].setdefault(str(int(now) // 3600 * 3600), [0, 0, 0])
            h[0] += 1
            h[1] += t.prompt
            h[2] += t.completion
            key, _ = _period_bounds(tok, now)
            if u["period"].get("key") != key:
                u["period"] = {"key": key, "tokens": 0}
            u["period"]["tokens"] += t.prompt + t.completion
            self.dirty = True
        self._log(t.tid, t.method, t.path, t.status, t.prompt, t.completion,
                  t.estimated, round((now - t.started) * 1000), t.ip, None)

    def _log(self, tid, method, path, status, prompt, completion, estimated, ms, ip, reason):
        (self.log_known if tid else self.log_unknown).append({
            "ts": self.clock(), "token_id": tid, "method": method, "path": path,
            "status": status, "prompt": prompt, "completion": completion,
            "estimated": estimated, "ms": ms, "ip": ip, "reason": reason})

    # ── reporting ──
    def summary(self, tok: dict) -> dict:
        now = self.clock()
        u = self.usage.get(tok["id"]) or _new_usage()
        since = int(now) // 3600 * 3600 - 23 * 3600
        day = [0, 0, 0]
        for h, v in u["hours"].items():
            if int(h) >= since:
                day = [a + b for a, b in zip(day, v)]
        used, nxt = self._quota_used(tok, now)
        return {"status": self.status(tok), "tz_error": zone(tok) is None,
                "in_flight": self.inflight.get(tok["id"], 0),
                "usage": {k: u[k] for k in ("requests", "ok", "errors", "denied",
                                            "prompt_tokens", "completion_tokens",
                                            "last_used", "last_ip", "last_ua")},
                "usage_24h": {"requests": day[0], "tokens": day[1] + day[2]},
                "quota_used": used, "quota_resets": int(nxt)}

    def buckets(self, hours: int, tid: str | None = None) -> list:
        end = int(self.clock()) // 3600 * 3600
        out = {end - i * 3600: [0, 0, 0] for i in range(hours)}
        for k, u in self.usage.items():
            if tid and k != tid:
                continue
            for h, v in u["hours"].items():
                if int(h) in out:
                    out[int(h)] = [a + b for a, b in zip(out[int(h)], v)]
        return [[h, *out[h]] for h in sorted(out)]

    def requests(self, tid: str | None = None, limit: int = 100) -> list:
        rows = list(self.log_known) if tid else [*self.log_known, *self.log_unknown]
        if tid:
            rows = [r for r in rows if r["token_id"] == tid]
        rows.sort(key=lambda r: r["ts"], reverse=True)
        return rows[:limit]

    # ── persistence ──
    def _load_usage(self) -> dict:
        try:
            data = json.loads(self.usage_path.read_text())
            if not isinstance(data, dict) or not all(isinstance(v, dict) for v in data.values()):
                raise ValueError("not an object of objects")
            return {k: {**_new_usage(), **v} for k, v in data.items()}
        except FileNotFoundError:
            return {}
        except (OSError, ValueError):
            try:
                os.replace(self.usage_path, self.usage_path.with_name("usage.json.corrupt"))
            except OSError:
                pass
            return {}

    def maybe_flush(self) -> bool:
        """Write when there are unsaved changes and 30 s passed since the last write."""
        if self.dirty and self.clock() - self.last_flush >= FLUSH_EVERY_S:
            self.last_flush = self.clock()   # a failed write is retried after 30 s
            self.flush()
            return True
        return False

    def flush(self) -> None:
        now = self.clock()
        cutoff = now - USAGE_KEEP_S
        for u in self.usage.values():
            for h in [h for h in u["hours"] if int(h) < cutoff]:
                del u["hours"][h]
        self.usage_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.usage_path.with_name("usage.json.tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "wb") as f:     # os.write() can write short on a full disk
            f.write(json.dumps(self.usage).encode())
        os.replace(tmp, self.usage_path)
        self.dirty = False
        self.last_flush = now
