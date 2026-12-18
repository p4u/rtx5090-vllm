"""An in-process worker agent for the node tests. It speaks the wire protocol
to the app's websocket routes over in-memory ASGI websockets (no socket), in
the running event loop, and forwards work connections to a mock model."""

import asyncio
import json

import httpx

import app
import nodes
import vllm_mgr

KEY = "c" * 40


class Denied(Exception):
    def __init__(self, status):
        super().__init__(status)
        self.status = status


class Closed(Exception):
    def __init__(self, code=None, reason=""):
        super().__init__(code)
        self.code, self.reason = code, reason


class WS:
    """The worker end of one websocket to the app. Its inbox holds one message,
    so a sender blocks while the app is not reading (back-pressure)."""

    def __init__(self, path, key=KEY):
        self.path, self.key = path, key
        self.to_app = asyncio.Queue(1)
        self.from_app = asyncio.Queue()
        self.hangup = asyncio.Event()
        self.closed = asyncio.Event()
        self.code = self.reason = None

    async def connect(self):
        headers = [(b"authorization", f"Bearer {self.key}".encode())] if self.key else []
        scope = {"type": "websocket", "asgi": {"version": "3.0", "spec_version": "2.4"},
                 "http_version": "1.1", "scheme": "ws", "path": self.path,
                 "raw_path": self.path.encode(), "query_string": b"", "root_path": "",
                 "headers": headers, "client": ("192.0.2.9", 50000), "server": ("test", 80),
                 "subprotocols": [], "extensions": {"websocket.http.response": {}}}
        self.to_app.put_nowait({"type": "websocket.connect"})
        self.task = asyncio.ensure_future(app.app(scope, self._app_receive, self._app_send))
        msg = await self.from_app.get()
        if msg["type"] == "websocket.http.response.start":
            raise Denied(msg["status"])
        if msg["type"] == "websocket.close":
            raise Closed(msg.get("code"), msg.get("reason", ""))
        assert msg["type"] == "websocket.accept", msg
        return self

    async def _app_receive(self):
        get = asyncio.ensure_future(self.to_app.get())
        hang = asyncio.ensure_future(self.hangup.wait())
        try:
            await asyncio.wait({get, hang}, return_when=asyncio.FIRST_COMPLETED)
        finally:
            hang.cancel()
            if not get.done():
                get.cancel()
        if get.done() and not get.cancelled():
            return get.result()
        return {"type": "websocket.disconnect", "code": 1000}

    async def _app_send(self, msg):
        if msg["type"] == "websocket.close":
            self.code, self.reason = msg.get("code", 1000), msg.get("reason", "")
            self.closed.set()
        await self.from_app.put(msg)

    async def _gone(self):
        closed = asyncio.ensure_future(self.closed.wait())
        try:
            await asyncio.wait({closed, self.task}, return_when=asyncio.FIRST_COMPLETED)
        finally:
            closed.cancel()

    async def send(self, msg):
        if self.closed.is_set() or self.task.done():
            raise Closed(self.code)
        put = asyncio.ensure_future(self.to_app.put(msg))
        gone = asyncio.ensure_future(self._gone())
        try:
            await asyncio.wait({put, gone}, return_when=asyncio.FIRST_COMPLETED)
        finally:
            gone.cancel()
            if not put.done():
                put.cancel()
        if not put.done() or put.cancelled():
            raise Closed(self.code)

    async def send_json(self, obj):
        await self.send({"type": "websocket.receive", "text": json.dumps(obj)})

    async def send_text(self, text):
        await self.send({"type": "websocket.receive", "text": text})

    async def send_bytes(self, data):
        await self.send({"type": "websocket.receive", "bytes": data})

    async def recv(self):
        msg = await self.from_app.get()
        if msg["type"] == "websocket.close":
            raise Closed(msg.get("code"), msg.get("reason", ""))
        return msg

    async def recv_json(self):
        return json.loads((await self.recv())["text"])

    def close(self):
        self.hangup.set()


