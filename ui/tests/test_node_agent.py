"""node_agent against a fake master (loopback websocket server) and a fake model
(httpx.MockTransport). No docker: every vllm_mgr/subprocess call is patched."""

import asyncio
import json
import tempfile
import unittest
from http import HTTPStatus
from pathlib import Path
from unittest import mock

import helpers  # noqa: F401  (data-dir guard, must precede app imports)
import httpx
import state
import vllm_mgr
import node_agent
from websockets.asyncio.server import serve

KEY = "k" * 40
UPSTREAM_KEY = "upstream-secret"
INFO = {
    "Config": {"Labels": {"vllm.model-key": "qwen4-uncensored", "vllm.served-model": "qwen4-uncensored"},
               "Env": [f"VLLM_API_KEY={UPSTREAM_KEY}"], "Cmd": ["pack.basalt", "--max-context", "1000"]},
    "HostConfig": {"PortBindings": {"8000/tcp": [{"HostIp": "127.0.0.1", "HostPort": "8080"}]}},
    "State": {"Status": "running", "Health": {"Status": "healthy"}, "RestartCount": 0, "StartedAt": "x"},
}
GPU = {"name": "RTX 5090", "utilization_pct": 1.0, "memory_used_mib": 1.0, "memory_total_mib": 32607.0,
       "temperature_c": 40.0, "power_w": 50.0, "power_limit_w": 575.0}
HW = {"ram_total_gib": 59.0, "ram_available_gib": 50.0, "disk_free_gib": 500.0, "cpu": 16}


class FakeMaster:
    def __init__(self, deny: int | None = None, close_after_hello: tuple | None = None):
        self.deny, self.close_after_hello = deny, close_after_hello
        self.inbox: asyncio.Queue = asyncio.Queue()
        self.ctrl = None
        self.ctrl_ready = asyncio.Event()
        self.streams: dict[str, asyncio.Future] = {}
        self.auth: list[str] = []

    async def __aenter__(self):
        self.server = await serve(self.handler, "127.0.0.1", 0, compression=None,
                                  process_request=self.process_request)
        self.url = f"http://127.0.0.1:{self.server.sockets[0].getsockname()[1]}"
        return self

    async def __aexit__(self, *a):
        self.server.close()
        await self.server.wait_closed()

    def process_request(self, conn, request):
        self.auth.append(request.headers.get("Authorization", ""))
        if self.deny:
            return conn.respond(HTTPStatus(self.deny), "no\n")

    async def handler(self, ws):
        if ws.request.path == "/api/node/ws":
            self.hello = json.loads(await ws.recv())
            if self.close_after_hello:
                return await ws.close(*self.close_after_hello)
            await ws.send(json.dumps({"t": "welcome", "proto": 1}))
            self.ctrl = ws
            self.ctrl_ready.set()
            async for m in ws:
                self.inbox.put_nowait(json.loads(m))
        else:
            self.streams[ws.request.path.rsplit("/", 1)[1]].set_result(ws)
            await ws.wait_closed()

    async def recv(self, t: str):
        while True:
            m = await asyncio.wait_for(self.inbox.get(), 10)
            if m["t"] == t:
                return m

    async def rpc(self, op, args, rid="1"):
        await self.ctrl.send(json.dumps({"t": "rpc", "id": rid, "op": op, "args": args}))
        while True:
            m = await self.recv("rpc_result")
            if m["id"] == rid:
                return m

    async def open(self, kind, **kw):
        sid = f"sid{len(self.streams)}"
        self.streams[sid] = asyncio.get_running_loop().create_future()
        await self.ctrl.send(json.dumps({"t": "open", "sid": sid, "kind": kind, **kw}))
        return await asyncio.wait_for(self.streams[sid], 10)


