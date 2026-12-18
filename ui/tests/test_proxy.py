"""The /v1 proxy against a mock upstream: usage capture and release paths. No socket is opened:
app._upstream and app.client are replaced, and the TestClient is never entered,
so start-up tasks never run. The Worker* classes rerun every case against a
worker node: the real router, a fake agent and the mock model behind it."""

import asyncio
import json
import unittest
from unittest import mock

import httpx

import helpers
import app
import fake_agent
import nodes
import state
import tokens
import vllm_mgr
from fastapi.testclient import TestClient

INFO = {"Config": {"Env": ["VLLM_API_KEY=upstream-key"], "Labels": {}}}
SECRET = "sk-vl-test"


async def _stub_upstream(model=None):
    return "http://upstream.invalid", INFO, app.client


ROUTER = app._upstream


def sse(*objs, sep=b"\n\n"):
    out = []
    for o in objs:
        out.append(b"data: " + (o if isinstance(o, bytes) else json.dumps(o).encode()) + sep)
    return out


CHUNK = {"choices": [{"index": 0, "delta": {"content": "hi"}}]}
USAGE_CHUNK = {"choices": [], "usage": {"prompt_tokens": 11, "completion_tokens": 3}}


class Upstream:
    """MockTransport handler: records each request, answers with self.reply."""

    def __init__(self):
        self.requests = []
        self.reply = None

    async def __call__(self, request: httpx.Request):
        body = await request.aread()
        self.requests.append((request, body))
        return self.reply(request, body)

    def stream(self, events, status=200, gate=None, fail_after=None, delay=0.0):
        async def gen():
            for i, ev in enumerate(events):
                if fail_after is not None and i == fail_after:
                    raise httpx.ReadError("upstream died")
                if delay:
                    await asyncio.sleep(delay)
                yield ev
            if gate is not None:
                await gate.wait()
        self.reply = lambda req, body: httpx.Response(
            status, headers={"content-type": "text/event-stream"}, content=gen())

    def json(self, obj, status=200):
        async def gen():                 # a bytes body would arrive already consumed
            yield json.dumps(obj).encode()
        self.reply = lambda req, body: httpx.Response(
            status, headers={"content-type": "application/json"}, content=gen())


class ProxyCase(unittest.TestCase):
    UPSTREAM_AUTH = "Bearer upstream-key"

    def setUp(self):
        helpers.reset_data_dir()
        nodes.HUB = nodes.Hub()
        self.tok = tokens.new_token("t", secret=SECRET)
        app.store = tokens.Store([self.tok], state.DATA_DIR / "usage.json")
        app._upstream = _stub_upstream
        self.up = Upstream()
        app.client = httpx.AsyncClient(transport=httpx.MockTransport(self.up))
        self.http = TestClient(app.app)

    def serve_pinned(self, served):
        pinned = {"Config": {"Env": [], "Labels": {"vllm.served-model": served}}}

        async def stub(model=None):
            return "http://upstream.invalid", pinned, app.client
        app._upstream = stub

    def usage(self):
        return app.store.usage.get(self.tok["id"], {})

    def log(self):
        return app.store.requests(self.tok["id"])

    def post(self, path, body, secret=SECRET, raw=None):
        return self.http.post(path, content=raw if raw is not None else json.dumps(body),
                              headers={"Authorization": f"Bearer {secret}",
                                       "Content-Type": "application/json",
                                       "Accept-Encoding": "gzip, br"})


