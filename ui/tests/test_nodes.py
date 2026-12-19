"""Multi-node hub: work connections, routing, cluster-key auth, fit and the
per-node endpoints, against the in-process fake agent (fake_agent.py). The
proxy cases themselves also run against a worker in test_proxy.py."""

import asyncio
import json
import time
import unittest
from unittest import mock

import httpx
from starlette.testclient import WebSocketDenialResponse

import helpers
import app
import browse
import fake_agent
import nodes
import pyexec
import state
import tokens
import vllm_mgr
from fake_agent import KEY, WS, Closed, Denied, FakeAgent
from fastapi.testclient import TestClient
from test_proxy import CHUNK, ROUTER, SECRET, USAGE_CHUNK, Upstream, _refuse, sse

QWEN = "qwen4-uncensored"
LOCAL_INFO = {"Config": {"Env": ["VLLM_API_KEY=upstream-key"],
                         "Labels": {"vllm.model-key": "gpt-oss"}},
              "HostConfig": {"PortBindings": {"8000/tcp": [{"HostIp": "127.0.0.1",
                                                            "HostPort": "8080"}]}}}


def run(coro):
    return asyncio.run(asyncio.wait_for(coro, 15))


def cookie():
    return "vllm_ui_session=" + app._signer.sign(b"ok").decode()


async def call(method, path, body=b"", headers=(), disconnect_after=None):
    """Drive the ASGI app as an HTTP client that may leave after N body chunks."""
    chunks, status, gone, sent = [], [], asyncio.Event(), [False]

    async def receive():
        if not sent[0]:
            sent[0] = True
            return {"type": "http.request", "body": body, "more_body": False}
        await gone.wait()
        return {"type": "http.disconnect"}

    async def send(msg):
        if gone.is_set():
            raise OSError("client gone")
        if msg["type"] == "http.response.start":
            status.append(msg["status"])
        elif msg.get("body"):
            chunks.append(msg["body"])
            if disconnect_after and len(chunks) >= disconnect_after:
                gone.set()
    path, _, query = path.partition("?")
    scope = {"type": "http", "asgi": {"version": "3.0", "spec_version": "2.4"},
             "http_version": "1.1", "method": method, "scheme": "http", "path": path,
             "raw_path": path.encode(), "query_string": query.encode(), "root_path": "",
             "server": ("test", 80), "client": ("192.0.2.7", 40000),
             "headers": [(b"cookie", cookie().encode()), (b"content-type", b"application/json"),
                         (b"content-length", str(len(body)).encode())]
             + [(k.encode(), v.encode()) for k, v in headers]}
    try:
        await asyncio.wait_for(app.app(scope, receive, send), 5)
    except OSError:
        pass
    return (status or [None])[0], chunks


class NodeCase(unittest.TestCase):
    def setUp(self):
        helpers.reset_data_dir()
        nodes.HUB = nodes.Hub()
        nodes.HUB.key = KEY
        self.addCleanup(setattr, nodes, "HUB", nodes.Hub())
        self.tok = tokens.new_token("t", secret=SECRET)
        app.store = tokens.Store([self.tok], state.DATA_DIR / "usage.json")
        app._upstream = ROUTER
        app.launcher = vllm_mgr.Launcher()
        self.up = Upstream()                  # the worker's model
        self.local_up = Upstream()            # the master's model
        app.client = httpx.AsyncClient(transport=httpx.MockTransport(self.local_up))
        self.inspect = mock.AsyncMock(return_value=None)
        for target, attr, new in ((vllm_mgr, "inspect_container", self.inspect),
                                  (vllm_mgr, "gpu_stats", mock.AsyncMock(return_value=None)),
                                  (browse, "available", mock.AsyncMock(return_value=False)),
                                  (pyexec, "available", mock.AsyncMock(return_value=False))):
            p = mock.patch.object(target, attr, new)
            p.start()
            self.addCleanup(p.stop)

    def agent(self, name="w1", **kw):
        return FakeAgent(name, up=self.up, **kw)

    def client(self):
        return httpx.AsyncClient(transport=httpx.ASGITransport(app=app.app),
                                 base_url="http://test", headers={"cookie": cookie()})

    def node_client(self, name="w1"):
        return nodes.HUB.nodes[name].client