async def exchange(ws, method, target, body=b"", headers=()):
    """Send one http request on a work socket; return (head, body_frames, end)."""
    await ws.send(json.dumps({"method": method, "target": target, "headers": list(headers)}))
    if body:
        await ws.send(body)
    await ws.send(json.dumps({"t": "end"}))
    head = json.loads(await asyncio.wait_for(ws.recv(), 10))
    frames = []
    while True:
        f = await asyncio.wait_for(ws.recv(), 10)
        if isinstance(f, str):
            return head, frames, json.loads(f)
        frames.append(f)


class Base(unittest.IsolatedAsyncioTestCase):
    model_handler = None

    async def asyncSetUp(self):
        helpers.reset_data_dir()
        self.master = await FakeMaster().__aenter__()
        self.addAsyncCleanup(lambda: self.master.__aexit__())
        self.seen: list[httpx.Request] = []
        self.upstream_closed = asyncio.Event()
        self.client = httpx.AsyncClient(transport=httpx.MockTransport(self.upstream))
        self.addAsyncCleanup(self.client.aclose)
        self.info = INFO
        for p in (mock.patch.object(vllm_mgr, "inspect_container", self._inspect),
                  mock.patch.object(vllm_mgr, "gpu_stats", mock.AsyncMock(return_value=GPU)),
                  mock.patch.object(vllm_mgr, "host_hw", lambda *a, **k: dict(self.hw)),
                  mock.patch.object(vllm_mgr, "_run", self._run),
                  mock.patch.dict("os.environ", clear=False)):
            p.start()
            self.addCleanup(p.stop)
        self.hw = dict(HW)
        self.docker_mem = "0B / 59GiB"
        self.agent = node_agent.Agent(self.master.url, KEY, "w1", client=self.client)
        self.session = None

    async def _inspect(self):
        return self.info

    async def _run(self, cmd, timeout=20):
        if cmd[:3] == ["docker", "image", "ls"]:
            return 0, "basalt:v0.7.2\nubuntu:22.04\nvllm/vllm-openai:latest\n<none>:<none>\n", ""
        if cmd[:2] == ["docker", "stats"]:
            return 0, self.docker_mem, ""
        raise AssertionError(cmd)

    async def upstream(self, req: httpx.Request) -> httpx.Response:
        self.seen.append(req)
        if req.url.path == "/health":
            return httpx.Response(200)
        if req.url.path == "/metrics":
            return httpx.Response(200, text="vllm:num_requests_running 2\n")
        if req.url.path == "/v1/sse":
            async def gen():
                for c in (b"data: 1\n\n", b"data: 2\n\n", b"data: [DONE]\n\n"):
                    yield c
            return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=gen())
        if req.url.path == "/v1/hang":
            async def hang():
                try:
                    yield b"first"
                    await asyncio.sleep(3600)
                finally:
                    self.upstream_closed.set()
            return httpx.Response(200, content=hang())
        return httpx.Response(200, json={"echo": (await req.aread()).decode()})

    async def connect(self):
        self.session = asyncio.create_task(self.agent.session())
        self.addAsyncCleanup(self._stop)
        await asyncio.wait_for(self.master.ctrl_ready.wait(), 10)

    async def _stop(self):
        self.session.cancel()
        await asyncio.gather(self.session, return_exceptions=True)
        for t in [*self.agent.work, *self.agent.rpcs]:
            t.cancel()