class ProxyTest(ProxyCase):
    """Usage injection, stripping and capture."""

    def test_stream_without_usage_gets_it_injected_and_stripped(self):
        events = sse(CHUNK, CHUNK, USAGE_CHUNK, b"[DONE]")
        self.up.stream(events)
        r = self.post("/v1/chat/completions", {"model": "m", "stream": True, "messages": []})
        self.assertEqual(r.status_code, 200)
        sent = json.loads(self.up.requests[0][1])
        self.assertEqual(sent["stream_options"], {"include_usage": True})
        self.assertEqual(r.content, events[0] + events[1] + events[3])
        u = self.usage()
        self.assertEqual((u["prompt_tokens"], u["completion_tokens"], u["requests"], u["ok"]),
                         (11, 3, 1, 1))
        self.assertFalse(self.log()[0]["estimated"])
        self.assertEqual(self.up.requests[0][0].headers["authorization"], self.UPSTREAM_AUTH)

    def test_stream_that_asked_for_usage_is_byte_exact(self):
        events = sse(CHUNK, USAGE_CHUNK, b"[DONE]")
        self.up.stream(events)
        r = self.post("/v1/chat/completions", {"stream": True, "messages": [],
                                               "stream_options": {"include_usage": True}})
        self.assertEqual(r.content, b"".join(events))
        self.assertEqual(self.usage()["completion_tokens"], 3)

    def test_non_streamed_usage(self):
        self.up.json({"choices": [], "usage": {"prompt_tokens": 5, "completion_tokens": 7}})
        r = self.post("/v1/chat/completions", {"messages": []})
        self.assertEqual(r.json()["usage"]["completion_tokens"], 7)
        self.assertEqual((self.usage()["prompt_tokens"], self.usage()["completion_tokens"]), (5, 7))

    def test_bad_stream_flags_get_400(self):
        for body in ({"stream": 1}, {"stream": "true"}, {"stream": True, "stream_options": 1}):
            with self.subTest(body=body):
                r = self.post("/v1/chat/completions", body)
                self.assertEqual(r.status_code, 400)
                self.assertEqual(r.json()["error"]["code"], "invalid_stream_flag")
        self.assertEqual(self.up.requests, [])
        self.assertEqual((self.usage()["requests"], self.usage()["errors"]), (3, 3))

    def test_duplicate_stream_options_collapse_to_one(self):
        self.up.stream(sse(USAGE_CHUNK))
        raw = b'{"stream": true, "stream_options": {"include_usage": false},' \
              b' "stream_options": {"include_usage": false}}'
        self.post("/v1/chat/completions", None, raw=raw)
        sent = self.up.requests[0][1]
        self.assertEqual(sent.count(b"stream_options"), 1)
        self.assertEqual(json.loads(sent)["stream_options"], {"include_usage": True})

    def test_upstream_always_gets_identity_encoding(self):
        self.up.json({"data": []})
        self.http.get("/v1/models", headers={"Authorization": f"Bearer {SECRET}",
                                             "Accept-Encoding": "gzip"})
        self.post("/v1/completions", {"prompt": "x"})
        for req, _ in self.up.requests:
            self.assertEqual(req.headers["accept-encoding"], "identity")
        self.assertEqual(self.usage()["requests"], 2)

    def test_crlf_stream(self):
        events = sse(CHUNK, USAGE_CHUNK, b"[DONE]", sep=b"\r\n\r\n")
        self.up.stream(events)
        r = self.post("/v1/chat/completions", {"stream": True})
        self.assertEqual(r.content, events[0] + events[2])
        self.assertEqual(self.usage()["prompt_tokens"], 11)

    def test_oversized_event_is_forwarded_intact(self):
        big = b"data: " + b"x" * (2 << 20) + b"\n\n"
        self.up.stream([big[i:i + 65536] for i in range(0, len(big), 65536)])
        body = {"stream": True}
        r = self.post("/v1/chat/completions", body)
        self.assertEqual(r.content, big)
        self.assertTrue(self.log()[0]["estimated"])

    def test_responses_api_is_not_injected(self):
        self.up.stream(sse({"type": "response.completed",
                            "response": {"usage": {"input_tokens": 2, "output_tokens": 9}}}))
        self.post("/v1/responses", {"stream": True, "input": "x"})
        self.assertNotIn("stream_options", json.loads(self.up.requests[0][1]))
        self.assertEqual(self.usage()["completion_tokens"], 9)

    def test_non_object_body_is_forwarded_byte_exact(self):
        self.up.json({"usage": {"prompt_tokens": 1, "completion_tokens": 1}})
        self.post("/v1/embeddings", None, raw=b"[1, 2]")
        self.assertEqual(self.up.requests[0][1], b"[1, 2]")

    def test_deeply_nested_body_is_forwarded_byte_exact(self):
        self.up.json({"usage": {"prompt_tokens": 1, "completion_tokens": 1}})
        r = self.post("/v1/embeddings", None, raw=b"[" * 200000)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(self.up.requests[0][1], b"[" * 200000)

    def test_denials(self):
        r = self.post("/v1/models", {}, secret="nope")
        self.assertEqual((r.status_code, r.headers["www-authenticate"]), (401, "Bearer"))
        self.assertEqual(r.json()["error"]["code"], "invalid_api_key")
        app.store.tokens[self.tok["id"]]["rate_per_min"] = 1
        self.up.json({"data": []})
        self.http.get("/v1/models", headers={"Authorization": f"Bearer {SECRET}"})
        r = self.http.get("/v1/models", headers={"Authorization": f"Bearer {SECRET}"})
        self.assertEqual(r.status_code, 429)
        self.assertEqual(r.json()["error"]["type"], "rate_limit_error")
        self.assertTrue(0 < int(r.headers["retry-after"]) <= 60)

    def test_strict_engine_model_is_pinned(self):
        self.serve_pinned("qwen4")
        self.up.json({"usage": {"prompt_tokens": 1, "completion_tokens": 1}})
        self.post("/v1/chat/completions", {"model": "default"})
        self.assertEqual(json.loads(self.up.requests[0][1])["model"], "qwen4")
        self.assertNotIn("authorization", self.up.requests[0][0].headers)


