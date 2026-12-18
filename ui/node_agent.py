"""Worker node agent: dials the master's /api/node/ws and serves its RPCs.

Wire protocol: docs/specs/2026-12-18-multi-node-design.md. The only module that
imports `websockets`. rpc_result is {"t","id","ok":bool,"result"} on success and
{"t","id","ok":false,"error":str,"code":int} on failure; code 404 = unknown key,
422 = invalid overrides/args, 409 = launch in progress or not enough RAM/disk,
500 = anything else (the master maps 404/422/409 to HTTP and the rest to 503).
Env: NODE_MASTER_URL, NODE_CLUSTER_KEY (never logged), NODE_NAME.
"""

import asyncio
import hashlib
import json
import os
import re
import socket
import sys
import time
import urllib.parse
from pathlib import Path

import httpx
from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed, InvalidStatus

import state
import vllm_mgr

PROTO = 1
MAX_FRAME = 1 << 20
CHUNK = 64 * 1024
LOGS_RESULT_MAX = 512 * 1024
MIN_DISK_GIB = 20
ENGINE_IMAGES = ("vllm/vllm-openai:", "basalt:", "bonsai-llamacpp:")
SID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_UNITS = {"b": 1, "kb": 1e3, "kib": 1024, "mb": 1e6, "mib": 2**20, "gb": 1e9, "gib": 2**30}

# Indirections the tests replace; nothing else touches real docker.
_spawn = asyncio.create_subprocess_exec
_sleep = asyncio.sleep


def log(msg: str) -> None:
    print(f"[node] {msg}", flush=True)


def ws_url(master: str) -> str:
    u = urllib.parse.urlsplit(master.strip())
    scheme = {"https": "wss", "http": "ws"}.get(u.scheme)
    if not scheme or not u.netloc:
        raise ValueError("NODE_MASTER_URL must be http(s)://host[:port]")
    return f"{scheme}://{u.netloc}{u.path.rstrip('/')}"


def git_commit(repo: Path = vllm_mgr.REPO_DIR) -> str:
    """Short commit read from .git directly: the agent image has no git."""
    try:
        git = repo / ".git"
        if git.is_file():  # worktree/submodule: "gitdir: <path>"
            git = (repo / git.read_text().split(":", 1)[1].strip()).resolve()
        head = (git / "HEAD").read_text().strip()
        if not head.startswith("ref:"):
            return head[:7]
        ref = head.split(None, 1)[1]
        for base in (git, *([git.parent.parent] if git.parent.name == "worktrees" else [])):
            if (base / ref).is_file():
                return (base / ref).read_text().strip()[:7]
        for line in (git / "packed-refs").read_text().splitlines():
            if line.endswith(" " + ref):
                return line[:7]
    except (OSError, IndexError):
        pass
    return "unknown"


def args_hash(m: dict) -> str:
    raw = json.dumps([m["repo"], m["runtime"], m["model_args"]])
    return hashlib.sha256(raw.encode()).hexdigest()[:16]


def target_ok(target: str) -> bool:
    path = target.split("?", 1)[0]
    dec = urllib.parse.unquote(path)
    if ".." in path or ".." in dec:
        return False
    return dec.startswith("/v1/") or dec in ("/health", "/metrics")


def cut_at_line(text: str, limit: int) -> str:
    """Last `limit` bytes of text, starting at a line start."""
    b = text.encode()
    if len(b) <= limit:
        return text
    b = b[-limit:]
    nl = b.find(b"\n")
    return (b[nl + 1:] if nl >= 0 else b).decode(errors="replace")


def parse_mem(s: str) -> float:
    """'12.3GiB / 58GiB' (docker stats MemUsage) → GiB used."""
    m = re.match(r"\s*([\d.]+)\s*([A-Za-z]+)", s)
    try:
        return float(m.group(1)) * _UNITS[m.group(2).lower()] / 2**30
    except (AttributeError, KeyError, ValueError):
        return 0.0