class ControlTests(Base):
    async def test_hello_and_status(self):
        await self.connect()
        h = self.master.hello
        self.assertEqual((h["t"], h["proto"], h["name"]), ("hello", 1, "w1"))
        self.assertIsInstance(h["commit"], str)
        self.assertEqual(h["hw"], {"gpu_name": "RTX 5090", "vram_total_gib": 31.8, **HW})
        self.assertEqual(h["images"], ["basalt:v0.7.2", "vllm/vllm-openai:latest"])
        q = h["models"]["qwen4-uncensored"]
        self.assertEqual(q["min_ram_gib"], 26)
        self.assertRegex(q["args"], r"^[0-9a-f]{16}$")
        self.assertIsNone(h["models"]["gpt-oss"]["min_ram_gib"])
        self.assertEqual(self.master.auth, [f"Bearer {KEY}"])
        s = await self.master.recv("status")
        self.assertEqual((s["running_key"], s["served_model"], s["healthy"]),
                         ("qwen4-uncensored", "qwen4-uncensored", True))
        self.assertEqual(s["gpu"]["name"], "RTX 5090")
        self.assertEqual(s["metrics"]["requests_running"], 2)
        self.assertEqual(s["container"]["health"], "healthy")
        self.assertEqual(s["container"]["effective_flags"]["--max-context"], "1000")
        self.assertEqual((s["ram_available_gib"], s["disk_free_gib"]), (50.0, 500.0))

    async def test_status_pushed_on_change(self):
        await self.connect()
        await self.master.recv("status")
        self.info = None
        s = await asyncio.wait_for(self.master.recv("status"), 3)  # well under the 5 s tick
        self.assertIsNone(s["running_key"])
        self.assertIsNone(s["container"])

    async def test_start_validation(self):
        await self.connect()
        r = await self.master.rpc("start", {"key": "nope"})
        self.assertEqual((r["ok"], r["code"]), (False, 404))
        r = await self.master.rpc("start", {"key": "qwen4-uncensored", "overrides": {"max_model_len": 5}})
        self.assertEqual((r["ok"], r["code"]), (False, 422))
        r = await self.master.rpc("start", {"key": "qwen4-uncensored", "overrides": "x"})
        self.assertEqual(r["code"], 422)
        self.hw["ram_available_gib"] = 10.0
        r = await self.master.rpc("start", {"key": "qwen4-uncensored"})
        self.assertEqual((r["code"], "RAM" in r["error"]), (409, True))
        self.docker_mem = "20GiB / 59GiB"   # the running model's RAM is freed by the relaunch
        with mock.patch.object(vllm_mgr.Launcher, "start", mock.AsyncMock()):
            r = await self.master.rpc("start", {"key": "qwen4-uncensored"})
        self.assertTrue(r["ok"])
        self.hw.update(ram_available_gib=50.0, disk_free_gib=5.0)
        r = await self.master.rpc("start", {"key": "qwen4-uncensored"})
        self.assertEqual((r["code"], "disk" in r["error"]), (409, True))

    async def test_start_launches_loopback_with_upstream_key(self):
        await self.connect()
        with mock.patch.object(vllm_mgr.Launcher, "start", mock.AsyncMock()) as st:
            r = await self.master.rpc("start", {"key": "gpt-oss", "overrides": {"max_model_len": 4096}})
        self.assertTrue(r["ok"])
        st.assert_awaited_once_with("gpt-oss", ["--max-model-len", "4096"],
                                    bind={"host": "127.0.0.1", "port": 8080},
                                    api_key=state.load()["upstream_key"])

    async def test_start_refused_while_launching(self):
        await self.connect()
        self.agent.launcher.proc = mock.Mock(returncode=None)
        r = await self.master.rpc("start", {"key": "gpt-oss"})
        self.assertEqual((r["code"], r["error"]), (409, "a launch is already in progress"))

    async def test_logs_rpc_truncates_at_line_start(self):
        await self.connect()
        text = "".join(f"line {i:07d} {'x' * 40}\n" for i in range(20000))
        self.assertGreater(len(text), 512 * 1024)
        with mock.patch.object(vllm_mgr, "docker_logs", mock.AsyncMock(return_value=text)):
            r = await self.master.rpc("logs", {"tail": 2000})
        out = r["result"]
        self.assertLessEqual(len(out.encode()), 512 * 1024)
        self.assertTrue(out.startswith("line ") and out.endswith("\n"))
        self.assertTrue(text.endswith(out))
        r = await self.master.rpc("logs", {"tail": 5000})
        self.assertEqual(r["code"], 422)

    async def test_stop_rpc(self):
        await self.connect()
        self.agent.launcher.current = {"key": "gpt-oss", "started_at": 0, "returncode": 0, "error": None}
        with mock.patch.object(vllm_mgr, "stop_container", mock.AsyncMock(return_value=True)):
            r = await self.master.rpc("stop", {})
        self.assertEqual(r["result"], {"stopped": True})
        self.assertIsNone(self.agent.launcher.current)

    async def test_status_push_failure_drops_the_session(self):
        await self.connect()
        await self.master.recv("status")
        with mock.patch.object(vllm_mgr, "inspect_container",
                               mock.AsyncMock(side_effect=OSError(12, "no memory"))):
            await asyncio.wait_for(asyncio.gather(self.session, return_exceptions=True), 10)
        self.assertTrue(self.session.done())