# ─── AC1: NodeTransport ─────────────────────────────────────────────────────

class TransportTest(NodeCase):
    URL = "http://node.w1/v1/chat/completions"

    def test_sse_arrives_chunk_by_chunk_unchanged(self):
        events = sse(CHUNK, CHUNK, USAGE_CHUNK, b"[DONE]")
        gate = asyncio.Event()

        async def gen():
            yield events[0]
            await gate.wait()                 # the model holds the rest back
            for e in events[1:]:
                yield e
        self.up.reply = lambda req, body: httpx.Response(
            200, headers={"content-type": "text/event-stream"}, content=gen())

        async def main():
            a = await self.agent().connect()
            got = []
            async with self.node_client().stream("POST", self.URL, content=b"{}") as r:
                self.assertEqual(r.headers["content-type"], "text/event-stream")
                chunks = r.aiter_raw()
                got.append(await chunks.__anext__())
                gate.set()
                async for c in chunks:
                    got.append(c)
            await a.drain()
            return got, a.works
        got, works = run(main())
        self.assertEqual(got, events)
        self.assertEqual((works[0]["ended"], works[0]["closed_early"]), (True, False))

    def test_client_disconnect_closes_the_work_connection(self):
        self.up.stream([b"data: x\n\n"] * 1000, delay=0.01)

        async def main():
            a = await self.agent().connect()
            async with self.node_client().stream("POST", self.URL, content=b"{}") as r:
                async for _ in r.aiter_raw():
                    break
            await a.drain()
            return a.works
        works = run(main())
        self.assertTrue(works[0]["closed_early"])

    def test_slow_consumer_blocks_the_model_and_loses_nothing(self):
        produced = [0]

        def chunk(i):
            return f"{i:08d}".encode() * 1024

        async def endless():
            i = 0
            while True:
                produced[0] = i + 1
                yield chunk(i)
                i += 1

        async def short():
            yield b'{"ok": true}'

        def reply(req, body):
            gen = endless() if req.url.path == "/v1/slow" else short()
            return httpx.Response(200, headers={"content-type": "application/json"}, content=gen)
        self.up.reply = reply

        async def main():
            a = await self.agent().connect()
            c = self.node_client()
            r = await c.send(c.build_request("POST", "http://node.w1/v1/slow", content=b"{}"),
                             stream=True)
            chunks = r.aiter_raw()
            got = [await chunks.__anext__()]
            await asyncio.sleep(0.3)
            n1 = produced[0]
            await asyncio.sleep(0.3)
            n2 = produced[0]
            other = await c.post("http://node.w1/v1/fast", content=b"{}")
            while len(got) < n2 + 3:
                got.append(await chunks.__anext__())
            await r.aclose()
            await a.drain()
            return n1, n2, other.json(), got, a.works
        n1, n2, other, got, works = run(main())
        self.assertEqual(n1, n2, "the model kept producing for a client that stopped reading")
        self.assertLess(n2, 40)
        self.assertEqual(other, {"ok": True})
        self.assertEqual(got, [chunk(i) for i in range(len(got))])
        self.assertTrue(works[0]["closed_early"])

    def assert_connect_error(self, agent_setup, **patch):
        async def main():
            a = self.agent()
            agent_setup(a)
            await a.connect()
            with mock.patch.multiple(nodes, **(patch or {"SID_TTL": nodes.SID_TTL})):
                with self.assertRaises(httpx.ConnectError):
                    await self.node_client().post(self.URL, content=b"{}")
            await a.drain()
            return a.works
        return run(main())

    def test_no_head_is_a_connect_error(self):
        self.up.reply = _refuse
        self.assert_connect_error(lambda a: None)
        self.assert_connect_error(lambda a: setattr(a, "mode", "close_before_head"))

    def test_a_worker_that_never_dials_and_an_expired_sid(self):
        works = self.assert_connect_error(lambda a: setattr(a, "dial", False), SID_TTL=0.2)

        async def late():
            await self.agent().connect()
            with self.assertRaises(Denied) as cm:
                await WS(f"/api/node/stream/{works[0]['sid']}").connect()
            return cm.exception.status
        self.assertEqual(run(late()), 404)

    def test_error_or_close_after_the_head_is_a_read_error(self):
        for mode, fail_after in ((None, 1), ("close_after_head", None)):
            with self.subTest(mode=mode):
                self.up.stream(sse(CHUNK, CHUNK, CHUNK), fail_after=fail_after)

                async def main():
                    a = self.agent()
                    a.mode = mode
                    await a.connect()
                    async with self.node_client().stream("POST", self.URL, content=b"{}") as r:
                        with self.assertRaises(httpx.ReadError):
                            async for _ in r.aiter_raw():
                                pass
                    await a.drain()
                run(main())

    def test_a_sid_is_single_use(self):
        self.up.json({"ok": True})

        async def main():
            a = self.agent()
            a.dial_twice = True
            await a.connect()
            r = await self.node_client().post(self.URL, content=b"{}")
            await a.drain()
            return r.json(), a.works[0]
        body, work = run(main())
        self.assertEqual(body, {"ok": True})
        self.assertEqual(work["second_dial"], 404)

    def test_control_loss_fails_pending_rpcs_and_unclaimed_sids(self):
        async def main():
            a = self.agent()
            a.dial = False
            a.handlers["stop"] = lambda args: None          # never answers
            await a.connect()
            node = nodes.HUB.nodes["w1"]
            rpc = asyncio.ensure_future(node.rpc("stop", {}))
            req = asyncio.ensure_future(self.node_client().post(self.URL, content=b"{}"))
            await asyncio.sleep(0.05)
            t0 = time.monotonic()
            a.ctl.close()
            with self.assertRaises(nodes.NodeError) as cm:
                await rpc
            with self.assertRaises(httpx.ConnectError):
                await req
            return cm.exception.status, time.monotonic() - t0, node.online
        status, took, online = run(main())
        self.assertEqual(status, 503)
        self.assertLess(took, 1)
        self.assertFalse(online)

    def test_proxy_answers_503_when_the_worker_gets_no_response(self):
        self.up.reply = _refuse

        async def main():
            await self.agent().connect()
            await fake_agent_status(QWEN)
            return await call("POST", "/v1/chat/completions",
                              json.dumps({"model": QWEN}).encode(),
                              headers=[("authorization", f"Bearer {SECRET}")])
        status, chunks = run(main())
        self.assertEqual(status, 503)
        self.assertEqual(json.loads(b"".join(chunks))["error"]["message"],
                         "model is booting or unreachable — try again shortly")