def retry_delay(exc: Exception, name: str) -> tuple[int | None, str | None]:
    """(fixed retry seconds, reason) for rejections that will not fix themselves."""
    if isinstance(exc, InvalidStatus):
        code = exc.response.status_code
        if code == 401:
            return 60, "cluster key rejected"
        if code == 404:
            return 60, "master has no CLUSTER_KEY"
    if isinstance(exc, ConnectionClosed) and exc.rcvd:
        if exc.rcvd.code == 4400:
            return 60, exc.rcvd.reason or "protocol error"
        if exc.rcvd.code == 4409:
            return 60, f"another node is connected as {name}"
    return None, None


class Agent:
    def __init__(self, master_url: str, key: str, name: str,
                 client: httpx.AsyncClient | None = None):
        self.base = ws_url(master_url)
        self.name = name
        self._headers = {"Authorization": f"Bearer {key}"}
        self.client = client or httpx.AsyncClient(
            timeout=httpx.Timeout(connect=5, read=None, write=None, pool=None))
        self.launcher = vllm_mgr.Launcher()
        self.info: dict | None = None
        self.work: set[asyncio.Task] = set()
        self.rpcs: set[asyncio.Task] = set()
        self.poke: asyncio.Event | None = None
        self._reason: str | None = None

    def _dial(self, path: str):
        return connect(self.base + path, additional_headers=self._headers,
                       compression=None, ping_interval=20, ping_timeout=20,
                       max_size=MAX_FRAME)

    # ── connection loop ──

    async def run(self) -> None:
        backoff = 1
        try:
            while True:
                t0 = time.monotonic()
                fixed = None
                try:
                    await self.session()
                except asyncio.CancelledError:
                    raise
                except Exception as e:  # noqa: BLE001 — every failure just retries
                    fixed, reason = retry_delay(e, self.name)
                    if reason is None:
                        reason = f"connection failed: {type(e).__name__}"
                    if reason != self._reason:  # log each distinct reason once
                        log(reason)
                        self._reason = reason
                if time.monotonic() - t0 >= 60:
                    backoff = 1
                wait = fixed or backoff
                if not fixed:
                    backoff = min(30, backoff * 2)
                await _sleep(wait)
        finally:
            for t in [*self.work, *self.rpcs]:
                t.cancel()

    async def hello(self) -> dict:
        g = await vllm_mgr.gpu_stats(None)
        hw = vllm_mgr.host_hw()
        rc, out, _ = await vllm_mgr._run(
            ["docker", "image", "ls", "--format", "{{.Repository}}:{{.Tag}}"])
        images = sorted({i for i in out.split() if i.startswith(ENGINE_IMAGES)}) if rc == 0 else []
        return {"t": "hello", "proto": PROTO, "name": self.name, "commit": git_commit(),
                "hw": {"gpu_name": g and g["name"],
                       "vram_total_gib": g and round(g["memory_total_mib"] / 1024, 1),
                       **{k: hw[k] for k in ("ram_total_gib", "ram_available_gib",
                                             "disk_free_gib", "cpu")}},
                "images": images,
                "models": {k: {"min_ram_gib": m["min_ram_gib"], "args": args_hash(m)}
                           for k, m in vllm_mgr.parse_run_sh().items()}}

    async def session(self) -> None:
        async with self._dial("/api/node/ws") as ws:
            await ws.send(json.dumps(await self.hello()))
            welcome = json.loads(await asyncio.wait_for(ws.recv(), 10))
            if welcome.get("t") != "welcome":
                await ws.close(1008, "expected welcome")
                return
            self._reason = None
            self.poke = asyncio.Event()
            pusher = asyncio.create_task(self.push_status(ws))
            pusher.add_done_callback(lambda t: self._pusher_done(ws, t))
            try:
                async for raw in ws:
                    try:
                        msg = json.loads(raw)
                        t = msg["t"]
                    except (ValueError, KeyError, TypeError):
                        await ws.close(1008, "malformed frame")
                        return
                    if t == "rpc":
                        self._track(self.rpcs, self.handle_rpc(ws, msg))
                    elif t == "open":
                        self._track(self.work, self.work_conn(msg))
            finally:
                pusher.cancel()

    def _pusher_done(self, ws, t: asyncio.Task) -> None:
        """A dead pusher would leave the master routing on a frozen status: drop the session."""
        if t.cancelled() or isinstance(t.exception(), ConnectionClosed):
            return
        log(f"status push failed: {type(t.exception()).__name__}; reconnecting")
        asyncio.ensure_future(ws.close(1011, "status push failed"))

    @staticmethod
    def _track(bag: set, coro) -> None:
        task = asyncio.create_task(coro)
        bag.add(task)
        task.add_done_callback(bag.discard)

    # ── status ──

    async def collect(self) -> dict:
        info = self.info = await vllm_mgr.inspect_container()
        base = vllm_mgr.container_upstream(info) if info else None
        healthy = False
        if base:
            try:
                healthy = (await self.client.get(base + "/health", timeout=3)).status_code == 200
            except httpx.HTTPError:
                pass
        return {"info": info, "base": base, "healthy": healthy,
                "launch": self.launcher.phase(info, healthy)}

    async def status(self, c: dict) -> dict:
        info, run_models = c["info"], vllm_mgr.parse_run_sh()
        launch = c["launch"]
        if launch:
            launch = {**launch, "log_tail": [ln[:2000] for ln in launch["log_tail"]]}
        metrics = None
        if c["base"]:
            try:
                r = await self.client.get(c["base"] + "/metrics", timeout=4,
                                          headers=self._auth(info))
                if r.status_code == 200:
                    metrics = vllm_mgr.summarize_metrics(r.text)
            except httpx.HTTPError:
                pass
        hw = vllm_mgr.host_hw()
        container = None
        if info:
            st = info.get("State", {})
            container = {"status": st.get("Status"),
                         "health": (st.get("Health") or {}).get("Status"),
                         "restart_count": st.get("RestartCount", 0),
                         "started_at": st.get("StartedAt"),
                         "effective_flags": vllm_mgr.effective_flags(info, run_models)}
        return {"t": "status",
                "running_key": vllm_mgr.container_model_key(info, run_models) if info else None,
                "served_model": vllm_mgr.container_served_model(info),
                "healthy": c["healthy"], "launch": launch,
                "gpu": await vllm_mgr.gpu_stats(None), "metrics": metrics,
                "container": container, "ram_available_gib": hw["ram_available_gib"],
                "disk_free_gib": hw["disk_free_gib"]}

    @staticmethod
    def _auth(info: dict | None) -> dict:
        key = vllm_mgr.container_api_key(info) if info else None
        return {"Authorization": f"Bearer {key}"} if key else {}

    async def push_status(self, ws) -> None:
        """Push on change (checked every second), every 5 s, every 2 s while launching."""
        last_sig, last_at = None, 0.0
        while True:
            c = await self.collect()
            run_models = vllm_mgr.parse_run_sh()
            phase = (c["launch"] or {}).get("phase")
            sig = (vllm_mgr.container_model_key(c["info"], run_models) if c["info"] else None,
                   c["healthy"], phase)
            every = 2 if (self.launcher.busy() or phase in ("preparing", "downloading", "loading")) else 5
            if sig != last_sig or time.monotonic() - last_at >= every:
                await ws.send(json.dumps(await self.status(c)))
                last_sig, last_at = sig, time.monotonic()
            try:
                await asyncio.wait_for(self.poke.wait(), 1)
                self.poke.clear()
                last_at = 0.0
            except asyncio.TimeoutError:
                pass

    # ── RPCs ──

    async def handle_rpc(self, ws, msg: dict) -> None:
        rid, out = msg.get("id"), {"t": "rpc_result", "id": msg.get("id")}
        try:
            out.update(ok=True, result=await self.rpc(msg.get("op"), msg.get("args") or {}))
        except RpcError as e:
            out.update(ok=False, error=str(e), code=e.code)
        except Exception as e:  # noqa: BLE001
            out.update(ok=False, error=f"{type(e).__name__}: {e}", code=500)
        if self.poke:
            self.poke.set()
        try:
            await ws.send(json.dumps(out))
        except ConnectionClosed:
            log(f"rpc {rid}: connection lost before the result")

    async def rpc(self, op, args: dict):
        if op == "start":
            return await self.rpc_start(args)
        if op == "stop":
            self.launcher.current = None  # as /api/stop does: no launch outlives a stop
            return {"stopped": await vllm_mgr.stop_container()}
        if op == "logs":
            try:
                tail = int(args.get("tail", 200))
            except (TypeError, ValueError):
                raise RpcError(422, "tail: not an integer")
            if not 1 <= tail <= 2000:
                raise RpcError(422, "tail: must be within [1, 2000]")
            text, limit = await vllm_mgr.docker_logs(tail), LOGS_RESULT_MAX
            while len(json.dumps({"result": cut_at_line(text, limit)})) > MAX_FRAME - 1024:
                limit //= 2  # escapes can make the JSON several times the text
            return cut_at_line(text, limit)
        raise RpcError(422, f"unknown op: {op!r}")

    async def rpc_start(self, args: dict) -> dict:
        key, overrides = args.get("key"), args.get("overrides") or {}
        models = vllm_mgr.parse_run_sh()
        if key not in models:
            raise RpcError(404, f"unknown model key: {key}")
        try:
            if not isinstance(overrides, dict):
                raise ValueError("overrides: must be an object")
            override_args = vllm_mgr.overrides_to_args(overrides)
        except ValueError as e:
            raise RpcError(422, str(e))
        if self.launcher.busy():
            raise RpcError(409, "a launch is already in progress")
        need, hw = models[key]["min_ram_gib"], vllm_mgr.host_hw()
        if need is not None and hw["ram_available_gib"] is not None:
            have = hw["ram_available_gib"] + await self.container_ram_gib()
            if need > have:
                raise RpcError(409, f"not enough RAM: {key} needs {need} GiB, "
                                    f"{have:.1f} GiB available on this node")
        if hw["disk_free_gib"] is not None and hw["disk_free_gib"] < MIN_DISK_GIB:
            raise RpcError(409, f"not enough disk: {hw['disk_free_gib']} GiB free, "
                                f"{MIN_DISK_GIB} GiB needed")
        env = {**vllm_mgr.env_file_defaults(), **os.environ}
        try:
            await self.launcher.start(
                key, override_args,
                bind={"host": "127.0.0.1", "port": env.get("HOST_PORT") or 8080},
                api_key=state.load()["upstream_key"])
        except RuntimeError as e:
            raise RpcError(409, str(e))
        return {"ok": True, "key": key, "args": override_args}

    async def container_ram_gib(self) -> float:
        """RAM the running model container holds, which a relaunch frees."""
        rc, out, _ = await vllm_mgr._run(
            ["docker", "stats", "--no-stream", "--format", "{{.MemUsage}}", vllm_mgr.CONTAINER])
        return parse_mem(out) if rc == 0 else 0.0

    # ── work connections ──

    async def work_conn(self, msg: dict) -> None:
        sid, kind = msg.get("sid"), msg.get("kind")
        if not isinstance(sid, str) or not SID_RE.match(sid) or kind not in ("http", "logs"):
            return
        try:
            async with self._dial(f"/api/node/stream/{sid}") as ws:
                if kind == "http":
                    await self.work_http(ws)
                else:
                    try:
                        tail = max(1, min(2000, int(msg.get("tail", 200))))
                    except (TypeError, ValueError):
                        tail = 200
                    await self.work_logs(ws, tail)
        except ConnectionClosed:
            pass
        except Exception as e:  # noqa: BLE001
            log(f"work connection {type(e).__name__}")  # never the sid or key

    @staticmethod
    async def _read_frames(ws, q: asyncio.Queue | None) -> None:
        """Feed request-body frames to q (None = discard), None sentinel at `end`.
        Returns when the socket closes or the frame order is violated."""
        ended = False
        try:
            async for frame in ws:
                if q is None:
                    continue
                if isinstance(frame, bytes) and not ended:
                    await q.put(frame)
                elif isinstance(frame, str) and not ended and json.loads(frame).get("t") == "end":
                    ended = True
                    await q.put(None)
                else:
                    await ws.close(1008, "frame out of order")
                    return
        except ValueError:
            await ws.close(1008, "malformed frame")
        except ConnectionClosed:
            pass

    @staticmethod
    async def _first_done(reader: asyncio.Task, worker: asyncio.Task) -> None:
        """Socket closed (reader wins) cancels the worker; worker done cancels the reader."""
        await asyncio.wait({reader, worker}, return_when=asyncio.FIRST_COMPLETED)
        for t in (reader, worker):
            t.cancel()
        for r in await asyncio.gather(reader, worker, return_exceptions=True):
            if isinstance(r, Exception) and not isinstance(r, ConnectionClosed):
                log(f"work connection {type(r).__name__}")  # never the sid or key

    async def work_logs(self, ws, tail: int) -> None:
        async def pump():
            proc = await _spawn("docker", "logs", "-f", "--tail", str(tail), vllm_mgr.CONTAINER,
                                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
            try:
                while chunk := await proc.stdout.read(CHUNK):
                    await ws.send(chunk)
            finally:
                if proc.returncode is None:
                    proc.kill()
                await proc.wait()
        await self._first_done(asyncio.create_task(self._read_frames(ws, None)),
                               asyncio.create_task(pump()))

    async def work_http(self, ws) -> None:
        try:
            head = json.loads(await ws.recv())
            head["method"], head["target"], head["headers"]
        except (ValueError, KeyError, TypeError):
            return await ws.close(1008, "malformed head")
        q: asyncio.Queue = asyncio.Queue(maxsize=16)

        async def respond():
            if not target_ok(head["target"]):
                await ws.send(json.dumps({"status": 400, "headers": [["content-type", "text/plain"]]}))
                await ws.send(b"bad request target")
                return await ws.send(json.dumps({"t": "end"}))
            info = self.info or await vllm_mgr.inspect_container()
            base = vllm_mgr.container_upstream(info) if info else None
            if not base:
                return await ws.send(json.dumps({"error": "no model container"}))
            headers = [(k, v) for k, v in head["headers"] if k.lower() not in ("host", "authorization")]
            headers += self._auth(info).items()
            first = await q.get()

            async def body():
                chunk = first
                while chunk is not None:
                    yield chunk
                    chunk = await q.get()
            req = self.client.build_request(head["method"], base + head["target"], headers=headers,
                                            content=None if first is None else body())
            try:
                resp = await self.client.send(req, stream=True)
            except httpx.HTTPError as e:
                return await ws.send(json.dumps({"error": f"{type(e).__name__}: {e}"}))
            try:
                await ws.send(json.dumps({"status": resp.status_code,
                                          "headers": [list(h) for h in resp.headers.multi_items()]}))
                err = None
                try:
                    async for chunk in resp.aiter_raw():
                        for i in range(0, len(chunk), CHUNK):
                            await ws.send(chunk[i:i + CHUNK])
                except httpx.HTTPError as e:
                    err = f"{type(e).__name__}: {e}"
                await ws.send(json.dumps({"t": "end", **({"error": err} if err else {})}))
            finally:
                await resp.aclose()

        await self._first_done(asyncio.create_task(self._read_frames(ws, q)),
                               asyncio.create_task(respond()))


class RpcError(Exception):
    def __init__(self, code: int, msg: str):
        super().__init__(msg)
        self.code = code


def main() -> None:
    url, key = os.environ.get("NODE_MASTER_URL", ""), os.environ.get("NODE_CLUSTER_KEY", "")
    name = os.environ.get("NODE_NAME") or socket.gethostname()
    if not url or not key:
        sys.exit("NODE_MASTER_URL and NODE_CLUSTER_KEY must be set")
    if url.startswith("http://"):
        log("WARNING: plain ws:// — the cluster key and prompts travel unencrypted and the "
            "master's identity is not verified; use only inside a private tunnel")
    log(f"starting as {name!r} -> {ws_url(url)}")
    try:
        asyncio.run(Agent(url, key, name).run())
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
