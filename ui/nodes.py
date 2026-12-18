"""Multi-node hub, master side: worker control connections, one work connection
per proxied request or log stream, routing and hardware fit. The wire protocol
is in docs/specs/2026-12-18-multi-node-design.md. Uses Starlette's WebSocket
only: uvicorn loads the websocket library itself, so this imports on an image
without it."""

import asyncio
import hashlib
import hmac
import itertools
import json
import re
import secrets
import time
from collections import deque

import httpx
from starlette.responses import PlainTextResponse
from starlette.websockets import WebSocket, WebSocketDisconnect

import vllm_mgr

PROTO = 1
NAME_RE = re.compile(r"[a-z0-9][a-z0-9-]{0,31}")
MAX_FRAME = 1 << 20
BODY_FRAME = 64 << 10
QUEUE_FRAMES = 16
HELLO_TIMEOUT = 10
SID_TTL = 15
CLAIM_TTL = 120
START_TTL = 30
SAMPLE_EVERY = 5
LOGS_MAX = 512 << 10
RPC_TIMEOUT = {"start": 15, "logs": 30, "stop": 75}
LAUNCHING = ("preparing", "downloading", "loading")
TIMEOUT = httpx.Timeout(connect=5, read=None, write=None, pool=None)
_HEADER_NAME = re.compile(r"[!#$%&'*+.^_`|~0-9A-Za-z-]+")
_END = object()


class NodeError(Exception):
    """An RPC or node lookup failure, carrying the HTTP status it maps to."""

    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status, self.message = status, message


class _Protocol(Exception):
    """Close the websocket with this code (1008 protocol error, 4400 bad hello)."""

    def __init__(self, code: int, reason: str):
        super().__init__(reason)
        self.code = code


# ─── validation of worker data (display and routing only) ───────────────────

def _num(v, hi=1e9):
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    return v if -hi <= v <= hi else None      # also drops NaN and inf


def _str(v, n=256):
    return v[:n] if isinstance(v, str) else None


def _clean(v, depth=0):
    """Bounded copy of a JSON value: short strings, finite numbers, small containers."""
    if v is None or isinstance(v, bool):
        return v
    if isinstance(v, (int, float)):
        return _num(v, 1e18)
    if isinstance(v, str):
        return v[:2000]
    if depth >= 4:
        return None
    if isinstance(v, list):
        return [_clean(x, depth + 1) for x in v[:256]]
    if isinstance(v, dict):
        return {k[:64]: _clean(x, depth + 1) for k, x in list(v.items())[:256]
                if isinstance(k, str)}
    return None


def _dict(v):
    return _clean(v) if isinstance(v, dict) else None


def parse_hello(msg: dict, known: set) -> dict:
    """Validated hello; raises _Protocol(4400) on a bad one. Keys the master's
    run.sh does not know are dropped: a worker can only claim those."""
    proto = msg.get("proto")
    if msg.get("t") != "hello":
        raise _Protocol(4400, "expected hello")
    if proto != PROTO or isinstance(proto, bool):
        raise _Protocol(4400, f"protocol {str(proto)[:16]} unsupported, master speaks {PROTO}")
    name = msg.get("name")
    if not isinstance(name, str) or not NAME_RE.fullmatch(name) or name == "local":
        raise _Protocol(4400, "invalid node name")
    hw, images, models = msg.get("hw"), msg.get("images", []), msg.get("models", {})
    if not isinstance(hw, dict) or not isinstance(images, list) or not isinstance(models, dict):
        raise _Protocol(4400, "malformed hello")
    if len(images) > 64 or len(models) > 256:
        raise _Protocol(4400, "hello too large")
    clean_models = {}
    for key, m in models.items():
        if key in known and isinstance(m, dict):
            ram = m.get("min_ram_gib")
            clean_models[key] = {
                "min_ram_gib": ram if isinstance(ram, int) and not isinstance(ram, bool)
                and 0 <= ram <= 1 << 20 else None,
                "args": _str(m.get("args"), 64)}
    return {
        "name": name,
        "commit": _str(msg.get("commit"), 64),
        "hw": {"gpu_name": _str(hw.get("gpu_name"), 128),
               **{k: _num(hw.get(k), 1e7) for k in
                  ("vram_total_gib", "ram_total_gib", "ram_available_gib", "disk_free_gib", "cpu")}},
        "images": [i[:256] for i in images if isinstance(i, str)],
        "models": clean_models,
    }