async def fake_agent_status(key, name="w1", **fields):
    """Status as the agent would push it, applied directly to the node."""
    nodes.HUB.nodes[name].on_status(nodes.parse_status(
        {"running_key": key, **fields}, fake_agent.known_keys()))


# ─── AC3: routing and /v1/models ────────────────────────────────────────────

class RoutingTest(NodeCase):
    def node(self, name, key, online=True, offline_for=0):
        n = nodes.HUB.nodes.get(name) or nodes.Node(nodes.HUB, name)
        nodes.HUB.nodes[name] = n
        n.status = {"running_key": key}
        n.seq = next(nodes.HUB._seq)
        n.ws = object() if online else None
        n.offline_since = None if online else time.monotonic() - offline_for
        return n

    def test_table(self):
        route = nodes.HUB.route
        w1 = self.node("w1", "a")
        self.assertIs(route("a", None, False), w1)
        self.assertIs(route("a", "b", True), w1)                 # key on worker → worker
        self.assertEqual(route("default", "b", True), "local")   # alias + local model → local
        self.assertIs(route("default", None, False), w1)         # alias, only one worker
        self.assertIs(route(None, None, False), w1)
        self.node("w2", "c")
        self.assertIsNone(route("default", None, False))         # two workers, no local
        self.assertIs(route("a", None, False), w1)

    def test_offline_claim_lasts_120_s(self):
        w1 = self.node("w1", "a", online=False, offline_for=60)
        self.assertIs(nodes.HUB.route("a", "b", True), w1)
        self.node("w1", "a", online=False, offline_for=121)
        self.assertEqual(nodes.HUB.route("a", "b", True), "local")
        self.assertIsNone(nodes.HUB.route("a", None, False))

    def test_offline_node_within_its_claim_gets_the_503(self):
        self.node("w1", QWEN, online=False, offline_for=10)
        http = TestClient(app.app)
        r = http.post("/v1/chat/completions", json={"model": QWEN},
                      headers={"Authorization": f"Bearer {SECRET}"})
        self.assertEqual(r.status_code, 503)
        self.assertEqual(r.json()["error"]["message"],
                         "model is booting or unreachable — try again shortly")

    def test_two_nodes_on_one_key(self):
        w1 = self.node("w1", "a")
        self.node("w2", "a")
        self.assertEqual(nodes.HUB.route("a", "a", True), "local")
        self.assertEqual(nodes.HUB.conflicts("a"), {"w1", "w2"})
        self.assertIs(nodes.HUB.route("a", None, False), w1)     # oldest connection
        self.assertEqual(nodes.HUB.conflicts(None), {"w2"})
        self.node("w1", "a")                                     # w1 reconnects: now newest
        self.assertEqual(nodes.HUB.route("a", None, False).name, "w2")
        self.assertEqual([n["conflict"] for n in nodes.HUB.describe(None, {})], [True, False])

    def models(self, raw=None, local=True):
        self.inspect.return_value = LOCAL_INFO if local else None
        async def gen():
            yield raw
        self.local_up.reply = lambda req, body: httpx.Response(
            200, headers={"content-type": "application/json"}, content=gen())
        return TestClient(app.app).get("/v1/models", headers={"Authorization": f"Bearer {SECRET}"})

    def test_v1_models_without_a_serving_worker_keeps_the_engine_list(self):
        raw = b'{"object":"list",  "data": [{"id": "default", "owned_by": "vllm"}]}'
        want = {"object": "list", "data": [{"id": "default", "owned_by": "vllm"}]}
        self.assertEqual(self.models(raw).json(), want)
        self.node("w1", None)                                    # connected, serving nothing
        self.assertEqual(self.models(raw).json(), want)
        self.assertEqual(self.models(raw, local=False).json(), {"object": "list", "data": []})

    def test_v1_models_merges_worker_keys(self):
        raw = json.dumps({"object": "list", "data": [{"id": "default"}, {"id": "gpt-oss"}]}).encode()
        self.node("w1", QWEN)
        self.node("w2", "gpt-oss")
        body = self.models(raw).json()
        self.assertEqual([m["id"] for m in body["data"]], ["default", "gpt-oss", QWEN])
        self.assertEqual(body["data"][2], {"id": QWEN, "object": "model", "created": 0,
                                           "owned_by": "vllm"})
        self.assertEqual(self.local_up.requests[0][0].headers["authorization"], "Bearer upstream-key")
        body = self.models(b"oops", local=True).json()            # local answers garbage
        self.assertEqual(body, {"object": "list", "data": [
            {"id": QWEN, "object": "model", "created": 0, "owned_by": "vllm"},
            {"id": "gpt-oss", "object": "model", "created": 0, "owned_by": "vllm"}]})
        self.assertEqual([m["id"] for m in self.models(raw, local=False).json()["data"]],
                         [QWEN, "gpt-oss"])
        u = app.store.usage[self.tok["id"]]
        self.assertEqual((u["requests"], u["ok"]), (3, 3))
        self.assertEqual(app.store.inflight, {})