def known_keys():
    return set(vllm_mgr.parse_run_sh())


class FakeAgent:
    """A worker. `up` is the model: async (httpx.Request) -> httpx.Response."""

    def __init__(self, name="w1", up=None, auth="worker-key", models=None, hw=None,
                 images=None, end_delay=0.0):
        self.name, self.up, self.auth, self.end_delay = name, up, auth, end_delay
        run = vllm_mgr.parse_run_sh()
        self.models = models if models is not None else {
            k: {"min_ram_gib": run[k]["min_ram_gib"], "args": nodes.args_hash(run[k])}
            for k in ("qwen4-uncensored", "gpt-oss")}
        self.hw = hw or {"gpu_name": "NVIDIA GeForce RTX 5090", "vram_total_gib": 31.8,
                         "ram_total_gib": 59.0, "ram_available_gib": 40.0,
                         "disk_free_gib": 900.0, "cpu": 16}
        self.images = images if images is not None else ["basalt:v0.7.2"]
        self.works = []                 # one record per work connection
        self.rpcs = []                  # (op, args) received
        self.handlers = {}              # op -> fn(args) -> rpc_result fields, or None: no reply
        self.dial = True
        self.dial_twice = False
        self.mode = None                # "close_before_head" | "close_after_head"
        self.logs_lines = None          # async iterator of bytes for kind "logs"
        self.tasks = set()
        self.ctl = None

    def hello(self):
        return {"t": "hello", "proto": 1, "name": self.name, "commit": "0123abc",
                "hw": self.hw, "images": self.images, "models": self.models}

    def spawn(self, coro):
        t = asyncio.ensure_future(coro)
        self.tasks.add(t)
        t.add_done_callback(self.tasks.discard)

    async def drain(self, timeout=3):
        if self.tasks:
            await asyncio.wait(set(self.tasks), timeout=timeout)

    # ── control ──
    async def connect(self):
        self.ctl = await WS("/api/node/ws").connect()
        await self.ctl.send_json(self.hello())
        welcome = await self.ctl.recv_json()
        assert welcome == {"t": "welcome", "proto": 1}, welcome
        self.control_task = asyncio.ensure_future(self._control())
        return self

    async def _control(self):
        try:
            while True:
                msg = await self.ctl.recv_json()
                if msg["t"] == "open":
                    self.spawn(self.work(msg["sid"], msg["kind"]))
                elif msg["t"] == "rpc":
                    reply = self.answer(msg)
                    if reply:
                        await self.ctl.send_json(reply)
        except Closed:
            self.ctl.close()            # answer the close, as a real peer does

    async def status(self, **fields):
        msg = {"t": "status", "running_key": None, "served_model": None, "healthy": False,
               "launch": None, "gpu": None, "metrics": None, "container": None,
               "ram_available_gib": 40.0, "disk_free_gib": 900.0, **fields}
        await self.ctl.send_json(msg)
        await asyncio.sleep(0.01)       # let the hub take it

    def answer(self, msg):
        op, args = msg["op"], msg["args"]
        self.rpcs.append((op, args))
        default = {"start": lambda a: {"ok": True, "result": {"ok": True, "key": a["key"], "args": []}},
                   "stop": lambda a: {"ok": True, "result": {"stopped": True}},
                   "logs": lambda a: {"ok": True, "result": "line\n"}}
        out = self.handlers.get(op, default.get(op))(args)
        return out and {"t": "rpc_result", "id": msg["id"], **out}

    # ── work connections ──
    async def work(self, sid, kind):
        rec = {"sid": sid, "kind": kind, "ended": False, "closed_early": False}
        self.works.append(rec)
        if not self.dial:
            return
        try:
            ws = await WS(f"/api/node/stream/{sid}").connect()
        except Denied as e:
            rec["denied"] = e.status
            return
        if self.dial_twice:
            try:
                await WS(f"/api/node/stream/{sid}").connect()
            except Denied as e:
                rec["second_dial"] = e.status
        try:
            await (self._logs(ws, rec) if kind == "logs" else self._http(ws, rec))
        except Closed:
            rec["closed_early"] = not rec["ended"]
        finally:
            ws.close()

    async def _logs(self, ws, rec):
        async for chunk in self.logs_lines:
            await ws.send_bytes(chunk)
        rec["ended"] = True

    async def _http(self, ws, rec):
        head = await ws.recv_json()
        body = b""
        while True:
            m = await ws.recv()
            if m.get("bytes") is not None:
                body += m["bytes"]
            elif json.loads(m["text"]) == {"t": "end"}:
                break
        rec["head"] = head
        if self.mode == "close_before_head":
            rec["ended"] = True
            return
        headers = [(k, v) for k, v in head["headers"] if k.lower() not in ("host", "authorization")]
        if self.auth:
            headers.append(("authorization", f"Bearer {self.auth}"))
        req = httpx.Request(head["method"], "http://model.invalid" + head["target"],
                            headers=headers, content=body)
        try:
            resp = await self.up(req)
        except httpx.HTTPError as e:
            rec["ended"] = True
            await ws.send_json({"error": str(e)})
            return
        await ws.send_json({"status": resp.status_code,
                            "headers": [[k, v] for k, v in resp.headers.multi_items()]})
        if self.mode == "close_after_head":
            rec["ended"] = True
            return
        try:
            chunks = resp.aiter_raw().__aiter__()
            while True:
                # A closed work connection cancels the model request at once.
                nxt = asyncio.ensure_future(chunks.__anext__())
                gone = asyncio.ensure_future(ws._gone())
                await asyncio.wait({nxt, gone}, return_when=asyncio.FIRST_COMPLETED)
                gone.cancel()
                if not nxt.done():
                    nxt.cancel()
                    raise Closed(ws.code)
                try:
                    chunk = nxt.result()
                except StopAsyncIteration:
                    break
                for i in range(0, len(chunk), 65536):
                    await ws.send_bytes(chunk[i:i + 65536])
        except httpx.HTTPError as e:
            rec["ended"] = True
            await ws.send_json({"t": "end", "error": str(e)})
            return
        finally:
            await resp.aclose()
        if self.end_delay:
            try:
                await asyncio.wait_for(ws.closed.wait(), self.end_delay)
                raise Closed(ws.code)
            except asyncio.TimeoutError:
                pass
        rec["ended"] = True
        await ws.send_json({"t": "end"})