def parse_status(msg: dict, known: set) -> dict:
    rk = msg.get("running_key")
    return {
        "running_key": rk if isinstance(rk, str) and rk in known else None,
        "served_model": _str(msg.get("served_model"), 128),
        "healthy": msg.get("healthy") is True,
        "launch": _dict(msg.get("launch")),
        "gpu": _dict(msg.get("gpu")),
        "metrics": _dict(msg.get("metrics")),
        "container": _dict(msg.get("container")),
        "ram_available_gib": _num(msg.get("ram_available_gib"), 1e7),
        "disk_free_gib": _num(msg.get("disk_free_gib"), 1e9),
    }


def history_sample(gpu: dict | None, metrics: dict | None, ts: float) -> dict:
    """One Monitor-tab sample from gpu_stats() and summarize_metrics() output."""
    sample = {"ts": ts}
    g, m = gpu or {}, metrics or {}
    try:
        if g:
            sample.update(gpu_util=g["utilization_pct"],
                          vram_used_gib=round(g["memory_used_mib"] / 1024, 2),
                          vram_total_gib=round(g["memory_total_mib"] / 1024, 2),
                          temp_c=g["temperature_c"], power_w=g["power_w"])
        if m:
            kv = m.get("kv_cache_usage")
            sample.update(kv_pct=None if kv is None else round(kv * 100, 2),
                          gen_tokens_total=m.get("generation_tokens_total"),
                          prompt_tokens_total=m.get("prompt_tokens_total"),
                          requests_running=m.get("requests_running"),
                          requests_waiting=m.get("requests_waiting"))
    except (KeyError, TypeError):
        pass                                   # a worker's partial status: skip the rest
    return sample


def args_hash(entry: dict) -> str:
    """Fingerprint of a run.sh entry, compared with the worker's (hello.models.args)."""
    blob = json.dumps([entry.get("repo"), entry.get("runtime"), entry.get("model_args")])
    return hashlib.sha256(blob.encode()).hexdigest()[:16]


def engine_image(entry: dict, run_sh: str | None = None) -> str | None:
    """Tag run.sh needs locally for this entry; None for vLLM (docker pulls it)."""
    runtime = entry.get("runtime")
    if runtime not in ("basalt", "llamacpp"):
        return None
    if entry.get("image"):
        return entry["image"]
    var = "BASALT_IMAGE" if runtime == "basalt" else "LLAMACPP_IMAGE"
    m = re.search(rf'^{var}="\$\{{{var}:-([^}}]+)\}}"', run_sh or vllm_mgr.RUN_SH.read_text(), re.M)
    return m.group(1) if m else None


def cut_logs(text: str) -> str:
    """The last LOGS_MAX bytes of text, starting at a line."""
    raw = text.encode(errors="replace")
    if len(raw) <= LOGS_MAX:
        return text
    raw = raw[-LOGS_MAX:]
    nl = raw.find(b"\n")
    return raw[nl + 1:].decode(errors="replace") if nl >= 0 else raw.decode(errors="replace")


# ─── websocket frames ───────────────────────────────────────────────────────

async def _recv(ws: WebSocket) -> dict:
    """Next ASGI message; raises WebSocketDisconnect on a close, _Protocol on an oversize frame."""
    msg = await ws.receive()
    if msg["type"] == "websocket.disconnect":
        raise WebSocketDisconnect(msg.get("code", 1000))
    data = msg.get("text") if msg.get("text") is not None else msg.get("bytes")
    if data is not None and len(data) > MAX_FRAME:
        raise _Protocol(1008, "frame over 1 MiB")
    return msg


async def _recv_json(ws: WebSocket) -> dict:
    msg = await _recv(ws)
    if msg.get("text") is None:
        raise _Protocol(1008, "expected a text frame")
    try:
        obj = json.loads(msg["text"])
    except (ValueError, RecursionError):
        raise _Protocol(1008, "malformed JSON")
    if not isinstance(obj, dict):
        raise _Protocol(1008, "expected a JSON object")
    return obj


async def _send_json(ws: WebSocket, obj: dict) -> None:
    text = json.dumps(obj)
    if len(text) > MAX_FRAME:
        raise ValueError("frame over 1 MiB")
    await ws.send_text(text)


async def _close(ws: WebSocket, code: int, reason: str = "") -> None:
    try:
        await ws.close(code, reason.encode()[:120].decode(errors="ignore"))
    except Exception:
        pass                                   # already gone