# ─── AC4: cluster-key auth and hello validation ─────────────────────────────

class AuthTest(NodeCase):
    def status_of(self, path, key=KEY):
        headers = {"Authorization": f"Bearer {key}"} if key else {}
        with self.assertRaises(WebSocketDenialResponse) as cm:
            with TestClient(app.app).websocket_connect(path, headers=headers):
                pass
        return cm.exception.status_code

    def test_wrong_missing_or_client_key_is_401_after_the_throttle(self):
        for path in ("/api/node/ws", "/api/node/stream/abc"):
            for key in ("x" * 40, None, SECRET):
                with self.subTest(path=path, key=key):
                    t0 = time.monotonic()
                    self.assertEqual(self.status_of(path, key), 401)
                    self.assertGreaterEqual(time.monotonic() - t0, 0.5)

    def test_endpoints_are_404_without_a_cluster_key(self):
        nodes.HUB.key = None
        for path in ("/api/node/ws", "/api/node/stream/abc"):
            self.assertEqual(self.status_of(path), 404)

    def test_unknown_sid_is_404(self):
        self.assertEqual(self.status_of("/api/node/stream/nope"), 404)

    def close_code(self, frame):
        hello = FakeAgent("w1").hello()
        with TestClient(app.app).websocket_connect(
                "/api/node/ws", headers={"Authorization": f"Bearer {KEY}"}) as ws:
            ws.send(frame(hello))
            msg = ws.receive()
        self.assertEqual(msg["type"], "websocket.close")
        return msg["code"], msg.get("reason")

    def test_bad_hello_is_closed_with_the_documented_code(self):
        def text(**over):
            return lambda h: {"type": "websocket.receive", "text": json.dumps({**h, **over})}
        for over in ({"name": "Bad_Name"}, {"name": "local"}, {"name": "a" * 33},
                     {"name": "ok\n"}, {"hw": "x"}, {"t": "status"}, {"models": []}):
            with self.subTest(over=over):
                self.assertEqual(self.close_code(text(**over))[0], 4400)
        self.assertEqual(self.close_code(text(proto=2)),
                         (4400, "protocol 2 unsupported, master speaks 1"))
        for frame in (lambda h: {"type": "websocket.receive", "text": "{"},
                      lambda h: {"type": "websocket.receive", "bytes": json.dumps(h).encode()},
                      lambda h: {"type": "websocket.receive",
                                 "text": json.dumps({**h, "pad": "x" * (1 << 20)})}):
            self.assertEqual(self.close_code(frame)[0], 1008)

    def test_unknown_message_closes_the_control_connection(self):
        async def main():
            a = await self.agent().connect()
            await a.ctl.send_json({"t": "bogus"})
            await asyncio.wait_for(a.ctl.closed.wait(), 2)
            return a.ctl.code, nodes.HUB.nodes["w1"].online
        self.assertEqual(run(main()), (1008, False))

    def test_hello_keys_are_limited_to_the_masters_run_sh(self):
        async def main():
            a = self.agent(models={QWEN: {"min_ram_gib": 26, "args": "x"},
                                   "evil": {"min_ram_gib": 1, "args": "x"}})
            await a.connect()
            await a.status(running_key="evil")
            return nodes.HUB.nodes["w1"]
        node = run(main())
        self.assertEqual(list(node.hello["models"]), [QWEN])
        self.assertIsNone(node.running_key)