class WorkTests(Base):
    async def test_http_round_trip_streams_sse(self):
        await self.connect()
        ws = await self.master.open("http")
        head, frames, end = await exchange(
            ws, "POST", "/v1/sse?a=1", b'{"x":1}',
            [["Host", "evil"], ["Authorization", "Bearer client"], ["content-type", "application/json"]])
        self.assertEqual(head["status"], 200)
        self.assertEqual(frames, [b"data: 1\n\n", b"data: 2\n\n", b"data: [DONE]\n\n"])
        self.assertEqual(end, {"t": "end"})
        req = self.seen[-1]
        self.assertEqual(req.headers["authorization"], f"Bearer {UPSTREAM_KEY}")
        self.assertNotEqual(req.headers["host"], "evil")
        self.assertEqual(str(req.url), "http://127.0.0.1:8080/v1/sse?a=1")
        self.assertEqual(req.content, b'{"x":1}')
        self.assertEqual(self.master.auth[-1], f"Bearer {KEY}")

    async def test_target_rejected(self):
        await self.connect()
        for target in ("/v1/../etc", "/etc/passwd", "/v1/%2e%2e/x", "/%2e%2e/v1/x", "v1/x", "/healthz"):
            with self.subTest(target=target):
                ws = await self.master.open("http")
                head, frames, end = await exchange(ws, "GET", target)
                self.assertEqual(head["status"], 400)
                self.assertEqual(end, {"t": "end"})
        self.assertFalse([r for r in self.seen if r.url.path not in ("/health", "/metrics")])
        for ok in ("/health", "/metrics", "/v1/models?x=1"):
            self.assertTrue(node_agent.target_ok(ok))

    async def test_no_response_sends_error_head(self):
        await self.connect()
        self.info = None
        self.agent.info = None
        ws = await self.master.open("http")
        await ws.send(json.dumps({"method": "GET", "target": "/v1/models", "headers": []}))
        await ws.send(json.dumps({"t": "end"}))
        self.assertIn("error", json.loads(await asyncio.wait_for(ws.recv(), 10)))

    async def test_close_cancels_upstream_request(self):
        await self.connect()
        ws = await self.master.open("http")
        await ws.send(json.dumps({"method": "POST", "target": "/v1/hang", "headers": []}))
        await ws.send(json.dumps({"t": "end"}))
        json.loads(await asyncio.wait_for(ws.recv(), 10))
        self.assertEqual(await asyncio.wait_for(ws.recv(), 10), b"first")
        await ws.close()
        await asyncio.wait_for(self.upstream_closed.wait(), 5)

    async def test_out_of_order_frame_closes_1008(self):
        await self.connect()
        ws = await self.master.open("http")
        await ws.send(json.dumps({"method": "POST", "target": "/v1/hang", "headers": []}))
        await ws.send(json.dumps({"t": "end"}))
        await ws.send(b"late body")
        await asyncio.wait_for(ws.wait_closed(), 10)
        self.assertEqual(ws.close_code, 1008)

    async def test_logs_stream_and_kill_on_close(self):
        class Proc:
            returncode = None
            killed = asyncio.Event()

            def __init__(self):
                self.chunks = [b"l1\n", b"l2\n"]
                self.stdout = self

            async def read(self, n):
                if self.chunks:
                    return self.chunks.pop(0)
                await asyncio.sleep(3600)

            def kill(self):
                self.killed.set()
                self.returncode = -9

            async def wait(self):
                return self.returncode
        proc, cmds = Proc(), []

        async def spawn(*cmd, **kw):
            cmds.append(cmd)
            return proc
        await self.connect()
        with mock.patch.object(node_agent, "_spawn", spawn):
            ws = await self.master.open("logs", tail=50)
            self.assertEqual([await asyncio.wait_for(ws.recv(), 10) for _ in range(2)], [b"l1\n", b"l2\n"])
            self.assertEqual(cmds, [("docker", "logs", "-f", "--tail", "50", "vllm")])
            await ws.close()
            await asyncio.wait_for(proc.killed.wait(), 5)