async def _deny(ws: WebSocket, status: int, text: str) -> None:
    try:
        await ws.send_denial_response(PlainTextResponse(text, status_code=status))
    except RuntimeError:                       # server without the denial extension
        await ws.close()


# ─── work connections ───────────────────────────────────────────────────────

class _Work:
    """One sid: an `open` sent, then at most one work connection."""

    def __init__(self, node: "Node", kind: str, request: httpx.Request | None):
        self.node, self.kind, self.request = node, kind, request
        self.expires = time.monotonic() + SID_TTL
        self.state = "open"                    # open → claimed | dead
        self.claimed = asyncio.Event()
        self.head = asyncio.get_running_loop().create_future()
        self.queue: asyncio.Queue = asyncio.Queue(QUEUE_FRAMES)
        self.pump: asyncio.Task | None = None
        self.finished = False                  # end, error or close seen by the reader
        self.aborted = False

    def fail(self) -> None:
        if self.state == "open":
            self.state = "dead"
            self.claimed.set()

    def abort(self) -> None:
        """Synchronous and idempotent: the handler task closes the socket."""
        if self.finished or self.aborted:
            return
        self.aborted = True
        if self.pump is not None:
            self.pump.cancel()


class WorkStream(httpx.AsyncByteStream):
    """Response body from a work connection's bounded queue."""

    def __init__(self, work: _Work):
        self.work = work

    async def __aiter__(self):
        w = self.work
        try:
            while True:
                item = await w.queue.get()
                if item is _END:
                    w.finished = True
                    return
                if isinstance(item, Exception):
                    w.finished = True
                    raise item
                yield item
        finally:
            w.abort()                          # no-op after the end

    def abort(self) -> None:
        self.work.abort()

    async def aclose(self) -> None:
        self.work.abort()                      # never suspends: runs in cancelled scopes


class NodeTransport(httpx.AsyncBaseTransport):
    """Carries an httpx request over a work connection the named node dials."""

    def __init__(self, hub: "Hub", name: str):
        self.hub, self.name = hub, name

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        w = await self.hub.open(self.name, "http", request=request)
        try:
            status, headers = await w.head
        except asyncio.CancelledError:
            w.abort()
            raise
        return httpx.Response(status, headers=headers, stream=WorkStream(w),
                              extensions={"abort": w.abort})


# ─── nodes and the hub ──────────────────────────────────────────────────────

class Node:
    def __init__(self, hub: "Hub", name: str):
        self.hub, self.name = hub, name
        self.ws: WebSocket | None = None
        self.seq = 0                           # connection order: lower = older
        self.offline_since: float | None = None
        self.hello: dict = {"commit": None, "hw": {}, "images": [], "models": {}}
        self.status: dict = {}
        self.history: deque = deque(maxlen=720)
        self.last_sample = 0.0
        self.rpcs: dict[int, asyncio.Future] = {}
        self.base = f"http://node.{name}"
        self.client = httpx.AsyncClient(transport=NodeTransport(hub, name), timeout=TIMEOUT)

    @property
    def online(self) -> bool:
        return self.ws is not None

    @property
    def running_key(self) -> str | None:
        return self.status.get("running_key")

    def claims(self, now: float) -> bool:
        return self.online or (self.offline_since is not None
                               and now - self.offline_since < CLAIM_TTL)

    def info(self) -> dict:
        """Synthetic inspect info: labels for pinning, no key (the agent adds it)."""
        labels = {vllm_mgr.MODEL_KEY_LABEL: self.running_key}
        if self.status.get("served_model"):
            labels["vllm.served-model"] = self.status["served_model"]
        return {"Config": {"Env": [], "Labels": labels}}

    def hw(self) -> dict:
        hw = dict(self.hello["hw"])
        for k in ("ram_available_gib", "disk_free_gib"):
            if self.status.get(k) is not None:
                hw[k] = self.status[k]
        return hw

    async def send(self, obj: dict) -> None:
        if self.ws is None:
            raise OSError(f"node {self.name} is offline")
        await _send_json(self.ws, obj)

    def _drop_connection(self) -> None:
        """Fail what the current control connection carried; claimed work runs on."""
        for fut in self.rpcs.values():
            if not fut.done():
                fut.set_exception(NodeError(503, f"lost connection to node {self.name}"))
        for sid, w in list(self.hub.sids.items()):
            if w.node is self:
                del self.hub.sids[sid]
                w.fail()

    def detach(self) -> None:
        self._drop_connection()
        self.ws, self.offline_since = None, time.monotonic()

    def on_status(self, status: dict) -> None:
        self.status = status
        launch = status.get("launch") or {}
        rec = self.hub.starting.get(self.name)
        if rec and rec[0] in (status["running_key"], launch.get("key")):
            del self.hub.starting[self.name]
        now = time.time()
        if now - self.last_sample >= SAMPLE_EVERY:
            sample = history_sample(status["gpu"], status["metrics"], now)
            if len(sample) > 1:
                self.history.append(sample)
                self.last_sample = now

    async def rpc(self, op: str, args: dict):
        if self.ws is None:
            raise NodeError(503, f"node {self.name} is offline")
        rid = next(self.hub.ids)
        fut = asyncio.get_running_loop().create_future()
        self.rpcs[rid] = fut
        try:
            await self.send({"t": "rpc", "id": rid, "op": op, "args": args})
            msg = await asyncio.wait_for(fut, RPC_TIMEOUT[op])
        except asyncio.TimeoutError:
            raise NodeError(503, f"node {self.name} did not answer {op} within {RPC_TIMEOUT[op]} s")
        except (OSError, RuntimeError, WebSocketDisconnect):
            raise NodeError(503, f"lost connection to node {self.name}")
        finally:
            self.rpcs.pop(rid, None)
        if msg.get("ok") is True:
            return msg.get("result")
        code = msg.get("code")
        raise NodeError(code if code in (404, 409, 422) else 503,
                        _str(msg.get("error"), 1000) or f"{op} failed on node {self.name}")