# ─── AC5: fit and exclusivity ───────────────────────────────────────────────

class FitTest(NodeCase):
    def setUp(self):
        super().setUp()
        self.http = TestClient(app.app)
        self.assertEqual(self.http.post("/auth/login", json={"password": "test"}).status_code, 200)
        run_models = vllm_mgr.parse_run_sh()
        h = nodes.args_hash
        self.w1 = FakeAgent("w1", images=[], models={
            QWEN: {"min_ram_gib": 26, "args": h(run_models[QWEN])},
            "deepseek-uncensored": {"min_ram_gib": 64, "args": h(run_models["deepseek-uncensored"])},
            "gpt-oss": {"min_ram_gib": None, "args": "0123456789abcdef"},
            "not-in-run-sh": {"min_ram_gib": None, "args": "x"}})
        fake_agent.attach(self.w1)

    def test_models_for_a_worker(self):
        models = {m["key"]: m for m in self.http.get("/api/models?node=w1").json()["models"]}
        self.assertEqual(set(models), {QWEN, "gpt-oss"})
        self.assertNotIn("fit_hint", models[QWEN])
        self.assertTrue(models[QWEN]["image_missing"])          # basalt image not built there
        self.assertNotIn("code_differs", models[QWEN])
        self.assertEqual(models["gpt-oss"]["fit_hint"], "RAM need not measured")
        self.assertTrue(models["gpt-oss"]["code_differs"])
        self.assertNotIn("image_missing", models["gpt-oss"])     # vLLM images are pulled
        local = self.http.get("/api/models").json()["models"]
        self.assertEqual({m["key"] for m in local}, set(vllm_mgr.parse_run_sh()))
        self.assertFalse(any("fit_hint" in m or "image_missing" in m for m in local))

    def test_nodes_listing(self):
        listed = self.http.get("/api/nodes").json()
        self.assertEqual([n["name"] for n in listed], ["local", "w1"])
        local, w1 = listed
        self.assertEqual(local["fits"], list(vllm_mgr.parse_run_sh()))
        self.assertIn("running_key", local["status"])
        self.assertEqual(w1["fits"], [QWEN, "gpt-oss"])
        self.assertEqual((w1["online"], w1["commit"], w1["conflict"]), (True, "0123abc", False))
        self.assertEqual(w1["hw"]["ram_total_gib"], 59.0)

    def test_unknown_or_offline_node(self):
        self.assertEqual(self.http.get("/api/state?node=nope").status_code, 404)
        nodes.HUB.nodes["w1"].detach()
        r = self.http.get("/api/models?node=w1")
        self.assertEqual((r.status_code, r.json()["detail"]), (503, "node w1 is offline"))

    def start(self, key, node=None, overrides=None):
        path = f"/api/models/{key}/start" + (f"?node={node}" if node else "")
        return self.http.post(path, json={"overrides": overrides or {}})

    def test_exclusivity(self):
        w2 = FakeAgent("w2", models=self.w1.models)
        fake_agent.attach(w2)
        r = self.start(QWEN, "w1")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.w1.rpcs, [("start", {"key": QWEN, "overrides": {}})])
        r = self.start(QWEN, "w2")                     # same status interval: no push yet
        self.assertEqual(r.status_code, 409)
        self.assertIn("w1", r.json()["detail"])
        self.assertEqual(self.start(QWEN).status_code, 409)       # local, too
        self.assertEqual(w2.rpcs, [])
        fake_agent.attach(self.w1, running_key=QWEN)            # status shows it serving
        self.assertNotIn("w1", nodes.HUB.starting)
        self.assertEqual(self.start(QWEN, "w2").status_code, 409)
        self.assertEqual(self.start("gpt-oss", "w2").status_code, 200)
        self.assertEqual(state.load()["overrides"][QWEN], {})
        self.assertIsNone(state.load().get("last_model"))

    def test_start_checks(self):
        self.assertEqual(self.start("deepseek-uncensored-x", "w1").status_code, 404)
        self.assertEqual(self.start("qwen38-flash-next", "w1").status_code, 404)   # not there
        self.assertEqual(self.start(QWEN, "w1", {"max_num_seqs": 9999}).status_code, 422)
        self.w1.handlers["start"] = lambda a: {"ok": False, "code": 409,
                                               "error": "not enough RAM: needs 26 GiB, 20.0 available"}
        r = self.start(QWEN, "w1")
        self.assertEqual((r.status_code, r.json()["detail"]),
                         (409, "not enough RAM: needs 26 GiB, 20.0 available"))
        self.assertNotIn("w1", nodes.HUB.starting)
        self.w1.handlers["start"] = lambda a: {"ok": False, "code": 500, "error": "boom"}
        self.assertEqual(self.start(QWEN, "w1").status_code, 503)