class Harness:
    """Drives the ASGI app directly (with its http middleware) to control the
    client side: when it disconnects and whether send fails."""

    def __init__(self, spec, body=b'{"stream": true}', disconnect_at=None,
                 disconnect_in_body=False, send_fails_at=None):
        self.spec, self.body = spec, body
        self.disconnect_at = disconnect_at          # after N body chunks (0 = before any)
        self.disconnect_in_body = disconnect_in_body
        self.send_fails_at = send_fails_at
        self.chunks = []
        self.gone = asyncio.Event()
        self.body_sent = False

    async def receive(self):
        if self.disconnect_in_body:
            return {"type": "http.disconnect"}
        if not self.body_sent:
            self.body_sent = True
            if self.disconnect_at == 0:
                self.gone.set()
            return {"type": "http.request", "body": self.body, "more_body": False}
        await self.gone.wait()
        return {"type": "http.disconnect"}

    async def send(self, msg):
        if self.gone.is_set() and self.spec == "2.4":
            raise OSError("client gone")          # what uvicorn does after a disconnect
        if msg["type"] == "http.response.body" and msg.get("body"):
            if self.send_fails_at is not None and len(self.chunks) == self.send_fails_at:
                raise OSError("broken pipe")
            self.chunks.append(msg["body"])
            if self.disconnect_at is not None and len(self.chunks) >= self.disconnect_at:
                self.gone.set()

    async def run(self):
        scope = {"type": "http", "asgi": {"version": "3.0", "spec_version": self.spec},
                 "http_version": "1.1", "method": "POST", "scheme": "http",
                 "path": "/v1/chat/completions", "raw_path": b"/v1/chat/completions",
                 "query_string": b"", "root_path": "", "server": ("test", 80),
                 "client": ("192.0.2.7", 40000),
                 "headers": [(b"authorization", f"Bearer {SECRET}".encode()),
                             (b"content-type", b"application/json"),
                             (b"content-length", str(len(self.body)).encode())]}
        try:
            await asyncio.wait_for(app.app(scope, self.receive, self.send), 5)
        except asyncio.TimeoutError:
            raise AssertionError("request hung")
        except Exception:
            pass                                  # the server sees these; the ledger must not