class Hub:
    def __init__(self):
        self.key: str | None = None            # CLUSTER_KEY; None = endpoints off
        self.nodes: dict[str, Node] = {}
        self.sids: dict[str, _Work] = {}
        self.starting: dict[str, tuple[str, float]] = {}
        self.known: set = set()
        self.ids = itertools.count(1)
        self._seq = itertools.count(1)

    # ── routing ──
    def _holders(self, key: str, local_key: str | None, now: float) -> list:
        """Who serves key, winner first: local, then the oldest connection."""
        out = ["local"] if local_key and local_key == key else []
        return out + sorted((n for n in self.nodes.values()
                             if n.running_key == key and n.claims(now)), key=lambda n: n.seq)

    def route(self, model: str | None, local_key: str | None, local_exists: bool):
        """"local", a Node (offline within its claim: the transport answers 503) or None."""
        now = time.monotonic()
        if model:
            holders = self._holders(model, local_key, now)
            if holders:
                return holders[0]
        if local_exists:
            return "local"
        serving = [n for n in self.nodes.values() if n.running_key and n.claims(now)]
        return serving[0] if len(serving) == 1 else None

    def serving_keys(self) -> list[str]:
        now = time.monotonic()
        return [n.running_key for n in sorted(self.nodes.values(), key=lambda n: n.seq)
                if n.running_key and n.claims(now)]

    def conflicts(self, local_key: str | None) -> set[str]:
        now = time.monotonic()
        out = set()
        for n in self.nodes.values():
            if n.running_key and n.claims(now):
                holders = self._holders(n.running_key, local_key, now)
                out.update(h.name for h in holders[1:])
        return out

    # ── fit and exclusivity ──
    def offer(self, node: Node, run_models: dict, run_sh: str | None = None) -> dict[str, dict]:
        """{key: annotations} for the keys this worker may be offered."""
        ram = node.hw().get("ram_total_gib")
        images = set(node.hello["images"])
        out = {}
        for key, theirs in node.hello["models"].items():
            ours = run_models.get(key)
            if ours is None:
                continue
            need = theirs["min_ram_gib"]
            if need is not None and ram is not None and need > ram:
                continue
            note = {"min_ram_gib": need}
            if need is None:
                note["fit_hint"] = "RAM need not measured"
            if theirs["args"] != args_hash(ours):
                note["code_differs"] = True
            image = engine_image(ours, run_sh)
            if image and image not in images:
                note["image_missing"] = True
            out[key] = note
        return out

    def reserve(self, target: str, key: str, local: set) -> None:
        """Refuse (409) a start of key while another node serves or launches it,
        else record it. Synchronous, so check and record cannot interleave."""
        now = time.monotonic()
        holders = ["local"] if target != "local" and key in local else []
        for n in self.nodes.values():
            launch = n.status.get("launch") or {}
            if n.name != target and n.claims(now) and (
                    n.running_key == key
                    or (launch.get("key") == key and launch.get("phase") in LAUNCHING)):
                holders.append(n.name)
        for name, (k, t) in list(self.starting.items()):
            if now - t >= START_TTL:
                del self.starting[name]
            elif k == key and name != target:
                holders.append(name)
        if holders:
            raise NodeError(409, f"{key} is already served or launching on node {holders[0]}")
        self.starting[target] = (key, now)

    def describe(self, local_key: str | None, run_models: dict) -> list[dict]:
        conflict = self.conflicts(local_key)
        run_sh = vllm_mgr.RUN_SH.read_text()    # once, not per key per worker
        return [{"name": n.name, "online": n.online, "commit": n.hello["commit"],
                 "hw": n.hw(), "images": n.hello["images"], "status": n.status or None,
                 "fits": list(self.offer(n, run_models, run_sh)), "conflict": n.name in conflict}
                for n in sorted(self.nodes.values(), key=lambda n: n.name)]

    def get(self, name: str | None) -> Node | None:
        """The worker a `node` parameter names; None for local. NodeError 404/503."""
        if name in (None, "", "local"):
            return None
        node = self.nodes.get(name)
        if node is None:
            raise NodeError(404, f"unknown node: {name[:64]}")
        if not node.online:
            raise NodeError(503, f"node {name} is offline")
        return node

    # ── work connections ──
    async def open(self, name: str, kind: str, request: httpx.Request | None = None,
                   tail: int = 50) -> _Work:
        """Send `open` and wait for the worker to dial; httpx.ConnectError otherwise."""
        node = self.nodes.get(name)
        if node is None or node.ws is None:
            raise httpx.ConnectError(f"node {name} is offline")
        sid = secrets.token_urlsafe(16)
        w = _Work(node, kind, request)
        self.sids[sid] = w
        msg = {"t": "open", "sid": sid, "kind": kind}
        if kind == "logs":
            msg["tail"] = min(int(tail), 2000)
        try:
            await node.send(msg)
            await asyncio.wait_for(w.claimed.wait(), SID_TTL)
            if w.state != "claimed":
                raise OSError("control connection lost")
        except asyncio.TimeoutError:
            raise httpx.ConnectError(f"node {name} did not dial within {SID_TTL} s")
        except (OSError, RuntimeError, ValueError, WebSocketDisconnect):
            raise httpx.ConnectError(f"lost connection to node {name}")
        except asyncio.CancelledError:
            w.abort()                           # claimed in this very tick: close its socket
            raise
        finally:
            if w.state != "claimed":            # expired, abandoned or failed: drop at once
                self.sids.pop(sid, None)
                w.fail()
        return w

    def _claim(self, sid: str) -> _Work | None:
        w = self.sids.pop(sid, None)
        if w is None or w.state != "open" or time.monotonic() > w.expires:
            if w is not None:
                w.fail()
            return None
        w.state = "claimed"
        w.claimed.set()
        return w

    # ── endpoints ──
    async def admit(self, ws: WebSocket) -> bool:
        """Cluster-key check before accept: 404 while off, 401 (throttled) on a wrong key."""
        if not self.key:
            await _deny(ws, 404, "Not Found")
            return False
        auth = ws.headers.get("authorization", "")
        got = auth[7:] if auth[:7].lower() == "bearer " else ""
        if not hmac.compare_digest(got.encode(), self.key.encode()):
            await asyncio.sleep(0.5)
            await _deny(ws, 401, "cluster key rejected")
            return False
        return True

    async def control(self, ws: WebSocket) -> None:
        if not await self.admit(ws):
            return
        await ws.accept()
        node = None
        try:
            try:
                msg = await asyncio.wait_for(_recv_json(ws), HELLO_TIMEOUT)
            except asyncio.TimeoutError:
                raise _Protocol(4400, f"no hello within {HELLO_TIMEOUT} s")
            try:
                self.known = set(vllm_mgr.parse_run_sh())
            except OSError:
                pass
            hello = parse_hello(msg, self.known)
            node = self.nodes.get(hello["name"]) or Node(self, hello["name"])
            self.nodes[node.name] = node
            old = node.ws
            node._drop_connection()
            node.ws, node.seq, node.offline_since = ws, next(self._seq), None
            node.hello = hello
            await _send_json(ws, {"t": "welcome", "proto": PROTO})
            if old is not None:
                print(f"[nodes] {node.name}: replaced by a newer connection", flush=True)
                asyncio.ensure_future(_close(old, 4409, f"another node is connected as {node.name}"))
            while True:
                msg = await _recv_json(ws)
                if node.ws is not ws:
                    break
                t = msg.get("t")
                if t == "status":
                    node.on_status(parse_status(msg, self.known))
                elif t == "rpc_result":
                    rid = msg.get("id")
                    fut = node.rpcs.get(rid) if isinstance(rid, int) else None
                    if fut is not None and not fut.done():
                        fut.set_result(msg)
                else:
                    raise _Protocol(1008, "unknown message type")
        except _Protocol as e:
            await _close(ws, e.code, str(e))
        except (WebSocketDisconnect, OSError, RuntimeError):
            pass
        finally:
            if node is not None and node.ws is ws:
                node.detach()

    async def work(self, ws: WebSocket, sid: str) -> None:
        if not await self.admit(ws):
            return
        w = self._claim(sid)
        if w is None:
            await _deny(ws, 404, "unknown stream")
            return
        try:
            await ws.accept()
        except BaseException:
            if not w.head.done():               # claimed but never served: fail the request
                w.head.set_exception(httpx.ConnectError(f"node {w.node.name}: closed"))
            raise
        w.pump = asyncio.ensure_future(self._pump(ws, w))
        if w.aborted:
            w.pump.cancel()
        try:
            await asyncio.wait({w.pump})
        finally:
            if not w.pump.done():              # this handler was cancelled
                w.pump.cancel()
        if w.pump.cancelled():
            await _close(ws, 1000, "cancelled")
        elif isinstance(w.pump.exception(), _Protocol):
            await _close(ws, 1008, str(w.pump.exception()))

    async def _pump(self, ws: WebSocket, w: _Work) -> None:
        """Request out, response head and body into the bounded queue; awaiting
        put stops reading the socket, so a slow client pushes back on the worker."""
        try:
            if w.kind == "http":
                await self._exchange_head(ws, w)
            else:
                w.head.set_result(None)
            while True:
                try:
                    msg = await _recv(ws)
                except WebSocketDisconnect:
                    if w.kind == "logs":
                        await w.queue.put(_END)
                        return
                    raise
                if msg.get("bytes") is not None:
                    await w.queue.put(msg["bytes"])
                    continue
                if w.kind == "logs":
                    raise _Protocol(1008, "logs carry binary frames only")
                try:
                    end = json.loads(msg.get("text") or "")
                except (ValueError, RecursionError):
                    raise _Protocol(1008, "malformed JSON")
                if not isinstance(end, dict) or end.get("t") != "end":
                    raise _Protocol(1008, "expected end")
                await w.queue.put(httpx.ReadError(_str(end["error"], 500))
                                  if "error" in end else _END)
                return
        except asyncio.CancelledError:
            raise
        except Exception as e:
            if not w.head.done():
                w.head.set_exception(httpx.ConnectError(f"node {w.node.name}: {e or 'closed'}"))
            else:
                await w.queue.put(httpx.ReadError(f"node {w.node.name}: {e or 'closed'}"))
            if isinstance(e, _Protocol):
                raise

    async def _exchange_head(self, ws: WebSocket, w: _Work) -> None:
        req = w.request
        await _send_json(ws, {"method": req.method, "target": req.url.raw_path.decode("ascii"),
                              "headers": [[k, v] for k, v in req.headers.multi_items()]})
        async for chunk in req.stream:
            for i in range(0, len(chunk), BODY_FRAME):
                await ws.send_bytes(bytes(chunk[i:i + BODY_FRAME]))
        await _send_json(ws, {"t": "end"})
        head = await _recv_json(ws)
        if "error" in head:
            raise ConnectionError(_str(head["error"], 500) or "no response from the model")
        status, headers = head.get("status"), head.get("headers")
        if not (isinstance(status, int) and 100 <= status <= 599 and isinstance(headers, list)):
            raise _Protocol(1008, "malformed response head")
        clean = [(k, v) for k, v in (h for h in headers[:256]
                                     if isinstance(h, list) and len(h) == 2)
                 if isinstance(k, str) and isinstance(v, str) and _HEADER_NAME.fullmatch(k)
                 and not any(c in v for c in "\r\n\0")]
        if not w.head.done():
            w.head.set_result((status, clean))


HUB = Hub()