class FakeControl:
    """A control connection without a socket, for tests whose requests each run
    in their own event loop (TestClient): `open` dials at once in that loop."""

    def __init__(self, agent):
        self.agent = agent

    async def send_text(self, text):
        msg = json.loads(text)
        if msg["t"] == "open":
            self.agent.spawn(self.agent.work(msg["sid"], msg["kind"]))
        elif msg["t"] == "rpc":
            reply = self.agent.answer(msg)
            if reply:
                asyncio.get_running_loop().call_soon(self._resolve, reply)

    def _resolve(self, reply):
        fut = nodes.HUB.nodes[self.agent.name].rpcs.get(reply["id"])
        if fut is not None and not fut.done():
            fut.set_result(reply)

    async def close(self, *a, **kw):
        pass


def attach(agent, **status):
    """Register agent's node as connected through a FakeControl, with this status."""
    hub = nodes.HUB
    node = hub.nodes.get(agent.name) or nodes.Node(hub, agent.name)
    hub.nodes[agent.name] = node
    hub.known = known_keys()
    node.ws, node.seq, node.offline_since = FakeControl(agent), next(hub._seq), None
    node.hello = nodes.parse_hello(agent.hello(), hub.known)
    node.on_status(nodes.parse_status(status, hub.known))
    return node