# ─── AC11, AC12: per-node endpoints over a live control connection ──────────

class EndpointTest(NodeCase):
    def test_stop_and_logs(self):
        big = "".join(f"line {i:07d}\n" for i in range(50000))   # ~650 KiB

        async def main():
            a = self.agent()
            a.handlers["logs"] = lambda args: {"ok": True, "result": big}
            await a.connect()
            async with self.client() as c:
                stop = (await c.post("/api/stop?node=w1")).json()
                logs = (await c.get("/api/logs?node=w1&tail=2000")).json()["logs"]
            return stop, logs, a.rpcs
        stop, logs, rpcs = run(main())
        self.assertEqual(stop, {"ok": True})
        self.assertEqual(rpcs, [("stop", {}), ("logs", {"tail": 2000})])
        self.assertLessEqual(len(logs.encode()), nodes.LOGS_MAX)
        self.assertTrue(big.endswith(logs))
        self.assertTrue(logs.startswith("line "))

    def test_start_refused_for_ram_is_409_with_the_agents_message(self):
        async def main():
            a = self.agent()
            a.handlers["start"] = lambda args: {"ok": False, "code": 409,
                                                "error": "not enough RAM: needs 26 GiB, 12.0 available"}
            await a.connect()
            async with self.client() as c:
                r = await c.post(f"/api/models/{QWEN}/start?node=w1", json={"overrides": {}})
            return r.status_code, r.json()
        self.assertEqual(run(main()),
                         (409, {"detail": "not enough RAM: needs 26 GiB, 12.0 available"}))

    def test_log_stream_relays_lines_and_closes_on_disconnect(self):
        async def lines():
            yield b"line 0\nline "
            yield b"1\n"
            while True:
                await asyncio.sleep(0.01)
                yield b"tick\n"

        async def main():
            a = self.agent()
            a.logs_lines = lines()
            await a.connect()
            status, chunks = await call("GET", "/api/logs/stream?node=w1", disconnect_after=2)
            await a.drain()
            return status, chunks, a.works
        status, chunks, works = run(main())
        self.assertEqual(status, 200)
        self.assertEqual(chunks[:2], [b'data: "line 0"\n\n', b'data: "line 1"\n\n'])
        self.assertEqual(works[0]["kind"], "logs")
        self.assertTrue(works[0]["closed_early"])

    def test_same_name_replaces_the_old_connection_with_4409(self):
        async def main():
            first = await self.agent().connect()
            second = await self.agent().connect()
            await asyncio.wait_for(first.ctl.closed.wait(), 2)
            await second.status(running_key=QWEN)
            node = nodes.HUB.nodes["w1"]
            return first.ctl.code, node.online, node.running_key
        self.assertEqual(run(main()), (4409, True, QWEN))

    def test_replacement_does_not_wait_for_the_old_close(self):
        async def main():
            await self.agent().connect()
            with mock.patch.object(nodes, "_close", lambda *a: asyncio.sleep(3600)):
                await asyncio.wait_for(self.agent().connect(), 2)
        run(main())

    def test_rpc_result_with_an_unhashable_id_is_ignored(self):
        async def main():
            a = await self.agent().connect()
            await a.ctl.send_json({"t": "rpc_result", "id": [1]})
            await a.status(running_key=QWEN)
            return nodes.HUB.nodes["w1"].running_key
        self.assertEqual(run(main()), QWEN)

    def test_cancelled_in_the_tick_its_sid_is_claimed_closes_the_work_connection(self):
        async def lines():
            while True:
                await asyncio.sleep(0.01)
                yield b"x"

        async def main():
            a = self.agent()
            a.logs_lines = lines()
            await a.connect()
            opening = asyncio.ensure_future(nodes.HUB.open("w1", "logs"))
            real = nodes.Hub._claim

            def claim(hub, sid):
                w = real(hub, sid)
                opening.cancel()
                return w
            with mock.patch.object(nodes.Hub, "_claim", claim):
                await asyncio.gather(opening, return_exceptions=True)
            await a.drain()
            return a.works[0]["closed_early"]
        self.assertTrue(run(main()))

    def test_claimed_sid_whose_accept_fails_fails_the_request(self):
        class NoAccept(WS):
            async def _app_send(self, msg):
                raise OSError("worker gone")

        async def main():
            a = self.agent()
            a.dial = False
            await a.connect()
            req = asyncio.ensure_future(self.node_client().post(
                "http://node.w1/v1/chat/completions", content=b"{}"))
            while not a.works:
                await asyncio.sleep(0.01)
            asyncio.ensure_future(NoAccept(f"/api/node/stream/{a.works[0]['sid']}").connect())
            with self.assertRaises(httpx.ConnectError):
                await req
        run(main())

    def test_status_feeds_state_gpu_metrics_and_history(self):
        gpu = {"utilization_pct": 50.0, "memory_used_mib": 30000.0, "memory_total_mib": 32607.0,
               "temperature_c": 60.0, "power_w": 400.0, "power_limit_w": 575.0, "name": "RTX"}
        metrics = {"kv_cache_usage": 0.25, "generation_tokens_total": 10.0,
                   "prompt_tokens_total": 5.0, "requests_running": 1.0, "requests_waiting": 0.0}
        launch = {"key": QWEN, "phase": "loading", "elapsed": 3, "log_tail": ["x"], "error": None}

        async def main():
            a = await self.agent().connect()
            await a.status(running_key=QWEN, gpu=gpu, metrics=metrics, launch=launch)
            await a.status(running_key=QWEN, gpu=gpu, metrics=metrics, launch=launch)
            async with self.client() as c:
                return [(await c.get(f"/api/{p}?node=w1")).json()
                        for p in ("state", "gpu", "metrics", "history")]
        st, g, m, h = run(main())
        self.assertEqual((st["running_key"], st["upstream"], st["launching"]), (QWEN, None, True))
        self.assertEqual(g["name"], "RTX")
        self.assertTrue(g["available"] and m["available"])
        self.assertEqual(len(h["samples"]), 1)                    # at most one per 5 s
        self.assertEqual((h["samples"][0]["gpu_util"], h["samples"][0]["kv_pct"]), (50.0, 25.0))

    def chat(self, browsing, disconnect_after=None):
        async def main():
            a = await self.agent().connect()
            await a.status(running_key=QWEN, served_model=QWEN)
            body = {"model": QWEN, "messages": [{"role": "user", "content": "hi"}],
                    "stream": True}
            if browsing:
                body["browsing"] = True
            status, chunks = await call("POST", "/api/chat", json.dumps(body).encode(),
                                        disconnect_after=disconnect_after)
            await a.drain()
            return status, chunks, a.works
        return run(main())

    def test_chat_routes_to_the_worker_by_model(self):
        self.inspect.return_value = LOCAL_INFO                    # the master serves gpt-oss
        events = sse(CHUNK, CHUNK, b"[DONE]")
        for browsing in (False, True):
            with self.subTest(browsing=browsing):
                self.up.requests.clear()
                self.up.stream(events)
                status, chunks, works = self.chat(browsing)
                self.assertEqual(status, 200)
                out = b"".join(chunks)
                if browsing:
                    self.assertIn(b'"browsing"', out)
                    self.assertTrue(out.endswith(b"data: [DONE]\n\n"))
                else:
                    self.assertEqual(out, b"".join(events))
                self.assertEqual(len(self.up.requests), 1)
                self.assertEqual(json.loads(self.up.requests[0][1])["model"], QWEN)
                self.assertEqual(self.local_up.requests, [])

    def test_chat_disconnect_closes_the_work_connection(self):
        for browsing in (False, True):
            with self.subTest(browsing=browsing):
                self.up.stream(sse(*[CHUNK] * 500), delay=0.01)
                status, chunks, works = self.chat(browsing, disconnect_after=3)
                self.assertEqual(status, 200)
                self.assertTrue(works[-1]["closed_early"], works)


if __name__ == "__main__":
    unittest.main()