class ReleaseTest(ProxyCase):
    """In-flight back to 0 and exactly one log entry, whatever happens."""

    def scenario(self, spec, upstream, **harness):
        upstream()
        h = Harness(spec, **harness)

        async def main():
            await h.run()
            await self.settle()
            # Read before the loop closes: asyncio.run() finalizes orphaned
            # generators on its way out, which a running server never does.
            return dict(app.store.inflight), len(self.log())
        inflight, logged = asyncio.run(main())
        self.assertEqual(inflight, {}, "in-flight not released")
        self.assertEqual(logged, 1, self.log())
        return h

    async def settle(self):
        pass

    def check_case(self, name):
        pass

    def test_all_paths_both_specs(self):
        events = sse(CHUNK, CHUNK, CHUNK, CHUNK, USAGE_CHUNK, b"[DONE]")
        cases = {
            "normal": (lambda: self.up.stream(events), {}),
            "upstream raises mid-body": (lambda: self.up.stream(events, fail_after=2), {}),
            "disconnect before first chunk": (lambda: self.up.stream(events, delay=0.01),
                                              {"disconnect_at": 0}),
            "disconnect mid-stream": (lambda: self.up.stream(events, delay=0.01),
                                      {"disconnect_at": 2}),
            "send raises OSError": (lambda: self.up.stream(events), {"send_fails_at": 1}),
            "send raises on the first chunk": (lambda: self.up.stream(events),
                                               {"send_fails_at": 0}),
            "disconnect before first chunk, no delay": (lambda: self.up.stream(events),
                                                        {"disconnect_at": 0}),
            "ClientDisconnect reading body": (lambda: self.up.stream(events),
                                              {"disconnect_in_body": True}),
            "upstream unreachable": (lambda: setattr(self.up, "reply", _refuse), {}),
        }
        for spec in ("2.3", "2.4"):
            for name, (upstream, harness) in cases.items():
                with self.subTest(spec=spec, case=name):
                    self.setUp()
                    self.scenario(spec, upstream, **harness)
                    self.check_case(name)

    def test_client_abort_is_charged_the_floor(self):
        """Closed by the client after 3 events → 3 completion + prompt estimate."""
        gate = asyncio.Event()                    # never set: the model is still generating
        body = b'{"stream": true, "messages": [{"role": "user", "content": "hello there"}]}'
        h = self.scenario("2.3", lambda: self.up.stream(sse(CHUNK, CHUNK, CHUNK), gate=gate),
                          body=body, disconnect_at=3)
        self.assertEqual(len(h.chunks), 3)
        entry = self.log()[0]
        self.assertEqual((entry["prompt"], entry["completion"], entry["estimated"]),
                         (len(body) // 4, 3, True))


def _refuse(request, body):
    raise httpx.ConnectError("refused")


class WorkerTarget:
    """No local model; one worker (w1) serves, so route(None) picks it. The
    agent swaps in its own key, as the real one does."""
    UPSTREAM_AUTH = "Bearer worker-key"
    END_DELAY = 0.0

    def setUp(self):
        super().setUp()
        nodes.HUB.key = fake_agent.KEY
        app._upstream = ROUTER
        patcher = mock.patch.object(vllm_mgr, "inspect_container", mock.AsyncMock(return_value=None))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.agent = fake_agent.FakeAgent("w1", up=self.up, end_delay=self.END_DELAY)
        fake_agent.attach(self.agent, running_key="qwen4-uncensored")

    def serve_pinned(self, served):
        self.agent.auth = None
        fake_agent.attach(self.agent, running_key="qwen4-uncensored", served_model=served)


class WorkerProxyTest(WorkerTarget, ProxyTest):
    def test_head_without_the_cluster_key_or_host(self):
        self.up.json({"usage": {"prompt_tokens": 1, "completion_tokens": 1}})
        self.post("/v1/chat/completions", {"model": "default"})
        names = [k.lower() for k, _ in self.agent.works[0]["head"]["headers"]]
        self.assertNotIn(fake_agent.KEY, json.dumps(self.agent.works[0]["head"]))
        self.assertNotIn("authorization", names)
        self.assertEqual(self.agent.works[0]["head"]["target"], "/v1/chat/completions")


REAL_ABORT = nodes._Work.abort
DISCONNECTS = {"disconnect before first chunk", "disconnect mid-stream", "send raises OSError",
               "send raises on the first chunk", "disconnect before first chunk, no delay"}


class WorkerReleaseTest(WorkerTarget, ReleaseTest):
    """Plus: abort() takes effect exactly once on a client disconnect and the
    agent sees its work connection closed before `end`; never on a normal end.
    The agent holds `end` back a little so a disconnect always beats it."""
    END_DELAY = 0.3

    def setUp(self):
        super().setUp()
        self.aborts = 0

        def counting(w):
            if not (w.finished or w.aborted):
                self.aborts += 1
            REAL_ABORT(w)
        patcher = mock.patch.object(nodes._Work, "abort", counting)
        patcher.start()
        self.addCleanup(patcher.stop)

    async def settle(self):
        await self.agent.drain()

    def check_case(self, name):
        early = [w for w in self.agent.works if w["closed_early"]]
        if name in DISCONNECTS:
            self.assertEqual(self.aborts, 1, name)
            self.assertEqual(len(early), 1, self.agent.works)
            self.assertEqual(len(self.agent.works), 1)
        else:
            self.assertEqual(self.aborts, 0, name)
            self.assertEqual(early, [], self.agent.works)


if __name__ == "__main__":
    unittest.main()