class ReconnectTests(unittest.IsolatedAsyncioTestCase):
    async def delays(self, n, master=None, url=None):
        got, enough = [], asyncio.Event()

        async def sleep(d):
            got.append(d)
            if len(got) >= n:
                enough.set()
                await asyncio.sleep(3600)
        agent = node_agent.Agent(url or master.url, KEY, "w1")
        with mock.patch.object(node_agent, "_sleep", sleep), \
                mock.patch.object(vllm_mgr, "gpu_stats", mock.AsyncMock(return_value=None)), \
                mock.patch.object(vllm_mgr, "_run", mock.AsyncMock(return_value=(1, "", ""))):
            task = asyncio.create_task(agent.run())
            await asyncio.wait_for(enough.wait(), 10)
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        return got

    async def test_401_and_404_retry_every_60s(self):
        for code in (401, 404):
            async with FakeMaster(deny=code) as m:
                self.assertEqual(await self.delays(1, m), [60], code)

    async def test_4400_and_4409_retry_every_60s(self):
        for close in ((4400, "protocol 2 unsupported, master speaks 1"), (4409, "replaced")):
            async with FakeMaster(close_after_hello=close) as m:
                self.assertEqual(await self.delays(1, m), [60], close)

    async def test_other_failures_back_off_1_2_4(self):
        s = __import__("socket").socket()
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
        s.close()  # nothing listens: connection refused
        self.assertEqual(await self.delays(3, url=f"http://127.0.0.1:{port}"), [1, 2, 4])


class HelperTests(unittest.TestCase):
    def test_ws_url(self):
        self.assertEqual(node_agent.ws_url("https://m.example.com/"), "wss://m.example.com")
        self.assertEqual(node_agent.ws_url("http://192.0.2.10:8090"), "ws://192.0.2.10:8090")
        with self.assertRaises(ValueError):
            node_agent.ws_url("ftp://x")

    def test_git_commit_reads_head_without_git(self):
        with tempfile.TemporaryDirectory() as d:
            g = Path(d, ".git")
            (g / "refs/heads").mkdir(parents=True)
            (g / "HEAD").write_text("ref: refs/heads/main\n")
            (g / "refs/heads/main").write_text("abcdef0123456789\n")
            self.assertEqual(node_agent.git_commit(Path(d)), "abcdef0")
            (g / "HEAD").write_text("1234567890abcdef\n")
            self.assertEqual(node_agent.git_commit(Path(d)), "1234567")
            self.assertEqual(node_agent.git_commit(Path(d, "none")), "unknown")

    def test_parse_mem(self):
        self.assertAlmostEqual(node_agent.parse_mem("1.5GiB / 59GiB"), 1.5)
        self.assertAlmostEqual(node_agent.parse_mem("512MiB / 1GiB"), 0.5)
        self.assertEqual(node_agent.parse_mem("garbage"), 0.0)


if __name__ == "__main__":
    unittest.main()
