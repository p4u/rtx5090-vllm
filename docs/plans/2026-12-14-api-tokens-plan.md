# API tokens: implementation plan

Spec: docs/specs/2026-12-14-api-tokens-design.md (audited 2026-12-14, F1–F18 folded in)
Class: architectural
Repos and branches: /path/to/rtx5090-vllm → feat/api-tokens (base 61c2ab3)
Drafted in scratch worktree ~/.cache/rtx5090-vllm/scratch/api-tokens (branch plan/api-tokens, 6 commits on 61c2ab3); each task's diff below is that commit's exact diff, also exported as .delivery/2026-12-14-api-tokens/patches/task-N.patch (`git am` applies them in order on 61c2ab3).

Test totals while drafting, all in the throwaway container (`make test-ui`): after Task 1 7/7, Task 2 35/35, Task 3 49/49, Task 4 62/62, Tasks 5–6 62/62. Image `vllm-ui:latest` (Python 3.12.16, starlette 1.10.0, fastapi 0.165.0, httpx 0.28.1).

## Global Constraints
- Commit convention: conventional commits `type(scope): summary`, author and committer `Pau <pau@dabax.net>` (`git -c user.name=Pau -c user.email=pau@dabax.net commit ...`), no AI attribution and no Co-Authored-By trailers.
- Never push; commit with explicit paths only (`git add` new files first, then `commit -- <paths>`).
- Scratch and build output under `~/.cache/rtx5090-vllm/`, never /tmp on the host. (Inside the test container, `/tmp/vllm-ui-test` is the container's own tmpfs-like dir and disappears with it.)
- A production model runs in container `vllm` and the live UI in `vllm-ui`. Never restart, stop, exec into, or send requests to either; never read or write `/path/to/rtx5090-vllm/ui/data/`.
- Run tests only with `make test-ui`: a throwaway `vllm-ui` container, `--network none`, no docker socket, the repo's `ui/` mounted read-only, `VLLM_UI_DATA_DIR=/tmp/vllm-ui-test`. Tests stub `app._upstream` and `app.client` (httpx `MockTransport`) and never enter the `TestClient` context manager, so start-up tasks never run.
- The host has no fastapi; host `python3` is for stdlib-only checks. `node --check` is available for the JS.
- No new dependencies; the UI image stays code-free (FastAPI, httpx, itsdangerous, stdlib); frontend stays vanilla JS/CSS/SVG.
- No host-specific or private data in tracked files; examples use RFC 5737 addresses (`192.0.2.x`) and placeholders.
- Code comments 1–3 lines, saying why. Keep `run.sh` comments dense.
- Unchanged behaviour to preserve: the UI executes `./run.sh` and never re-implements launch flags; the proxy authenticates upstream with the key from `docker inspect`; `_pin_model`/`_pin_payload` still rewrite `model` for strict engines (Basalt); `/api/chat` and the tool loop are untouched apart from `_pin_model` being split.
- Between Task 1 and Task 4 the UI is not runnable (the migration drops `api_token`, which the old handlers read); the branch deploys only as a whole.

## Review Focus
Line numbers are in the final scratch tree (after Task 6).
- Bearer compare: `ui/tokens.py:425-435` `Store.lookup` — length cap 256 before any compare, UTF-8 bytes, `hmac.compare_digest` against every secret with no early exit; unknown bearer never stored (`begin`, `ui/tokens.py:468-499`, logs `token_id: None` and no bearer).
- Access order and limiter atomicity: `ui/tokens.py:443-466` (`_static_denial`, `status`) and `:468-499` (`begin`): no `await` between reading and updating `recent`/`inflight`; status follows the same order (AC16).
- `release()` call sites: `ui/tokens.py:371-382` (idempotent, synchronous); `ui/app.py:1118` and `:1199-1205` (site 1, `finally` + `handed_off`), `:1180-1189` (site 2, generator `finally`, no `await`), `:1191-1195` (site 3, `BackgroundTask` after `upstream.aclose()`). A missed path leaks a concurrency slot until restart.
- Body handling: `ui/app.py:1131-1154` — one `json.loads`, `type(stream) is not bool` (not `in (True, False)`, which would admit `1`), `json.dumps` forwarded, `content-length` dropped, `accept-encoding: identity` at `:1124-1129`.
- SSE strip: `ui/tokens.py:230-292` (`SSEMeter`) — boundaries `\r\n\r\n|\n\n|\r\r`, events forwarded byte-exact, drop only when injected and the client did not ask (`:287`), 1 MiB overflow goes raw and voids usage, never raises. Meter choice and `completion_call` in `ui/app.py:1167-1178`.
- Client IP: `ui/app.py:109-116` and `ui/serve.py:25-27, 40, 68-74` (`PEERS` keyed by the demux's local port; module alias so `import serve` is the running instance). `X-Forwarded-For` never read.
- Secrets exposure: `ui/app.py:517-625` — list uses `_token_public` (no `secret`), `Cache-Control: no-store` on create/show/rotate, `upstream_key` returned nowhere (asserted in `test_api.ApiCase.tearDown`).
- Request-log rendering: `ui/static/app.js:798-806` (`el()`: `textContent`/`setAttribute` only) and `loadRequests`; path truncated to 200 and query-free in `Store.begin` (`request.url.path`).
- Migration: `ui/state.py:49-91` — backup 0600 with `O_EXCL` before any change, `api_token` → "default (migrated)", fresh install → "default", damaged file raises `StateError` and is never rewritten, saves via 0600 tmp + `os.replace`.
- `up.sh:98-101, 119-123` — reads `upstream_key`, falls back to `api_token`, refuses to start a model with neither key and no `VLLM_API_KEY`.

## Task order and parallelism
| Task | Depends on | Repo/files | May run in parallel with |
|---|---|---|---|
| 1 | — | Makefile, ui/state.py, ui/tokens.py, ui/tests/{helpers,test_state}.py | — |
| 2 | 1 | ui/tokens.py, ui/tests/test_tokens.py | — |
| 3 | 2 | ui/app.py, ui/serve.py, ui/tests/test_proxy.py | — |
| 4 | 3 | ui/app.py, ui/tokens.py, ui/tests/test_api.py, up.sh | — |
| 5 | 4 (API shape) | ui/static/{index.html,app.js,style.css} | 6 |
| 6 | 4 | README.md, CLAUDE.md, run.sh, ui/vllm_mgr.py | 5 |

Tasks run in order on one branch; 5 and 6 touch disjoint files and may be done in either order.

## Spec points resolved while drafting
- Site 1 of `release()` is a guarded `finally` (covers the 400/503 returns the spec lists there, which are not exceptions). Behaviour equals the spec's intent.
- Tests are split across `ui/tests/test_state.py`, `test_tokens.py`, `test_proxy.py`, `test_api.py` (the spec names only `test_tokens.py`); `make test-ui` discovers all.
- ASGI 2.4 disconnects are emulated the way uvicorn behaves: once the client is gone, `send` raises `OSError`.
- A tz change resets the quota counter in `Store.set_tokens` (see Task 2).
- Not unit-testable here and left to the controller: AC10(a) on a copy of the real `state.json`, AC10(b), AC11, AC12 live, AC9's Playwright half. Unverified, as in the audit: how the real engines treat the injected `include_usage` (the spec's 2026-12-14 measurements).

## Tasks

### Task 1: state.py migration, mutate(), data-dir override; `make test-ui`
Model: standard   Repo: /path/to/rtx5090-vllm   Files: `Makefile`, `ui/state.py`, `ui/tokens.py` (new: `new_token` only), `ui/tests/helpers.py` (new), `ui/tests/test_state.py` (new)
Goal: AC6 (migration, idempotence, fresh install, damaged state raises and writes nothing), F17 (0600 files), `state.mutate` for the spec's "Concurrency"; the `make test-ui` runner every later task uses.
Patch: .delivery/2026-12-14-api-tokens/patches/task-1.patch

Notes:
- `VLLM_UI_DATA_DIR` is read once, at import of `state`. `helpers.py` refuses to run without it, so a stray `python3 -m unittest` can never touch `ui/data/`.
- The target mounts `$(REPO_DIR)ui` read-only, where `REPO_DIR` comes from the Makefile's own path (works with `make -f`). `PYTHONDONTWRITEBYTECODE=1` because the mount is read-only.
- `tokens.new_token()` lands here because the migration needs it; Task 2 grows `tokens.py` around it.
- From this commit until Task 4, `app.py` still reads `api_token` and will not serve: the branch deploys only as a whole.

Step 1: write the failing test (and the runner)
~~~~diff
diff --git a/Makefile b/Makefile
index e6aa96e..16466f5 100644
--- a/Makefile
+++ b/Makefile
@@ -14,7 +14,10 @@
 .DEFAULT_GOAL := up
 .PHONY: help up preflight update run list stop logs test-chat test-all bench \
         download download-all watchdog ui ui-stop ui-logs status validate \
-        build-llamacpp build-basalt build-basalt-pack bench-speed
+        build-llamacpp build-basalt build-basalt-pack bench-speed test-ui
+
+# The repo root, from this Makefile's own path (make -f works from anywhere).
+REPO_DIR := $(dir $(abspath $(lastword $(MAKEFILE_LIST))))
 
 help: ## Show this help
 	@echo "rtx5090-vllm — available targets:"
@@ -77,6 +80,14 @@ bench: ## Context-ceiling sweep → bench-ctx-results.txt (or MODEL=<key>)
 bench-speed: ## Speed sweep: decode / ttft / 16K prefill / 4 at once → bench-speed-results.txt (or MODEL=<key>)
 	./bench-speed.sh $(MODEL)
 
+# A throwaway container: --network none and no docker socket, so no test can
+# reach the model or the live UI; VLLM_UI_DATA_DIR keeps it off ui/data.
+test-ui: ## UI unit tests in a throwaway vllm-ui container (needs the image: make ui)
+	docker run --rm --network none -e UI_PASSWORD=test \
+	  -e VLLM_UI_DATA_DIR=/tmp/vllm-ui-test -e PYTHONDONTWRITEBYTECODE=1 \
+	  -v "$(REPO_DIR)ui:/ui:ro" -w /ui vllm-ui \
+	  python3 -m unittest discover -s tests -v
+
 validate: ## Validate pi.models.json syntax
 	python3 -c "import json;json.load(open('pi.models.json'))" && echo "pi.models.json OK"
 
diff --git a/ui/tests/helpers.py b/ui/tests/helpers.py
new file mode 100644
index 0000000..f1d0cc3
--- /dev/null
+++ b/ui/tests/helpers.py
@@ -0,0 +1,16 @@
+"""Shared test setup. Refuses to run unless VLLM_UI_DATA_DIR points the UI's
+data dir away from the real ui/data (make test-ui sets it)."""
+
+import os
+import shutil
+
+if not os.environ.get("VLLM_UI_DATA_DIR"):
+    raise SystemExit("set VLLM_UI_DATA_DIR (run the tests with `make test-ui`)")
+os.environ.setdefault("UI_PASSWORD", "test")
+
+import state  # noqa: E402  (after the guard)
+
+
+def reset_data_dir() -> None:
+    shutil.rmtree(state.DATA_DIR, ignore_errors=True)
+    state.DATA_DIR.mkdir(parents=True)
diff --git a/ui/tests/test_state.py b/ui/tests/test_state.py
new file mode 100644
index 0000000..9f7ac6e
--- /dev/null
+++ b/ui/tests/test_state.py
@@ -0,0 +1,93 @@
+import json
+import os
+import stat
+import unittest
+
+import helpers
+import state
+
+
+class MigrationTest(unittest.TestCase):
+    """AC6: migration of the single api_token, fresh installs, damaged state."""
+
+    def setUp(self):
+        helpers.reset_data_dir()
+
+    def write(self, obj_or_text):
+        text = obj_or_text if isinstance(obj_or_text, str) else json.dumps(obj_or_text)
+        state.STATE_FILE.write_text(text)
+        os.chmod(state.STATE_FILE, 0o644)
+
+    def test_api_token_becomes_unrestricted_token(self):
+        old = {"api_token": "old-secret", "session_secret": "s", "overrides": {"m": {}},
+               "last_model": "m", "serve_bind": {"host": None, "port": 9}}
+        self.write(old)
+        st = state.load()
+        self.assertNotIn("api_token", st)
+        self.assertEqual(len(st["tokens"]), 1)
+        tok = st["tokens"][0]
+        self.assertEqual((tok["name"], tok["secret"], tok["enabled"], tok["tz"]),
+                         ("default (migrated)", "old-secret", True, "UTC"))
+        for k in ("expires", "windows", "rate_per_min", "max_concurrent", "quota"):
+            self.assertIsNone(tok[k])
+        self.assertTrue(st["upstream_key"])
+        self.assertNotEqual(st["upstream_key"], "old-secret")
+        for k in ("session_secret", "overrides", "last_model", "serve_bind"):
+            self.assertEqual(st[k], old[k])
+        self.assertEqual(json.loads(state.BACKUP_FILE.read_text()), old)
+        for p in (state.STATE_FILE, state.BACKUP_FILE):
+            self.assertEqual(stat.S_IMODE(os.stat(p).st_mode), 0o600)
+
+    def test_second_load_changes_nothing(self):
+        self.write({"api_token": "old-secret", "session_secret": "s"})
+        state.load()
+        before = state.STATE_FILE.read_bytes(), state.BACKUP_FILE.read_bytes()
+        state.load()
+        self.assertEqual((state.STATE_FILE.read_bytes(), state.BACKUP_FILE.read_bytes()), before)
+
+    def test_fresh_install(self):
+        st = state.load()
+        self.assertEqual([t["name"] for t in st["tokens"]], ["default"])
+        self.assertTrue(st["tokens"][0]["secret"].startswith("sk-vl-"))
+        self.assertFalse(state.BACKUP_FILE.exists())
+        before = state.STATE_FILE.read_bytes()
+        state.load()
+        self.assertEqual(state.STATE_FILE.read_bytes(), before)
+
+    def test_stray_api_token_after_migration_is_left_alone(self):
+        self.write({"tokens": [], "api_token": "x"})
+        self.assertEqual(state.load()["api_token"], "x")
+
+    def test_damaged_state_raises_and_is_not_rewritten(self):
+        for bad in ("{", "[]", '{"tokens": {}}'):
+            with self.subTest(bad=bad):
+                self.write(bad)
+                with self.assertRaises(state.StateError):
+                    state.load()
+                self.assertEqual(state.STATE_FILE.read_text(), bad)
+                self.assertFalse(state.BACKUP_FILE.exists())
+
+
+class MutateTest(unittest.TestCase):
+    def setUp(self):
+        helpers.reset_data_dir()
+
+    def test_mutate_saves_and_a_raising_fn_saves_nothing(self):
+        state.mutate(lambda st: st.update(last_model="a"))
+        self.assertEqual(state.load()["last_model"], "a")
+        before = state.STATE_FILE.read_bytes()
+
+        def boom(st):
+            st["last_model"] = "b"
+            raise ValueError
+        with self.assertRaises(ValueError):
+            state.mutate(boom)
+        self.assertEqual(state.STATE_FILE.read_bytes(), before)
+
+    def test_update(self):
+        state.update(serve_bind={"host": None, "port": 1})
+        self.assertEqual(state.load()["serve_bind"], {"host": None, "port": 1})
+
+
+if __name__ == "__main__":
+    unittest.main()
~~~~

Run: `make test-ui` (with `ui/state.py` still at the base commit)
Expected: `FAILED (errors=7)` (`Ran 7 tests`); the old `state.py` has no `StateError`/`mutate`/`VLLM_UI_DATA_DIR`.

Step 2: implement
~~~~diff
diff --git a/ui/state.py b/ui/state.py
index d00d7f2..88d982e 100644
--- a/ui/state.py
+++ b/ui/state.py
@@ -1,16 +1,18 @@
 """Persistent UI state — a single JSON file under ui/data/.
 
 Holds everything that must survive a UI-container restart:
-  api_token       the single bearer token gating the OpenAI proxy (/v1/*)
+  tokens          the API tokens gating the OpenAI proxy (/v1/*); see tokens.py
+  upstream_key    the model container's own API key; only the UI knows it, so
+                  every client goes through the proxy
   session_secret  signs the login session cookies (persisted so sessions
                   survive UI restarts)
   overrides       per-model launch-flag overrides set from the details drawer,
                   e.g. {"gemma4": {"max_model_len": 131072, "extra_args": []}}
   last_model      last key launched from the UI (informational)
+  serve_bind      where the next model launch binds (API access panel)
 
-Writes are atomic (tmp + os.replace) so a crash mid-write never corrupts the
-token. The file lives in the bind-mounted repo (ui/data/ is gitignored), so
-state is owned by the host user and shared across UI container rebuilds.
+Writes are atomic (tmp + os.replace) and 0600, since the file holds secrets.
+VLLM_UI_DATA_DIR moves the data dir (tests point it at a scratch dir).
 """
 
 import json
@@ -19,40 +21,79 @@ import secrets
 import threading
 from pathlib import Path
 
-DATA_DIR = Path(__file__).resolve().parent / "data"
+import tokens
+
+DATA_DIR = Path(os.environ.get("VLLM_UI_DATA_DIR")
+                or Path(__file__).resolve().parent / "data")
 STATE_FILE = DATA_DIR / "state.json"
+BACKUP_FILE = DATA_DIR / "state.json.bak-pre-tokens"
 LAUNCH_LOG = DATA_DIR / "launch.log"
 
 _lock = threading.Lock()
 
 
+class StateError(RuntimeError):
+    """state.json exists but cannot be used; it is never replaced silently."""
+
+
 def _default_state() -> dict:
     return {
-        "api_token": secrets.token_urlsafe(32),
+        "upstream_key": secrets.token_urlsafe(32),
+        "tokens": [],
         "session_secret": secrets.token_urlsafe(32),
         "overrides": {},
         "last_model": None,
     }
 
 
+def _write_private(path: Path, data: bytes, exclusive: bool = False) -> None:
+    flags = os.O_WRONLY | os.O_CREAT | (os.O_EXCL if exclusive else os.O_TRUNC)
+    fd = os.open(path, flags, 0o600)
+    try:
+        os.fchmod(fd, 0o600)          # O_CREAT keeps the mode of a stale file
+        os.write(fd, data)
+    finally:
+        os.close(fd)
+
+
+def _load_locked() -> dict:
+    try:
+        raw = STATE_FILE.read_bytes()
+    except FileNotFoundError:
+        raw = None
+    except OSError as e:
+        raise StateError(f"{STATE_FILE}: unreadable ({e}); fix or move it away") from e
+    state = {}
+    if raw is not None:
+        try:
+            state = json.loads(raw)
+        except (json.JSONDecodeError, UnicodeDecodeError) as e:
+            raise StateError(f"{STATE_FILE}: not valid JSON ({e}); fix or move it away") from e
+        if not isinstance(state, dict):
+            raise StateError(f"{STATE_FILE}: not a JSON object; fix or move it away")
+    changed = False
+    if "tokens" not in state:
+        # One-time migration from the single api_token (see the API tokens spec).
+        if raw is not None and not BACKUP_FILE.exists():
+            _write_private(BACKUP_FILE, raw, exclusive=True)
+        old = state.pop("api_token", None)
+        state["tokens"] = [tokens.new_token("default (migrated)", secret=old) if old
+                           else tokens.new_token("default")]
+        changed = True
+    if not isinstance(state["tokens"], list):
+        raise StateError(f"{STATE_FILE}: 'tokens' is not a list; fix or move it away")
+    for k, v in _default_state().items():
+        if k not in state:
+            state[k] = v
+            changed = True
+    if changed:
+        _save_locked(state)
+    return state
+
+
 def load() -> dict:
     with _lock:
-        if STATE_FILE.exists():
-            try:
-                state = json.loads(STATE_FILE.read_text())
-            except (json.JSONDecodeError, OSError):
-                state = {}
-        else:
-            state = {}
-        # Fill any missing keys (first boot, or schema growth).
-        changed = False
-        for k, v in _default_state().items():
-            if k not in state:
-                state[k] = v
-                changed = True
-        if changed:
-            _save_locked(state)
-        return state
+        return _load_locked()
 
 
 def save(state: dict) -> None:
@@ -63,19 +104,20 @@ def save(state: dict) -> None:
 def _save_locked(state: dict) -> None:
     DATA_DIR.mkdir(parents=True, exist_ok=True)
     tmp = STATE_FILE.with_suffix(".json.tmp")
-    tmp.write_text(json.dumps(state, indent=2) + "\n")
+    _write_private(tmp, (json.dumps(state, indent=2) + "\n").encode())
     os.replace(tmp, STATE_FILE)
 
 
-def update(**kwargs) -> dict:
-    """Read-modify-write helper: load, apply kwargs, save, return new state."""
-    state = load()
-    state.update(kwargs)
-    save(state)
-    return state
+def mutate(fn) -> dict:
+    """Read-modify-write under one lock acquisition. fn edits the state in place;
+    if it raises, nothing is saved. Returns the saved state."""
+    with _lock:
+        state = _load_locked()
+        fn(state)
+        _save_locked(state)
+        return state
 
 
-def renew_token() -> str:
-    token = secrets.token_urlsafe(32)
-    update(api_token=token)
-    return token
+def update(**kwargs) -> dict:
+    """Set top-level keys and save; returns the new state."""
+    return mutate(lambda st: st.update(kwargs))
diff --git a/ui/tokens.py b/ui/tokens.py
new file mode 100644
index 0000000..72d8fa5
--- /dev/null
+++ b/ui/tokens.py
@@ -0,0 +1,28 @@
+"""API tokens for the /v1 proxy: the token model, validation, the access
+decision, limiters and usage accounting. Pure logic with no FastAPI imports,
+so unittest drives it directly; app.py wires it into the proxy. The design is
+docs/specs/2026-12-14-api-tokens-design.md.
+"""
+
+import secrets
+import time
+
+
+def new_token(name: str, secret: str | None = None, **fields) -> dict:
+    """An unrestricted token; fields (already validated) override the defaults."""
+    tok = {
+        "id": "tok_" + secrets.token_hex(4),
+        "name": name,
+        "secret": secret or "sk-vl-" + secrets.token_urlsafe(32),
+        "created": int(time.time()),
+        "enabled": True,
+        "expires": None,
+        "tz": "UTC",
+        "windows": None,
+        "rate_per_min": None,
+        "max_concurrent": None,
+        "quota": None,
+        "note": "",
+    }
+    tok.update(fields)
+    return tok
~~~~

Run: `make test-ui`
Expected (trimmed):
~~~~
test_api_token_becomes_unrestricted_token (test_state.MigrationTest...) ... ok
test_damaged_state_raises_and_is_not_rewritten (test_state.MigrationTest...) ... ok
test_fresh_install (test_state.MigrationTest...) ... ok
test_second_load_changes_nothing (test_state.MigrationTest...) ... ok
test_stray_api_token_after_migration_is_left_alone (test_state.MigrationTest...) ... ok
test_mutate_saves_and_a_raising_fn_saves_nothing (test_state.MutateTest...) ... ok
test_update (test_state.MutateTest...) ... ok
Ran 7 tests in 0.002s
OK
~~~~
Also: `make help | grep test-ui` lists the target.

Step 3: commit
~~~~bash
git add ui/tokens.py ui/tests/helpers.py ui/tests/test_state.py
git -c user.name=Pau -c user.email=pau@dabax.net commit \
  -m "feat(ui): migrate state.json to named API tokens and an upstream key" \
  -m "state.load() turns the single api_token into an unrestricted token, adds the
model's internal upstream_key, refuses to replace a damaged state.json and
writes the file 0600. mutate() does read-modify-write under one lock.
make test-ui runs the UI unit tests in a throwaway container." \
  -- Makefile ui/state.py ui/tokens.py ui/tests/helpers.py ui/tests/test_state.py
~~~~

Interfaces this task provides: `state.DATA_DIR`, `state.STATE_FILE`, `state.BACKUP_FILE`, `state.StateError`, `state.load() -> dict` (raises `StateError`), `state.mutate(fn) -> dict`, `state.update(**kw)`, `tokens.new_token(name, secret=None, **fields) -> dict`, `helpers.reset_data_dir()`.

### Task 2: `ui/tokens.py` token store: validation, windows, access decision, limiters, usage, request log, usage meters
Model: strong   Repo: /path/to/rtx5090-vllm   Files: `ui/tokens.py`, `ui/tests/test_tokens.py` (new)
Goal: AC1, AC2, AC3, AC5, AC7 (store side), AC13 (store side), AC14, AC15, AC16; the SSE/JSON parsing rules of "Usage capture" as pure, testable code.
Patch: .delivery/2026-12-14-api-tokens/patches/task-2.patch

Design decisions the spec leaves open (all recorded in code comments or here):
- `Ticket.status` defaults to 499: a request the client left before any response counts under `errors`, so `ok + errors = requests` holds.
- Usage that is present but invalid (negative, float, bool) voids the whole usage object (floor estimate applies); a missing side is 0; both sides absent = unusable.
- A changed `tz` or `quota.period` resets the quota counter in `Store.set_tokens` (comparing old and new token), because the period key string alone does not change when only the zone changes on the same date.
- Quota period with no quota set counts per day, so enabling a daily quota mid-day starts from today's usage.
- `release()` charges from `ticket.meter` (set by the proxy in Task 3) when present: usage if the meter saw one, else the floor estimate (`body_bytes // 4`, `meter.events`) for a 2xx completion call.

Step 1: write the failing test
~~~~diff
diff --git a/ui/tests/test_tokens.py b/ui/tests/test_tokens.py
new file mode 100644
index 0000000..0446a68
--- /dev/null
+++ b/ui/tests/test_tokens.py
@@ -0,0 +1,371 @@
+import json
+import unittest
+from datetime import datetime
+from zoneinfo import ZoneInfo
+
+import helpers
+import state
+import tokens
+
+MAD = ZoneInfo("Europe/Madrid")
+
+
+def at(*args, tz=MAD) -> float:
+    return datetime(*args, tzinfo=tz).timestamp()
+
+
+class Clock:
+    def __init__(self, t: float):
+        self.t = t
+
+    def __call__(self) -> float:
+        return self.t
+
+
+def make_store(toks, t=None):
+    helpers.reset_data_dir()
+    clock = Clock(t if t is not None else at(2026, 12, 15, 12, 0))
+    return tokens.Store(toks, state.DATA_DIR / "usage.json", clock=clock), clock
+
+
+def tok(**fields):
+    return tokens.new_token("t", secret="sk-" + fields.pop("sec", "a"), **fields)
+
+
+def use(store, secret, prompt=0, completion=0, status=200):
+    ticket, denial = store.begin(secret, "POST", "/v1/chat/completions", "192.0.2.1", "ua")
+    if ticket:
+        ticket.status, ticket.prompt, ticket.completion = status, prompt, completion
+        ticket.release()
+    return denial
+
+
+class WindowTest(unittest.TestCase):
+    """AC1."""
+
+    def check(self, windows, cases):
+        for when, expected in cases:
+            with self.subTest(when=when):
+                self.assertEqual(tokens.window_matches(windows, at(*when), MAD), expected)
+
+    def test_weekends(self):
+        self.check([{"days": [5, 6], "start": "00:00", "end": "24:00"}], [
+            ((2026, 12, 19, 0, 0), True), ((2026, 12, 20, 23, 59), True),
+            ((2026, 12, 21, 0, 0), False)])
+
+    def test_weekday_evenings(self):
+        self.check([{"days": [0, 1, 2, 3, 4], "start": "18:00", "end": "21:00"}], [
+            ((2026, 12, 15, 17, 59), False), ((2026, 12, 15, 18, 0), True),
+            ((2026, 12, 15, 20, 59), True), ((2026, 12, 15, 21, 0), False)])
+
+    def test_overnight_belongs_to_its_start_day(self):
+        self.check([{"days": [4], "start": "22:00", "end": "02:00"}], [
+            ((2026, 12, 18, 21, 59), False), ((2026, 12, 18, 22, 0), True),
+            ((2026, 12, 19, 1, 59), True), ((2026, 12, 19, 2, 0), False),
+            ((2026, 12, 19, 22, 30), False)])
+
+    def test_dst_spring_forward(self):
+        self.check([{"days": [6], "start": "01:00", "end": "04:00"}], [
+            ((2027, 3, 28, 0, 59), False), ((2027, 3, 28, 1, 59), True),
+            ((2027, 3, 28, 3, 0), True), ((2027, 3, 28, 3, 59), True),
+            ((2027, 3, 28, 4, 0), False)])
+        self.assertEqual(at(2027, 3, 28, 3, 0) - at(2027, 3, 28, 1, 59), 60)
+
+
+ALL_FAIL = dict(enabled=False, expires=0, tz="Europe/Madrid",
+                windows=[{"days": [5, 6], "start": "00:00", "end": "24:00"}],
+                quota={"period": "day", "tokens": 10}, rate_per_min=1, max_concurrent=1)
+
+
+class AccessTest(unittest.TestCase):
+    """AC2, AC3, AC5, AC15, AC16."""
+
+    def test_unknown_and_oversized_bearer(self):
+        store, _ = make_store([tok()])
+        for bearer in (None, "", "sk-b", "sk-a" + "x" * 300):
+            _, d = store.begin(bearer, "GET", "/v1/models", "ip", "")
+            self.assertEqual((d.status, d.code), (401, "invalid_api_key"))
+        self.assertIsNone(store.begin("sk-a", "GET", "/v1/models", "ip", "")[1])
+
+    def test_each_check_alone(self):
+        cases = [
+            (dict(enabled=False), 403, "token_disabled"),
+            (dict(expires=1), 403, "token_expired"),
+            (dict(tz="Europe/Madrid", windows=ALL_FAIL["windows"]), 403, "outside_allowed_hours"),
+        ]
+        for fields, status, code in cases:
+            with self.subTest(code=code):
+                store, _ = make_store([tok(**fields)])
+                d = use(store, "sk-a")
+                self.assertEqual((d.status, d.code), (status, code))
+                self.assertEqual(store.usage[store.lookup("sk-a")["id"]]["denied"], {code: 1})
+
+    def test_quota_rate_and_concurrency_alone(self):
+        store, _ = make_store([tok(quota={"period": "day", "tokens": 10})])
+        self.assertIsNone(use(store, "sk-a", 6, 4))
+        self.assertEqual(use(store, "sk-a").code, "quota_exceeded")
+        store, _ = make_store([tok(rate_per_min=1)])
+        self.assertIsNone(use(store, "sk-a"))
+        self.assertEqual(use(store, "sk-a").code, "rate_limited")
+        store, _ = make_store([tok(max_concurrent=1)])
+        held, _ = store.begin("sk-a", "POST", "/v1/x", "ip", "")
+        d = use(store, "sk-a")
+        self.assertEqual((d.status, d.code, d.retry_after), (429, "too_many_concurrent", 1))
+        held.release()
+        self.assertIsNone(use(store, "sk-a"))
+
+    def test_order_of_the_table(self):
+        store, clock = make_store([tok(**ALL_FAIL)], t=at(2026, 12, 15, 12, 0))
+        t = store.tokens[next(iter(store.tokens))]
+        store.usage[t["id"]] = tokens._new_usage()
+        store.usage[t["id"]]["period"] = {"key": "2026-12-15", "tokens": 10}
+        expected = ["token_disabled", "token_expired", "outside_allowed_hours",
+                    "quota_exceeded"]
+        for code, lift in zip(expected, ("enabled", "expires", "windows", "quota")):
+            self.assertEqual(use(store, "sk-a").code, code)
+            t[lift] = True if lift == "enabled" else None
+        # rate_per_min=1 and max_concurrent=1 remain: the first request is held
+        held, d = store.begin("sk-a", "POST", "/v1/x", "ip", "")
+        self.assertIsNone(d)
+        self.assertEqual(use(store, "sk-a").code, "rate_limited")
+        t["rate_per_min"] = None
+        self.assertEqual(use(store, "sk-a").code, "too_many_concurrent")
+        held.release()
+
+    def test_status_follows_the_table(self):
+        store, _ = make_store([tok(**ALL_FAIL)])
+        t = next(iter(store.tokens.values()))
+        self.assertEqual(store.status(t), "disabled")
+        t.update(enabled=True)
+        self.assertEqual(store.status(t), "expired")
+        t.update(expires=None)
+        self.assertEqual(store.status(t), "outside_hours")
+        t.update(windows=None, quota=None)
+        self.assertEqual(store.status(t), "active")
+
+    def test_rate_limit_window(self):
+        store, clock = make_store([tok(rate_per_min=3)])
+        for i in range(3):
+            self.assertIsNone(use(store, "sk-a"))
+            clock.t += 10
+        d = use(store, "sk-a")
+        self.assertEqual(d.code, "rate_limited")
+        self.assertTrue(0 < d.retry_after <= 60, d.retry_after)
+        self.assertEqual(d.retry_after, 30)
+        clock.t += 30
+        self.assertIsNone(use(store, "sk-a"))
+
+    def test_quota_resets_in_the_token_zone(self):
+        # 23:50 Madrid is 22:50 UTC; 00:10 Madrid the next day is still the same UTC day.
+        store, clock = make_store([tok(tz="Europe/Madrid", quota={"period": "day", "tokens": 100})],
+                                  t=at(2026, 12, 15, 23, 50))
+        self.assertIsNone(use(store, "sk-a", 90, 9))
+        self.assertIsNone(use(store, "sk-a"))             # 99 < 100
+        self.assertIsNone(use(store, "sk-a", 1, 0))        # now exactly 100
+        d = use(store, "sk-a")
+        self.assertEqual(d.code, "quota_exceeded")
+        self.assertEqual(d.retry_after, 600)               # to local midnight
+        clock.t = at(2026, 12, 16, 0, 10)
+        self.assertIsNone(use(store, "sk-a"))
+
+    def test_month_quota_retry_after(self):
+        store, clock = make_store([tok(tz="Europe/Madrid", quota={"period": "month", "tokens": 1})],
+                                  t=at(2026, 12, 31, 23, 0))
+        use(store, "sk-a", 1)
+        d = use(store, "sk-a")
+        self.assertEqual(d.retry_after, int(at(2027, 1, 1, 0, 0) - clock.t))
+
+    def test_expiry_boundary(self):
+        store, clock = make_store([tok(expires=2000000000)], t=2000000000 - 1)
+        self.assertIsNone(use(store, "sk-a"))
+        clock.t += 1
+        self.assertEqual(use(store, "sk-a").code, "token_expired")
+
+    def test_broken_zone(self):
+        store, _ = make_store([tok(tz="Nowhere/Gone", windows=ALL_FAIL["windows"],
+                                   quota={"period": "day", "tokens": 5})])
+        self.assertEqual(use(store, "sk-a").code, "outside_allowed_hours")
+        t = next(iter(store.tokens.values()))
+        self.assertTrue(store.summary(t)["tz_error"])
+        t["windows"] = None
+        self.assertIsNone(use(store, "sk-a", 1))          # quota period falls back to UTC
+
+
+class ValidationTest(unittest.TestCase):
+    """AC7 (store side; the API's 422 is in test_api)."""
+
+    def bad(self, body, field, partial=False):
+        with self.assertRaises(tokens.Invalid) as cm:
+            tokens.validate(body, partial)
+        self.assertTrue(cm.exception.field.startswith(field), cm.exception.field)
+
+    def test_rejections(self):
+        w = {"days": [1], "start": "10:00", "end": "11:00"}
+        self.bad({"name": "a", "tz": "Mars/Base"}, "tz")
+        self.bad({"name": "a", "tz": "localtime"}, "tz")
+        self.bad({"name": "a", "windows": [{**w, "start": "25:00"}]}, "windows[0].start")
+        self.bad({"name": "a", "windows": [{**w, "end": "00:00"}]}, "windows[0].end")
+        self.bad({"name": "a", "windows": [{**w, "days": []}]}, "windows[0].days")
+        self.bad({"name": "a", "windows": [{**w, "end": "10:00"}]}, "windows[0].end")
+        self.bad({"name": "a", "windows": [w] * 17}, "windows")
+        self.bad({"name": "a", "colour": "red"}, "colour")
+        self.bad({"name": "a", "rate_per_min": -1}, "rate_per_min")
+        self.bad({"name": "a", "rate_per_min": True}, "rate_per_min")
+        self.bad({"name": "a", "max_concurrent": 1.0}, "max_concurrent")
+        self.bad({"name": "a", "enabled": 1}, "enabled")
+        self.bad({"name": "a", "expires": 4102444801}, "expires")
+        self.bad({"name": "a", "quota": {"period": "week", "tokens": 5}}, "quota.period")
+        self.bad({"name": "  "}, "name")
+        self.bad({"name": "a\x1bb"}, "name")
+        self.bad({"name": "x" * 65}, "name")
+        self.bad({"name": "a", "note": "x" * 501}, "note")
+        self.bad({}, "name")
+        self.bad({"secret": "x"}, "secret", partial=True)
+        self.bad({"id": "x"}, "id", partial=True)
+
+    def test_accepts(self):
+        v = tokens.validate({"name": "  pi laptop ", "tz": "Europe/Madrid", "expires": 0,
+                             "windows": [{"days": [6, 5, 5], "start": "22:00", "end": "24:00"}],
+                             "quota": {"period": "month", "tokens": 10**12}}, False)
+        self.assertEqual(v["name"], "pi laptop")
+        self.assertEqual(v["windows"][0]["days"], [5, 6])
+        self.assertEqual(tokens.validate({"note": ""}, True), {"note": ""})
+        self.assertIn("UTC", tokens.TIMEZONES)
+        self.assertNotIn("localtime", tokens.TIMEZONES)
+
+
+class UsageTest(unittest.TestCase):
+    """AC13 (store side) and AC14."""
+
+    def test_flush_timing_and_rebuild(self):
+        store, clock = make_store([tok(tz="Europe/Madrid", quota={"period": "day", "tokens": 50})])
+        path = store.usage_path
+        t0 = clock.t
+        self.assertFalse(store.maybe_flush())
+        use(store, "sk-a", 3, 4)
+        clock.t = t0 + 29
+        self.assertFalse(store.maybe_flush())
+        clock.t = t0 + 30
+        self.assertTrue(store.maybe_flush())
+        on_disk = path.read_bytes()
+        clock.t += 300
+        self.assertFalse(store.maybe_flush())             # unchanged: not rewritten
+        self.assertEqual(path.read_bytes(), on_disk)
+        tid = next(iter(store.tokens))
+        again = tokens.Store(list(store.tokens.values()), path, clock=clock)
+        self.assertEqual(again.summary(store.tokens[tid])["usage"],
+                         store.summary(store.tokens[tid])["usage"])
+        self.assertEqual(again.summary(store.tokens[tid])["quota_used"], 7)
+
+    def test_old_buckets_pruned_on_write(self):
+        store, clock = make_store([tok()])
+        use(store, "sk-a", 1, 1)
+        clock.t += 31 * 24 * 3600 + 3600
+        use(store, "sk-a", 1, 1)
+        store.flush()
+        tid = next(iter(store.tokens))
+        self.assertEqual(len(json.loads(store.usage_path.read_text())[tid]["hours"]), 1)
+        self.assertEqual(store.usage[tid]["requests"], 2)
+
+    def test_deleted_token_usage_not_recreated(self):
+        store, _ = make_store([tok()])
+        ticket, _ = store.begin("sk-a", "POST", "/v1/x", "ip", "")
+        store.set_tokens([])
+        ticket.prompt = 5
+        ticket.release()
+        self.assertEqual(store.usage, {})
+        self.assertEqual(store.inflight, {})
+        self.assertEqual(len(store.requests()), 1)
+
+    def test_rotation_keeps_usage(self):
+        store, _ = make_store([tok()])
+        use(store, "sk-a", 2, 3)
+        rotated = dict(next(iter(store.tokens.values())), secret="sk-b")
+        store.set_tokens([rotated])
+        self.assertIsNone(store.lookup("sk-a"))
+        self.assertEqual(store.summary(rotated)["usage"]["prompt_tokens"], 2)
+
+    def test_tz_or_period_change_resets_quota_counter(self):
+        store, _ = make_store([tok(quota={"period": "day", "tokens": 50})])
+        use(store, "sk-a", 5)
+        t = next(iter(store.tokens.values()))
+        store.set_tokens([dict(t, quota={"period": "day", "tokens": 60})])
+        self.assertEqual(store.summary(t)["quota_used"], 5)
+        store.set_tokens([dict(t, tz="Europe/Madrid")])
+        self.assertEqual(store.summary(store.tokens[t["id"]])["quota_used"], 0)
+
+    def test_corrupt_usage_file_is_set_aside(self):
+        helpers.reset_data_dir()
+        (state.DATA_DIR / "usage.json").write_text("{")
+        store = tokens.Store([tok()], state.DATA_DIR / "usage.json")
+        self.assertEqual(store.usage, {})
+        self.assertTrue((state.DATA_DIR / "usage.json.corrupt").exists())
+
+    def test_buckets_and_log(self):
+        store, clock = make_store([tok(), tok(sec="b")])
+        use(store, "sk-a", 1, 2)
+        clock.t += 3600
+        use(store, "sk-b", 10, 20)
+        clock.t += 1
+        store.begin("sk-zzz", "GET", "/v1/" + "p" * 300, "ip", "")
+        b = store.buckets(24)
+        self.assertEqual(len(b), 24)
+        self.assertEqual([x[1:] for x in b[-2:]], [[1, 1, 2], [1, 10, 20]])
+        tid_a = store.lookup("sk-a")["id"]
+        self.assertEqual(sum(x[1] for x in store.buckets(24, tid_a)), 1)
+        log = store.requests()
+        self.assertEqual(log[0]["token_id"], None)
+        self.assertEqual(len(log[0]["path"]), 200)
+        self.assertEqual([r["token_id"] for r in store.requests(tid_a)], [tid_a])
+
+
+class MeterTest(unittest.TestCase):
+    def run_sse(self, chunks, drop):
+        m = tokens.SSEMeter(drop)
+        out = [e for c in chunks for e in m.feed(c)]
+        tail = m.close()
+        return m, out + ([tail] if tail else [])
+
+    def test_lf_and_crlf_events_and_drop(self):
+        ev = [b'data: {"choices":[{"delta":{"content":"a"}}]}', b"data: {\"choices\":[],\"usage\":"
+              b"{\"prompt_tokens\":7,\"completion_tokens\":2}}", b"data: [DONE]"]
+        for sep in (b"\n\n", b"\r\n\r\n", b"\r\r"):
+            stream = sep.join(ev) + sep
+            chunks = [stream[i:i + 5] for i in range(0, len(stream), 5)]
+            m, out = self.run_sse(chunks, drop=True)
+            self.assertEqual(out, [ev[0] + sep, ev[2] + sep])
+            self.assertEqual(m.usage, (7, 2))
+            m, out = self.run_sse(chunks, drop=False)
+            self.assertEqual(b"".join(out), stream)
+
+    def test_responses_api_usage(self):
+        ev = b'event: response.completed\ndata: {"type":"response.completed","response":' \
+             b'{"usage":{"input_tokens":3,"output_tokens":4}}}\n\n'
+        m, out = self.run_sse([ev], drop=False)
+        self.assertEqual((m.usage, out), ((3, 4), [ev]))
+
+    def test_oversized_event_goes_raw(self):
+        big = b"data: " + b"x" * (2 << 20)
+        m, out = self.run_sse([big[i:i + 65536] for i in range(0, len(big), 65536)] + [b"\n\n"], True)
+        self.assertEqual(b"".join(out), big + b"\n\n")
+        self.assertTrue(m.raw)
+        self.assertIsNone(m.usage)
+
+    def test_bad_usage_values_are_missing(self):
+        for u in ({"prompt_tokens": -1}, {"prompt_tokens": 1.5}, {"prompt_tokens": True}, {}, None):
+            self.assertIsNone(tokens.norm_usage(u))
+        self.assertEqual(tokens.norm_usage({"completion_tokens": 4}), (0, 4))
+
+    def test_json_meter(self):
+        m = tokens.JSONMeter()
+        m.feed(b'{"usage": {"prompt_tokens": 5, "completion_tokens": 6}}')
+        self.assertEqual(m.usage, (5, 6))
+        m = tokens.JSONMeter()
+        body = b'{"x":"' + b"y" * (9 << 20) + b'","usage":{"prompt_tokens":1,"completion_tokens":2}}'
+        for i in range(0, len(body), 1 << 20):
+            m.feed(body[i:i + (1 << 20)])
+        self.assertEqual(m.usage, (1, 2))
+
+
+if __name__ == "__main__":
+    unittest.main()
~~~~

Run: `make test-ui` (with Task 1's `tokens.py`)
Expected: `Ran 35 tests` / `FAILED (errors=43)`, e.g. `AttributeError: module 'tokens' has no attribute 'Store'`.

Step 2: implement
~~~~diff
diff --git a/ui/tokens.py b/ui/tokens.py
index 72d8fa5..1878947 100644
--- a/ui/tokens.py
+++ b/ui/tokens.py
@@ -4,8 +4,31 @@ so unittest drives it directly; app.py wires it into the proxy. The design is
 docs/specs/2026-12-14-api-tokens-design.md.
 """
 
+import hmac
+import json
+import math
+import os
+import re
 import secrets
 import time
+from collections import deque
+from datetime import datetime, timedelta
+from pathlib import Path
+from zoneinfo import ZoneInfo, available_timezones
+
+MAX_TOKENS = 200
+MAX_BEARER = 256
+USAGE_KEEP_S = 31 * 24 * 3600
+FLUSH_EVERY_S = 30
+LOG_KNOWN, LOG_UNKNOWN = 1000, 100
+
+TIMEZONES = sorted(z for z in available_timezones()
+                   if ("/" in z or z == "UTC") and z not in ("localtime", "Factory"))
+_TZ_SET = set(TIMEZONES)
+DAY_NAMES = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
+_HHMM = re.compile(r"([01]\d|2[0-4]):([0-5]\d)")
+FIELDS = ("name", "note", "enabled", "expires", "tz", "windows",
+          "rate_per_min", "max_concurrent", "quota")
 
 
 def new_token(name: str, secret: str | None = None, **fields) -> dict:
@@ -26,3 +49,556 @@ def new_token(name: str, secret: str | None = None, **fields) -> dict:
     }
     tok.update(fields)
     return tok
+
+
+# ─── validation ─────────────────────────────────────────────────────────────
+
+class Invalid(ValueError):
+    def __init__(self, field: str, msg: str):
+        super().__init__(f"{field}: {msg}")
+        self.field = field
+
+
+def _int(field, v, lo, hi, nullable=True):
+    if v is None and nullable:
+        return None
+    if type(v) is not int or not lo <= v <= hi:      # bool is not an int here
+        raise Invalid(field, f"must be an integer from {lo} to {hi}"
+                             + (" or null" if nullable else ""))
+    return v
+
+
+def _minutes(field, v, lo, hi) -> int:
+    m = _HHMM.fullmatch(v) if isinstance(v, str) else None
+    mins = int(m.group(1)) * 60 + int(m.group(2)) if m else -1
+    if not lo <= mins <= hi:
+        raise Invalid(field, "must be HH:MM, from "
+                             f"{lo // 60:02d}:{lo % 60:02d} to {hi // 60:02d}:{hi % 60:02d}")
+    return mins
+
+
+def _window(i, w) -> dict:
+    f = f"windows[{i}]"
+    if not isinstance(w, dict) or set(w) != {"days", "start", "end"}:
+        raise Invalid(f, "must be an object with exactly days, start and end")
+    days = w["days"]
+    if (not isinstance(days, list) or not days
+            or any(type(d) is not int or not 0 <= d <= 6 for d in days)):
+        raise Invalid(f + ".days", "must be a non-empty list of weekdays 0 (Mon) to 6 (Sun)")
+    s = _minutes(f + ".start", w["start"], 0, 23 * 60 + 59)
+    e = _minutes(f + ".end", w["end"], 1, 24 * 60)
+    if s == e:
+        raise Invalid(f + ".end", "must differ from start")
+    return {"days": sorted(set(days)), "start": w["start"], "end": w["end"]}
+
+
+def validate(body, partial: bool) -> dict:
+    """Checked token fields from an API body; raises Invalid naming the field.
+    partial=True is a PATCH: only the keys present are returned."""
+    if not isinstance(body, dict):
+        raise Invalid("body", "must be a JSON object")
+    for k in body:
+        if k not in FIELDS:
+            raise Invalid(k, "unknown field")
+    if not partial and "name" not in body:
+        raise Invalid("name", "is required")
+    out = {}
+    for k, v in body.items():
+        if k == "name":
+            v = v.strip() if isinstance(v, str) else None
+            if not v or len(v) > 64 or any(ord(c) < 32 or ord(c) == 127 for c in v):
+                raise Invalid(k, "must be 1-64 characters with no control characters")
+        elif k == "note":
+            if not isinstance(v, str) or len(v) > 500:
+                raise Invalid(k, "must be a string of at most 500 characters")
+        elif k == "enabled":
+            if type(v) is not bool:
+                raise Invalid(k, "must be true or false")
+        elif k == "expires":
+            v = _int(k, v, 0, 4102444800)
+        elif k == "tz":
+            if v not in _TZ_SET:
+                raise Invalid(k, "must be an IANA timezone name such as Europe/Madrid")
+        elif k == "windows":
+            if v is not None:
+                if not isinstance(v, list) or len(v) > 16:
+                    raise Invalid(k, "must be null or a list of at most 16 windows")
+                v = [_window(i, w) for i, w in enumerate(v)]
+        elif k == "rate_per_min":
+            v = _int(k, v, 1, 10000)
+        elif k == "max_concurrent":
+            v = _int(k, v, 1, 64)
+        elif k == "quota":
+            if v is not None:
+                if not isinstance(v, dict) or set(v) != {"period", "tokens"}:
+                    raise Invalid(k, "must be null or {period, tokens}")
+                if v["period"] not in ("day", "month"):
+                    raise Invalid("quota.period", "must be day or month")
+                v = {"period": v["period"],
+                     "tokens": _int("quota.tokens", v["tokens"], 1, 10**12, nullable=False)}
+        out[k] = v
+    return out
+
+
+# ─── time: zones, windows, quota periods ────────────────────────────────────
+
+def zone(tok: dict):
+    """The token's zone, or None when the stored name no longer loads."""
+    try:
+        return ZoneInfo(tok.get("tz") or "UTC")
+    except (KeyError, ValueError, OSError):       # ZoneInfoNotFoundError is a KeyError
+        return None
+
+
+def _hhmm(s: str) -> int:
+    h, m = s.split(":")
+    return int(h) * 60 + int(m)
+
+
+def window_matches(windows, now: float, tz) -> bool:
+    """True when any window covers now. An overnight window (end < start)
+    belongs to the day it starts on."""
+    if not windows:
+        return True
+    local = datetime.fromtimestamp(now, tz)
+    wd, mins = local.weekday(), local.hour * 60 + local.minute
+    for w in windows:
+        s, e = _hhmm(w["start"]), _hhmm(w["end"])
+        if s < e:
+            if wd in w["days"] and s <= mins < e:
+                return True
+        elif (wd in w["days"] and mins >= s) or ((wd - 1) % 7 in w["days"] and mins < e):
+            return True
+    return False
+
+
+def _period_bounds(tok: dict, now: float) -> tuple[str, float]:
+    """(period key, epoch at which the next period starts) in the token's zone;
+    UTC when the zone does not load. No quota counts per day."""
+    tz = zone(tok) or ZoneInfo("UTC")
+    local = datetime.fromtimestamp(now, tz)
+    if (tok.get("quota") or {}).get("period") == "month":
+        y, m = (local.year + 1, 1) if local.month == 12 else (local.year, local.month + 1)
+        return local.strftime("%Y-%m"), datetime(y, m, 1, tzinfo=tz).timestamp()
+    nxt = local.date() + timedelta(days=1)
+    return (local.strftime("%Y-%m-%d"),
+            datetime(nxt.year, nxt.month, nxt.day, tzinfo=tz).timestamp())
+
+
+def describe_windows(tok: dict) -> str:
+    wins = tok.get("windows") or []
+    parts = []
+    for w in wins:
+        d = w["days"]
+        if d == list(range(d[0], d[-1] + 1)) and len(d) > 2:
+            days = f"{DAY_NAMES[d[0]]}–{DAY_NAMES[d[-1]]}"
+        else:
+            days = ",".join(DAY_NAMES[i] for i in d)
+        parts.append(f"{days} {w['start']}–{w['end']}")
+    return "; ".join(parts) + f" {tok.get('tz') or 'UTC'}"
+
+
+# ─── usage parsing (pure helpers used by the proxy) ─────────────────────────
+
+def norm_usage(u) -> tuple[int, int] | None:
+    """(prompt, completion) from an OpenAI or Responses usage object; None when
+    unusable. A missing side is 0; a value that is not a non-negative int voids it."""
+    if not isinstance(u, dict):
+        return None
+    out = []
+    for keys in (("prompt_tokens", "input_tokens"), ("completion_tokens", "output_tokens")):
+        k = next((k for k in keys if k in u), None)
+        v = u[k] if k else 0
+        if type(v) is not int or v < 0:
+            return None
+        out.append(v)
+    if not any(k in u for k in ("prompt_tokens", "input_tokens",
+                                "completion_tokens", "output_tokens")):
+        return None
+    return out[0], out[1]
+
+
+_BOUNDARY = re.compile(rb"\r\n\r\n|\n\n|\r\r")
+_LINE = re.compile(rb"\r\n|\r|\n")
+SSE_MAX_EVENT = 1 << 20
+
+
+class SSEMeter:
+    """Forwards an SSE stream one whole event at a time, unchanged, keeping the
+    last usable usage and dropping the injected usage-only chunk (drop=True).
+    Never raises: on a surprise it goes raw, and the floor estimate applies."""
+
+    def __init__(self, drop: bool):
+        self.drop = drop
+        self.buf = b""
+        self.raw = False
+        self.events = 0
+        self.usage = None
+
+    def feed(self, chunk: bytes) -> list[bytes]:
+        if self.raw:
+            return [chunk]
+        try:
+            self.buf += chunk
+            out = []
+            while True:
+                m = _BOUNDARY.search(self.buf)
+                if not m:
+                    break
+                body, event = self.buf[:m.start()], self.buf[:m.end()]
+                self.buf = self.buf[m.end():]
+                if self._keep(body):
+                    out.append(event)
+            if len(self.buf) > SSE_MAX_EVENT:
+                out.append(self._give_up())
+            return out
+        except Exception:
+            rest = self._give_up()
+            return [rest] if rest else []
+
+    def _give_up(self) -> bytes:
+        # Raw from here on; the request is charged the floor estimate.
+        rest, self.buf, self.raw, self.usage = self.buf, b"", True, None
+        return rest
+
+    def close(self) -> bytes:
+        rest, self.buf = self.buf, b""
+        return rest
+
+    def _keep(self, event: bytes) -> bool:
+        data = [ln[5:].removeprefix(b" ") for ln in _LINE.split(event) if ln.startswith(b"data:")]
+        if not data:
+            return True
+        try:
+            obj = json.loads(b"\n".join(data))
+        except (ValueError, UnicodeDecodeError):
+            obj = None
+        if isinstance(obj, dict):
+            u = obj.get("usage")
+            if obj.get("type") == "response.completed" and isinstance(obj.get("response"), dict):
+                u = obj["response"].get("usage")
+            n = norm_usage(u)
+            if n:
+                self.usage = n
+            if self.drop and obj.get("choices") == [] and obj.get("usage") is not None:
+                return False
+        self.events += 1
+        return True
+
+
+JSON_HEAD, JSON_TAIL = 8 << 20, 64 << 10
+_USAGE_KEY = re.compile(rb'"usage"\s*:\s*\{')
+
+
+class JSONMeter:
+    """Keeps the first 8 MiB and the last 64 KiB of a JSON response body."""
+    events = 0
+
+    def __init__(self):
+        self.head = bytearray()
+        self.tail = b""
+        self.size = 0
+
+    def feed(self, chunk: bytes) -> list[bytes]:
+        self.size += len(chunk)
+        if len(self.head) < JSON_HEAD:
+            self.head += chunk[:JSON_HEAD - len(self.head)]
+        self.tail = (self.tail + chunk)[-JSON_TAIL:]
+        return [chunk]
+
+    def close(self) -> bytes:
+        return b""
+
+    @property
+    def usage(self):
+        try:
+            if self.size <= JSON_HEAD:
+                obj = json.loads(bytes(self.head))
+                return norm_usage(obj.get("usage")) if isinstance(obj, dict) else None
+            starts = [m.end() - 1 for m in _USAGE_KEY.finditer(self.tail)]
+            if starts:
+                u, _ = json.JSONDecoder().raw_decode(self.tail[starts[-1]:].decode("utf-8", "replace"))
+                return norm_usage(u)
+        except Exception:
+            pass
+        return None
+
+
+class RawMeter:
+    """Forwards bytes unparsed (unknown content type, or Content-Encoding set)."""
+    usage = None
+    events = 0
+
+    def feed(self, chunk: bytes) -> list[bytes]:
+        return [chunk]
+
+    def close(self) -> bytes:
+        return b""
+
+
+# ─── the store: tokens, limiters, usage, request log ────────────────────────
+
+class Denial:
+    def __init__(self, status: int, code: str, message: str, retry_after: int | None = None):
+        self.status, self.code, self.message, self.retry_after = status, code, message, retry_after
+
+    @property
+    def type(self) -> str:
+        return "rate_limit_error" if self.status == 429 else "invalid_request_error"
+
+
+class Ticket:
+    """One accepted request. The proxy fills status and usage as it learns them;
+    release() is idempotent and synchronous (safe in a cancelled scope)."""
+
+    def __init__(self, store, tid, method, path, ip, ua, started):
+        self.store, self.tid = store, tid
+        self.method, self.path, self.ip, self.ua = method, path, ip, ua
+        self.started = started
+        self.status = 499              # stays so if the client leaves before a response
+        self.prompt = self.completion = 0
+        self.estimated = False
+        self.done = False
+        # Set by the proxy once a response is streaming: release() charges from them.
+        self.meter = None
+        self.body_bytes = 0
+        self.completion_call = False
+
+    def release(self) -> None:
+        if self.done:
+            return
+        self.done = True
+        if self.meter is not None:
+            u = self.meter.usage
+            if u:
+                self.prompt, self.completion = u
+            elif self.completion_call:      # floor estimate for a 2xx POST
+                self.prompt, self.completion = self.body_bytes // 4, self.meter.events
+                self.estimated = True
+        self.store._finish(self)
+
+
+def _new_usage() -> dict:
+    return {"requests": 0, "ok": 0, "errors": 0, "denied": {},
+            "prompt_tokens": 0, "completion_tokens": 0,
+            "last_used": None, "last_ip": "", "last_ua": "",
+            "hours": {}, "period": {"key": "", "tokens": 0}}
+
+
+class Store:
+    def __init__(self, tokens: list, usage_path: Path, clock=time.time):
+        self.clock = clock
+        self.usage_path = Path(usage_path)
+        self.tokens: dict[str, dict] = {}
+        self.inflight: dict[str, int] = {}
+        self.recent: dict[str, deque] = {}
+        self.log_known: deque = deque(maxlen=LOG_KNOWN)
+        self.log_unknown: deque = deque(maxlen=LOG_UNKNOWN)
+        self.usage = self._load_usage()
+        self.dirty = False
+        self.last_flush = clock()
+        self.set_tokens(tokens)
+
+    # ── tokens ──
+    def set_tokens(self, tokens: list) -> None:
+        """Swap in a saved token list. A changed tz or quota period resets that
+        token's quota counter; usage of a removed token is dropped."""
+        new = {t["id"]: t for t in tokens}
+        for tid, t in new.items():
+            old = self.tokens.get(tid)
+            if old and (old.get("tz"), (old.get("quota") or {}).get("period")) != \
+                       (t.get("tz"), (t.get("quota") or {}).get("period")) and tid in self.usage:
+                self.usage[tid]["period"] = {"key": "", "tokens": 0}
+                self.dirty = True
+        for tid in list(self.usage):
+            if tid not in new:
+                del self.usage[tid]
+                self.dirty = True
+        for tid in [t for t in self.recent if t not in new]:
+            del self.recent[tid]
+        self.tokens = new
+
+    def lookup(self, bearer: str | None) -> dict | None:
+        """Compares against every secret with no early exit, so timing does not
+        reveal which tokens exist."""
+        if not bearer or len(bearer) > MAX_BEARER:
+            return None
+        b = bearer.encode("utf-8", "surrogatepass")
+        found = None
+        for t in self.tokens.values():
+            if hmac.compare_digest(b, t["secret"].encode()):
+                found = t
+        return found
+
+    # ── access decision ──
+    def _quota_used(self, tok: dict, now: float) -> tuple[int, float]:
+        key, nxt = _period_bounds(tok, now)
+        p = (self.usage.get(tok["id"]) or {}).get("period") or {}
+        return (p.get("tokens", 0) if p.get("key") == key else 0), nxt
+
+    def _static_denial(self, tok: dict, now: float) -> Denial | None:
+        if not tok.get("enabled", True):
+            return Denial(403, "token_disabled", "this API token is disabled")
+        if tok.get("expires") is not None and now >= tok["expires"]:
+            return Denial(403, "token_expired", "this API token has expired")
+        if tok.get("windows"):
+            tz = zone(tok)
+            if tz is None or not window_matches(tok["windows"], now, tz):
+                return Denial(403, "outside_allowed_hours",
+                              "this API token is allowed " + describe_windows(tok))
+        q = tok.get("quota")
+        if q:
+            used, nxt = self._quota_used(tok, now)
+            if used >= q["tokens"]:
+                return Denial(429, "quota_exceeded",
+                              f"token quota of {q['tokens']} per {q['period']} is used up",
+                              max(1, math.ceil(nxt - now)))
+        return None
+
+    def status(self, tok: dict) -> str:
+        d = self._static_denial(tok, self.clock())
+        return {None: "active", "token_disabled": "disabled", "token_expired": "expired",
+                "outside_allowed_hours": "outside_hours",
+                "quota_exceeded": "quota_exhausted"}[d and d.code]
+
+    def begin(self, bearer, method, path, ip, ua) -> tuple[Ticket | None, Denial | None]:
+        """The access check. Nothing awaits between reading a limiter and
+        updating it: the event loop makes this atomic."""
+        now = self.clock()
+        path = path[:200]
+        tok = self.lookup(bearer)
+        if tok is None:
+            d = Denial(401, "invalid_api_key", "invalid or missing API token")
+            self._log(None, method, path, d.status, 0, 0, False, 0, ip, d.code)
+            return None, d
+        tid = tok["id"]
+        d = self._static_denial(tok, now)
+        rq = self.recent.setdefault(tid, deque())
+        while rq and rq[0] <= now - 60:
+            rq.popleft()
+        if d is None and tok.get("rate_per_min") and len(rq) >= tok["rate_per_min"]:
+            d = Denial(429, "rate_limited",
+                       f"rate limit of {tok['rate_per_min']} requests per minute reached",
+                       min(60, max(1, math.ceil(rq[0] + 60 - now))))
+        if d is None and tok.get("max_concurrent") and \
+                self.inflight.get(tid, 0) >= tok["max_concurrent"]:
+            d = Denial(429, "too_many_concurrent",
+                       f"at most {tok['max_concurrent']} concurrent requests", 1)
+        if d:
+            u = self.usage.setdefault(tid, _new_usage())
+            u["denied"][d.code] = u["denied"].get(d.code, 0) + 1
+            self.dirty = True
+            self._log(tid, method, path, d.status, 0, 0, False, 0, ip, d.code)
+            return None, d
+        rq.append(now)
+        self.inflight[tid] = self.inflight.get(tid, 0) + 1
+        return Ticket(self, tid, method, path, ip, (ua or "")[:200], now), None
+
+    def _finish(self, t: Ticket) -> None:
+        now = self.clock()
+        n = self.inflight.get(t.tid, 0) - 1
+        if n > 0:
+            self.inflight[t.tid] = n
+        else:
+            self.inflight.pop(t.tid, None)
+        if t.tid in self.tokens:          # a deleted token is not re-created
+            tok = self.tokens[t.tid]
+            u = self.usage.setdefault(t.tid, _new_usage())
+            u["requests"] += 1
+            u["ok" if 0 < t.status < 400 else "errors"] += 1
+            u["prompt_tokens"] += t.prompt
+            u["completion_tokens"] += t.completion
+            u["last_used"], u["last_ip"], u["last_ua"] = int(now), t.ip, t.ua
+            h = u["hours"].setdefault(str(int(now) // 3600 * 3600), [0, 0, 0])
+            h[0] += 1
+            h[1] += t.prompt
+            h[2] += t.completion
+            key, _ = _period_bounds(tok, now)
+            if u["period"].get("key") != key:
+                u["period"] = {"key": key, "tokens": 0}
+            u["period"]["tokens"] += t.prompt + t.completion
+            self.dirty = True
+        self._log(t.tid, t.method, t.path, t.status, t.prompt, t.completion,
+                  t.estimated, round((now - t.started) * 1000), t.ip, None)
+
+    def _log(self, tid, method, path, status, prompt, completion, estimated, ms, ip, reason):
+        (self.log_known if tid else self.log_unknown).append({
+            "ts": self.clock(), "token_id": tid, "method": method, "path": path,
+            "status": status, "prompt": prompt, "completion": completion,
+            "estimated": estimated, "ms": ms, "ip": ip, "reason": reason})
+
+    # ── reporting ──
+    def summary(self, tok: dict) -> dict:
+        now = self.clock()
+        u = self.usage.get(tok["id"]) or _new_usage()
+        since = int(now) // 3600 * 3600 - 23 * 3600
+        day = [0, 0, 0]
+        for h, v in u["hours"].items():
+            if int(h) >= since:
+                day = [a + b for a, b in zip(day, v)]
+        used, nxt = self._quota_used(tok, now)
+        return {"status": self.status(tok), "tz_error": zone(tok) is None,
+                "in_flight": self.inflight.get(tok["id"], 0),
+                "usage": {k: u[k] for k in ("requests", "ok", "errors", "denied",
+                                            "prompt_tokens", "completion_tokens",
+                                            "last_used", "last_ip", "last_ua")},
+                "usage_24h": {"requests": day[0], "tokens": day[1] + day[2]},
+                "quota_used": used, "quota_resets": int(nxt)}
+
+    def buckets(self, hours: int, tid: str | None = None) -> list:
+        end = int(self.clock()) // 3600 * 3600
+        out = {end - i * 3600: [0, 0, 0] for i in range(hours)}
+        for k, u in self.usage.items():
+            if tid and k != tid:
+                continue
+            for h, v in u["hours"].items():
+                if int(h) in out:
+                    out[int(h)] = [a + b for a, b in zip(out[int(h)], v)]
+        return [[h, *out[h]] for h in sorted(out)]
+
+    def requests(self, tid: str | None = None, limit: int = 100) -> list:
+        rows = list(self.log_known) if tid else [*self.log_known, *self.log_unknown]
+        if tid:
+            rows = [r for r in rows if r["token_id"] == tid]
+        rows.sort(key=lambda r: r["ts"], reverse=True)
+        return rows[:limit]
+
+    # ── persistence ──
+    def _load_usage(self) -> dict:
+        try:
+            data = json.loads(self.usage_path.read_text())
+            if not isinstance(data, dict) or not all(isinstance(v, dict) for v in data.values()):
+                raise ValueError("not an object of objects")
+            return {k: {**_new_usage(), **v} for k, v in data.items()}
+        except FileNotFoundError:
+            return {}
+        except (OSError, ValueError):
+            try:
+                os.replace(self.usage_path, self.usage_path.with_name("usage.json.corrupt"))
+            except OSError:
+                pass
+            return {}
+
+    def maybe_flush(self) -> bool:
+        """Write when there are unsaved changes and 30 s passed since the last write."""
+        if self.dirty and self.clock() - self.last_flush >= FLUSH_EVERY_S:
+            self.flush()
+            return True
+        return False
+
+    def flush(self) -> None:
+        now = self.clock()
+        cutoff = now - USAGE_KEEP_S
+        for u in self.usage.values():
+            for h in [h for h in u["hours"] if int(h) < cutoff]:
+                del u["hours"][h]
+        self.usage_path.parent.mkdir(parents=True, exist_ok=True)
+        tmp = self.usage_path.with_name("usage.json.tmp")
+        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
+        try:
+            os.write(fd, json.dumps(self.usage).encode())
+        finally:
+            os.close(fd)
+        os.replace(tmp, self.usage_path)
+        self.dirty = False
+        self.last_flush = now
~~~~

Run: `make test-ui`
Expected: `Ran 35 tests in 0.04s` / `OK` (7 state + 28 token tests; every `WindowTest`, `AccessTest`, `ValidationTest`, `UsageTest`, `MeterTest` case `... ok`).

Step 3: commit
~~~~bash
git add ui/tests/test_tokens.py
git -c user.name=Pau -c user.email=pau@dabax.net commit \
  -m "feat(ui): token store with access checks, limiters and usage accounting" \
  -m "Pure logic for the /v1 proxy: validation, time windows in IANA zones, the
access decision in the spec's order, rate/concurrency/quota limiters, an
idempotent per-request release(), usage.json with 30 s flushes and 31-day
pruning, request-log rings, and SSE/JSON usage meters." \
  -- ui/tokens.py ui/tests/test_tokens.py
~~~~

Interfaces this task provides: `tokens.Store(tokens, usage_path, clock=time.time)` with `.begin(bearer, method, path, ip, ua) -> (Ticket|None, Denial|None)`, `.set_tokens(list)`, `.lookup(bearer)`, `.status(tok)`, `.summary(tok)`, `.buckets(hours, tid=None)`, `.requests(tid=None, limit=100)`, `.maybe_flush()`, `.flush()`, `.dirty`, `.inflight`, `.usage`; `Ticket.status/.meter/.body_bytes/.completion_call/.release()`; `Denial.status/.code/.message/.retry_after/.type`; `tokens.validate(body, partial)`, `tokens.Invalid(.field)`, `tokens.TIMEZONES`, `tokens.MAX_TOKENS`, `tokens.SSEMeter(drop)`, `tokens.JSONMeter()`, `tokens.RawMeter()`, `tokens.norm_usage()`, `tokens.window_matches()`.

### Task 3: `/v1` proxy wiring and `serve.PEERS`
Model: strong   Repo: /path/to/rtx5090-vllm   Files: `ui/app.py`, `ui/serve.py`, `ui/tests/test_proxy.py` (new)
Goal: AC4 (release on every path, ASGI spec 2.3 and 2.4, through the app's http middleware), AC8 (inject/strip, byte-exact when asked, non-streamed usage, client abort = floor estimate, `"stream": 1` → 400, duplicate `stream_options` collapse, `Accept-Encoding: identity`, CRLF, 2 MiB event, `/v1/responses` not injected), F3 (real client IP behind the TLS demux).
Patch: .delivery/2026-12-14-api-tokens/patches/task-3.patch

Notes:
- Release site 1 is a `finally` guarded by `handed_off`, not `except BaseException: release(); raise`: the spec puts the proxy's own 400/503 *returns* under site 1 too, and a `finally` covers raises and those returns in one place. Sites 2 (body generator `finally`, no `await`) and 3 (`BackgroundTask` after `upstream.aclose()`) are as specified.
- `serve.py` runs as `__main__`; `sys.modules.setdefault("serve", ...)` makes `import serve` in `app.py` see the same `PEERS` instead of a second, empty copy.
- `_pin_model(body)` stays for `/api/chat`; the proxy uses the new `_pin_payload(payload)` on the one parsed object.
- Mutation check run while drafting: removing site 1 fails 4 AC4 subtests + the 400 test; removing site 2 fails 6 AC4 subtests; removing site 3 fails nothing (through BaseHTTPMiddleware the body iterator always starts), so site 3 is an untested backstop, as the spec intends.
- `httpx.Response(content=bytes)` arrives already consumed through `MockTransport`, so the mock always streams from an async generator.

Step 1: write the failing test
~~~~diff
diff --git a/ui/tests/test_proxy.py b/ui/tests/test_proxy.py
new file mode 100644
index 0000000..0b421a6
--- /dev/null
+++ b/ui/tests/test_proxy.py
@@ -0,0 +1,301 @@
+"""The /v1 proxy against a mock upstream (AC4, AC8). No socket is opened:
+app._upstream and app.client are replaced, and the TestClient is never entered,
+so start-up tasks never run."""
+
+import asyncio
+import json
+import unittest
+
+import httpx
+
+import helpers
+import app
+import state
+import tokens
+from fastapi.testclient import TestClient
+
+INFO = {"Config": {"Env": ["VLLM_API_KEY=upstream-key"], "Labels": {}}}
+SECRET = "sk-vl-test"
+
+
+async def _stub_upstream():
+    return "http://upstream.invalid", INFO
+
+
+def sse(*objs, sep=b"\n\n"):
+    out = []
+    for o in objs:
+        out.append(b"data: " + (o if isinstance(o, bytes) else json.dumps(o).encode()) + sep)
+    return out
+
+
+CHUNK = {"choices": [{"index": 0, "delta": {"content": "hi"}}]}
+USAGE_CHUNK = {"choices": [], "usage": {"prompt_tokens": 11, "completion_tokens": 3}}
+
+
+class Upstream:
+    """MockTransport handler: records each request, answers with self.reply."""
+
+    def __init__(self):
+        self.requests = []
+        self.reply = None
+
+    async def __call__(self, request: httpx.Request):
+        body = await request.aread()
+        self.requests.append((request, body))
+        return self.reply(request, body)
+
+    def stream(self, events, status=200, gate=None, fail_after=None, delay=0.0):
+        async def gen():
+            for i, ev in enumerate(events):
+                if fail_after is not None and i == fail_after:
+                    raise httpx.ReadError("upstream died")
+                if delay:
+                    await asyncio.sleep(delay)
+                yield ev
+            if gate is not None:
+                await gate.wait()
+        self.reply = lambda req, body: httpx.Response(
+            status, headers={"content-type": "text/event-stream"}, content=gen())
+
+    def json(self, obj, status=200):
+        async def gen():                 # a bytes body would arrive already consumed
+            yield json.dumps(obj).encode()
+        self.reply = lambda req, body: httpx.Response(
+            status, headers={"content-type": "application/json"}, content=gen())
+
+
+class ProxyCase(unittest.TestCase):
+    def setUp(self):
+        helpers.reset_data_dir()
+        self.tok = tokens.new_token("t", secret=SECRET)
+        app.store = tokens.Store([self.tok], state.DATA_DIR / "usage.json")
+        app._upstream = _stub_upstream
+        self.up = Upstream()
+        app.client = httpx.AsyncClient(transport=httpx.MockTransport(self.up))
+        self.http = TestClient(app.app)
+
+    def usage(self):
+        return app.store.usage.get(self.tok["id"], {})
+
+    def log(self):
+        return app.store.requests(self.tok["id"])
+
+    def post(self, path, body, secret=SECRET, raw=None):
+        return self.http.post(path, content=raw if raw is not None else json.dumps(body),
+                              headers={"Authorization": f"Bearer {secret}",
+                                       "Content-Type": "application/json",
+                                       "Accept-Encoding": "gzip, br"})
+
+
+class ProxyTest(ProxyCase):
+    """AC8."""
+
+    def test_stream_without_usage_gets_it_injected_and_stripped(self):
+        events = sse(CHUNK, CHUNK, USAGE_CHUNK, b"[DONE]")
+        self.up.stream(events)
+        r = self.post("/v1/chat/completions", {"model": "m", "stream": True, "messages": []})
+        self.assertEqual(r.status_code, 200)
+        sent = json.loads(self.up.requests[0][1])
+        self.assertEqual(sent["stream_options"], {"include_usage": True})
+        self.assertEqual(r.content, events[0] + events[1] + events[3])
+        u = self.usage()
+        self.assertEqual((u["prompt_tokens"], u["completion_tokens"], u["requests"], u["ok"]),
+                         (11, 3, 1, 1))
+        self.assertFalse(self.log()[0]["estimated"])
+        self.assertEqual(self.up.requests[0][0].headers["authorization"], "Bearer upstream-key")
+
+    def test_stream_that_asked_for_usage_is_byte_exact(self):
+        events = sse(CHUNK, USAGE_CHUNK, b"[DONE]")
+        self.up.stream(events)
+        r = self.post("/v1/chat/completions", {"stream": True, "messages": [],
+                                               "stream_options": {"include_usage": True}})
+        self.assertEqual(r.content, b"".join(events))
+        self.assertEqual(self.usage()["completion_tokens"], 3)
+
+    def test_non_streamed_usage(self):
+        self.up.json({"choices": [], "usage": {"prompt_tokens": 5, "completion_tokens": 7}})
+        r = self.post("/v1/chat/completions", {"messages": []})
+        self.assertEqual(r.json()["usage"]["completion_tokens"], 7)
+        self.assertEqual((self.usage()["prompt_tokens"], self.usage()["completion_tokens"]), (5, 7))
+
+    def test_bad_stream_flags_get_400(self):
+        for body in ({"stream": 1}, {"stream": "true"}, {"stream": True, "stream_options": 1}):
+            with self.subTest(body=body):
+                r = self.post("/v1/chat/completions", body)
+                self.assertEqual(r.status_code, 400)
+                self.assertEqual(r.json()["error"]["code"], "invalid_stream_flag")
+        self.assertEqual(self.up.requests, [])
+        self.assertEqual((self.usage()["requests"], self.usage()["errors"]), (3, 3))
+
+    def test_duplicate_stream_options_collapse_to_one(self):
+        self.up.stream(sse(USAGE_CHUNK))
+        raw = b'{"stream": true, "stream_options": {"include_usage": false},' \
+              b' "stream_options": {"include_usage": false}}'
+        self.post("/v1/chat/completions", None, raw=raw)
+        sent = self.up.requests[0][1]
+        self.assertEqual(sent.count(b"stream_options"), 1)
+        self.assertEqual(json.loads(sent)["stream_options"], {"include_usage": True})
+
+    def test_upstream_always_gets_identity_encoding(self):
+        self.up.json({"data": []})
+        self.http.get("/v1/models", headers={"Authorization": f"Bearer {SECRET}",
+                                             "Accept-Encoding": "gzip"})
+        self.post("/v1/completions", {"prompt": "x"})
+        for req, _ in self.up.requests:
+            self.assertEqual(req.headers["accept-encoding"], "identity")
+        self.assertEqual(self.usage()["requests"], 2)
+
+    def test_crlf_stream(self):
+        events = sse(CHUNK, USAGE_CHUNK, b"[DONE]", sep=b"\r\n\r\n")
+        self.up.stream(events)
+        r = self.post("/v1/chat/completions", {"stream": True})
+        self.assertEqual(r.content, events[0] + events[2])
+        self.assertEqual(self.usage()["prompt_tokens"], 11)
+
+    def test_oversized_event_is_forwarded_intact(self):
+        big = b"data: " + b"x" * (2 << 20) + b"\n\n"
+        self.up.stream([big[i:i + 65536] for i in range(0, len(big), 65536)])
+        body = {"stream": True}
+        r = self.post("/v1/chat/completions", body)
+        self.assertEqual(r.content, big)
+        self.assertTrue(self.log()[0]["estimated"])
+
+    def test_responses_api_is_not_injected(self):
+        self.up.stream(sse({"type": "response.completed",
+                            "response": {"usage": {"input_tokens": 2, "output_tokens": 9}}}))
+        self.post("/v1/responses", {"stream": True, "input": "x"})
+        self.assertNotIn("stream_options", json.loads(self.up.requests[0][1]))
+        self.assertEqual(self.usage()["completion_tokens"], 9)
+
+    def test_non_object_body_is_forwarded_byte_exact(self):
+        self.up.json({"usage": {"prompt_tokens": 1, "completion_tokens": 1}})
+        self.post("/v1/embeddings", None, raw=b"[1, 2]")
+        self.assertEqual(self.up.requests[0][1], b"[1, 2]")
+
+    def test_denials(self):
+        r = self.post("/v1/models", {}, secret="nope")
+        self.assertEqual((r.status_code, r.headers["www-authenticate"]), (401, "Bearer"))
+        self.assertEqual(r.json()["error"]["code"], "invalid_api_key")
+        app.store.tokens[self.tok["id"]]["rate_per_min"] = 1
+        self.up.json({"data": []})
+        self.http.get("/v1/models", headers={"Authorization": f"Bearer {SECRET}"})
+        r = self.http.get("/v1/models", headers={"Authorization": f"Bearer {SECRET}"})
+        self.assertEqual(r.status_code, 429)
+        self.assertEqual(r.json()["error"]["type"], "rate_limit_error")
+        self.assertTrue(0 < int(r.headers["retry-after"]) <= 60)
+
+    def test_strict_engine_model_is_pinned(self):
+        global INFO
+        pinned = {"Config": {"Env": [], "Labels": {"vllm.served-model": "qwen4"}}}
+
+        async def stub():
+            return "http://upstream.invalid", pinned
+        app._upstream = stub
+        self.up.json({"usage": {"prompt_tokens": 1, "completion_tokens": 1}})
+        self.post("/v1/chat/completions", {"model": "default"})
+        self.assertEqual(json.loads(self.up.requests[0][1])["model"], "qwen4")
+        self.assertNotIn("authorization", self.up.requests[0][0].headers)
+
+
+class Harness:
+    """Drives the ASGI app directly (with its http middleware) to control the
+    client side: when it disconnects and whether send fails."""
+
+    def __init__(self, spec, body=b'{"stream": true}', disconnect_at=None,
+                 disconnect_in_body=False, send_fails_at=None):
+        self.spec, self.body = spec, body
+        self.disconnect_at = disconnect_at          # after N body chunks (0 = before any)
+        self.disconnect_in_body = disconnect_in_body
+        self.send_fails_at = send_fails_at
+        self.chunks = []
+        self.gone = asyncio.Event()
+        self.body_sent = False
+
+    async def receive(self):
+        if self.disconnect_in_body:
+            return {"type": "http.disconnect"}
+        if not self.body_sent:
+            self.body_sent = True
+            if self.disconnect_at == 0:
+                self.gone.set()
+            return {"type": "http.request", "body": self.body, "more_body": False}
+        await self.gone.wait()
+        return {"type": "http.disconnect"}
+
+    async def send(self, msg):
+        if self.gone.is_set() and self.spec == "2.4":
+            raise OSError("client gone")          # what uvicorn does after a disconnect
+        if msg["type"] == "http.response.body" and msg.get("body"):
+            if self.send_fails_at is not None and len(self.chunks) == self.send_fails_at:
+                raise OSError("broken pipe")
+            self.chunks.append(msg["body"])
+            if self.disconnect_at is not None and len(self.chunks) >= self.disconnect_at:
+                self.gone.set()
+
+    async def run(self):
+        scope = {"type": "http", "asgi": {"version": "3.0", "spec_version": self.spec},
+                 "http_version": "1.1", "method": "POST", "scheme": "http",
+                 "path": "/v1/chat/completions", "raw_path": b"/v1/chat/completions",
+                 "query_string": b"", "root_path": "", "server": ("test", 80),
+                 "client": ("192.0.2.7", 40000),
+                 "headers": [(b"authorization", f"Bearer {SECRET}".encode()),
+                             (b"content-type", b"application/json"),
+                             (b"content-length", str(len(self.body)).encode())]}
+        try:
+            await asyncio.wait_for(app.app(scope, self.receive, self.send), 5)
+        except asyncio.TimeoutError:
+            raise AssertionError("request hung")
+        except Exception:
+            pass                                  # the server sees these; the ledger must not
+
+
+class ReleaseTest(ProxyCase):
+    """AC4: in-flight back to 0 and exactly one log entry, whatever happens."""
+
+    def scenario(self, spec, upstream, **harness):
+        upstream()
+        h = Harness(spec, **harness)
+        asyncio.run(h.run())
+        self.assertEqual(app.store.inflight, {}, "in-flight not released")
+        self.assertEqual(len(self.log()), 1, self.log())
+        return h
+
+    def test_all_paths_both_specs(self):
+        events = sse(CHUNK, CHUNK, CHUNK, CHUNK, USAGE_CHUNK, b"[DONE]")
+        cases = {
+            "normal": (lambda: self.up.stream(events), {}),
+            "upstream raises mid-body": (lambda: self.up.stream(events, fail_after=2), {}),
+            "disconnect before first chunk": (lambda: self.up.stream(events, delay=0.01),
+                                              {"disconnect_at": 0}),
+            "disconnect mid-stream": (lambda: self.up.stream(events, delay=0.01),
+                                      {"disconnect_at": 2}),
+            "send raises OSError": (lambda: self.up.stream(events), {"send_fails_at": 1}),
+            "ClientDisconnect reading body": (lambda: self.up.stream(events),
+                                              {"disconnect_in_body": True}),
+            "upstream unreachable": (lambda: setattr(self.up, "reply", _refuse), {}),
+        }
+        for spec in ("2.3", "2.4"):
+            for name, (upstream, harness) in cases.items():
+                with self.subTest(spec=spec, case=name):
+                    self.setUp()
+                    self.scenario(spec, upstream, **harness)
+
+    def test_client_abort_is_charged_the_floor(self):
+        """AC8: closed by the client after 3 events → 3 completion + prompt estimate."""
+        gate = asyncio.Event()                    # never set: the model is still generating
+        body = b'{"stream": true, "messages": [{"role": "user", "content": "hello there"}]}'
+        h = self.scenario("2.3", lambda: self.up.stream(sse(CHUNK, CHUNK, CHUNK), gate=gate),
+                          body=body, disconnect_at=3)
+        self.assertEqual(len(h.chunks), 3)
+        entry = self.log()[0]
+        self.assertEqual((entry["prompt"], entry["completion"], entry["estimated"]),
+                         (len(body) // 4, 3, True))
+
+
+def _refuse(request, body):
+    raise httpx.ConnectError("refused")
+
+
+if __name__ == "__main__":
+    unittest.main()
~~~~

Run: `make test-ui` (with Task 2's `app.py`)
Expected: `Ran 49 tests` / `FAILED (failures=15, errors=15)`, e.g. `KeyError: 'api_token'` from the old `require_token`.

Step 2: implement
~~~~diff
diff --git a/ui/app.py b/ui/app.py
index 6f7295a..a0b6538 100644
--- a/ui/app.py
+++ b/ui/app.py
@@ -29,7 +29,9 @@ from starlette.background import BackgroundTask
 
 import browse
 import pyexec
+import serve
 import state
+import tokens
 import vllm_mgr
 
 UI_PASSWORD = os.environ.get("UI_PASSWORD", "")
@@ -73,7 +75,11 @@ async def _no_stale_assets(request: Request, call_next):
         resp.headers["Cache-Control"] = "no-cache"
     return resp
 launcher = vllm_mgr.Launcher()
-_signer = TimestampSigner(state.load()["session_secret"])
+_state = state.load()
+_signer = TimestampSigner(_state["session_secret"])
+# In-memory token store for the /v1 gate; management endpoints swap in each
+# saved token list. Usage lives in its own file so counters never touch state.json.
+store = tokens.Store(_state["tokens"], state.DATA_DIR / "usage.json")
 
 # Upstream client for the OpenAI proxy and health/metrics probes.
 # read=None is mandatory: long generations / SSE streams exceed any default.
@@ -99,11 +105,14 @@ def require_session(request: Request) -> None:
         raise HTTPException(401, "not logged in")
 
 
-def require_token(request: Request) -> None:
-    auth = request.headers.get("authorization", "")
-    token = auth[7:] if auth.lower().startswith("bearer ") else ""
-    if not token or not hmac.compare_digest(token, state.load()["api_token"]):
-        raise HTTPException(401, "invalid or missing API token")
+def _client_ip(request: Request) -> str:
+    """Behind serve.py's TLS demux every connection comes from loopback, so the
+    demux's record of the real peer is used. X-Forwarded-For is client-controlled
+    and never read."""
+    host = request.client.host if request.client else ""
+    if UI_TLS_ACTIVE and host in ("127.0.0.1", "::1"):
+        return serve.PEERS.get(request.client.port, host)
+    return host
 
 
 @app.post("/auth/login")
@@ -146,10 +155,17 @@ def _upstream_auth(info: dict | None) -> dict:
     return {"Authorization": f"Bearer {key}"} if key else {}
 
 
+def _pin_payload(payload: dict, info: dict | None) -> None:
+    """Point a request at the name a strict engine answers to (Basalt 404s
+    anything but its --alias; clients send "default", a run.sh key, …)."""
+    served = vllm_mgr.container_served_model(info)
+    if served:
+        payload["model"] = served
+
+
 def _pin_model(body: bytes, info: dict | None) -> bytes:
-    """Point a JSON request body at the name a strict engine answers to (Basalt
-    404s anything but its --alias; clients send "default", a run.sh key, …).
-    Untouched when the engine takes any name or the body is not a JSON object."""
+    """_pin_payload for a raw body; untouched when the engine takes any name or
+    the body is not a JSON object."""
     served = vllm_mgr.container_served_model(info)
     if not served or not body:
         return body
@@ -159,7 +175,7 @@ def _pin_model(body: bytes, info: dict | None) -> bytes:
         return body
     if not isinstance(payload, dict) or payload.get("model") == served:
         return body
-    payload["model"] = served
+    _pin_payload(payload, info)
     return json.dumps(payload).encode()
 
 
@@ -256,13 +272,29 @@ async def _cert_renewer():
         await asyncio.sleep(24 * 3600)
 
 
+async def _usage_flusher():
+    while True:
+        try:
+            store.maybe_flush()
+        except Exception as e:
+            print(f"[tokens] usage.json write failed: {e}", flush=True)
+        await asyncio.sleep(5)
+
+
 @app.on_event("startup")
 async def _start_sampler():
     asyncio.create_task(_sampler())
+    asyncio.create_task(_usage_flusher())
     if UI_TLS_ACTIVE:
         asyncio.create_task(_cert_renewer())
 
 
+@app.on_event("shutdown")
+async def _flush_usage():
+    if store.dirty:
+        store.flush()
+
+
 @app.get("/api/history")
 async def api_history(request: Request):
     require_session(request)
@@ -959,41 +991,118 @@ HOP_BY_HOP = {"connection", "keep-alive", "transfer-encoding", "upgrade",
               "proxy-authenticate", "proxy-authorization", "te", "trailer", "host"}
 
 
+def _oai_error(status: int, code: str, message: str,
+               type_: str = "invalid_request_error", retry_after: int | None = None):
+    headers = {"WWW-Authenticate": "Bearer"} if status == 401 else {}
+    if retry_after is not None:
+        headers["Retry-After"] = str(retry_after)
+    return JSONResponse({"error": {"message": message, "type": type_, "code": code}},
+                        status_code=status, headers=headers)
+
+
+def _unreachable(message: str) -> JSONResponse:
+    return JSONResponse({"error": {"message": message, "type": "service_unavailable"}},
+                        status_code=503)
+
+
 @app.api_route("/v1/{path:path}",
                methods=["GET", "POST", "PUT", "DELETE", "PATCH", "OPTIONS", "HEAD"])
 async def proxy(path: str, request: Request):
-    require_token(request)
-    base, info = await _upstream()
-    if not base:
-        return JSONResponse(
-            {"error": {"message": "no model is running — start one from the UI",
-                       "type": "service_unavailable"}}, status_code=503)
-    headers = {k: v for k, v in request.headers.items()
-               if k.lower() not in HOP_BY_HOP and k.lower() != "authorization"}
-    headers.update(_upstream_auth(info))
-    content = request.stream()
-    # A strict engine needs the body's "model" rewritten, so that one case reads
-    # the body whole; everything else still streams through untouched.
-    if request.method == "POST" and vllm_mgr.container_served_model(info):
-        content = _pin_model(await request.body(), info)
-        headers.pop("content-length", None)
-    upstream_req = client.build_request(
-        request.method, f"{base}/v1/{path}",
-        headers=headers, params=request.query_params,
-        content=content)
+    auth = request.headers.get("authorization", "")
+    bearer = auth[7:] if auth[:7].lower() == "bearer " else None
+    ticket, denial = store.begin(bearer, request.method, request.url.path,
+                                 _client_ip(request), request.headers.get("user-agent", ""))
+    if denial:
+        return _oai_error(denial.status, denial.code, denial.message, denial.type,
+                          denial.retry_after)
+    handed_off = False
     try:
-        upstream = await client.send(upstream_req, stream=True)
-    except httpx.HTTPError:
-        return JSONResponse(
-            {"error": {"message": "model is booting or unreachable — try again shortly",
-                       "type": "service_unavailable"}}, status_code=503)
-    resp_headers = {k: v for k, v in upstream.headers.items()
-                    if k.lower() not in HOP_BY_HOP}
-    # aiter_raw passes bytes through untouched (no decompress/re-buffer), so
-    # SSE chunks flush incrementally and content-encoding stays valid.
-    return StreamingResponse(
-        upstream.aiter_raw(), status_code=upstream.status_code,
-        headers=resp_headers, background=BackgroundTask(upstream.aclose))
+        base, info = await _upstream()
+        if not base:
+            ticket.status = 503
+            return _unreachable("no model is running — start one from the UI")
+        headers = {k: v for k, v in request.headers.items()
+                   if k.lower() not in HOP_BY_HOP
+                   and k.lower() not in ("authorization", "accept-encoding")}
+        headers.update(_upstream_auth(info))
+        # A compressed response could not be read for usage.
+        headers["accept-encoding"] = "identity"
+        content, body_bytes, drop_usage_chunk = request.stream(), 0, False
+        if request.method == "POST":
+            # One parse decides what is forwarded, so the engine sees exactly the
+            # stream flags the proxy checked (duplicate keys collapse here).
+            content = await request.body()
+            body_bytes = len(content)
+            headers.pop("content-length", None)
+            try:
+                payload = json.loads(content)
+            except (ValueError, UnicodeDecodeError):
+                payload = None
+            if isinstance(payload, dict):
+                stream, opts = payload.get("stream"), payload.get("stream_options")
+                if (stream is not None and type(stream) is not bool) or \
+                        (opts is not None and not isinstance(opts, dict)):
+                    ticket.status = 400
+                    return _oai_error(400, "invalid_stream_flag",
+                                      "`stream` must be true, false or null, and "
+                                      "`stream_options` an object or null")
+                if stream is True and ("/" + path).endswith("/completions"):
+                    opts = opts or {}
+                    drop_usage_chunk = opts.get("include_usage") is not True
+                    payload["stream_options"] = {**opts, "include_usage": True}
+                _pin_payload(payload, info)
+                content = json.dumps(payload).encode()
+        upstream_req = client.build_request(
+            request.method, f"{base}/v1/{path}",
+            headers=headers, params=request.query_params,
+            content=content)
+        try:
+            upstream = await client.send(upstream_req, stream=True)
+        except httpx.HTTPError:
+            ticket.status = 503
+            return _unreachable("model is booting or unreachable — try again shortly")
+        ticket.status = upstream.status_code
+        resp_headers = {k: v for k, v in upstream.headers.items()
+                        if k.lower() not in HOP_BY_HOP}
+        ctype = upstream.headers.get("content-type", "").split(";")[0].strip().lower()
+        encoded = "content-encoding" in upstream.headers
+        if not encoded and ctype == "text/event-stream":
+            meter = tokens.SSEMeter(drop_usage_chunk)
+            resp_headers.pop("content-length", None)
+        elif not encoded and ctype == "application/json":
+            meter = tokens.JSONMeter()
+        else:
+            meter = tokens.RawMeter()
+        ticket.meter, ticket.body_bytes = meter, body_bytes
+        ticket.completion_call = (request.method == "POST" and 200 <= upstream.status_code < 300
+                                  and (encoded or ctype in ("text/event-stream", "application/json")))
+
+        async def body():
+            try:
+                async for chunk in upstream.aiter_raw():
+                    for part in meter.feed(chunk):
+                        yield part
+                rest = meter.close()
+                if rest:
+                    yield rest
+            finally:
+                ticket.release()       # site 2; no await: may run in a cancelled scope
+
+        async def close():
+            try:
+                await upstream.aclose()
+            finally:
+                ticket.release()       # site 3: backstop for a body never started
+
+        resp = StreamingResponse(body(), status_code=upstream.status_code,
+                                 headers=resp_headers, background=BackgroundTask(close))
+        handed_off = True
+        return resp
+    finally:
+        # Site 1: the handler raised (ClientDisconnect, …) or answered itself
+        # (400, 503) before a response took the ticket over.
+        if not handed_off:
+            ticket.release()
 
 
 # ─── static frontend ────────────────────────────────────────────────────────
diff --git a/ui/serve.py b/ui/serve.py
index eedba3f..4c79f20 100644
--- a/ui/serve.py
+++ b/ui/serve.py
@@ -22,6 +22,9 @@ import os
 import sys
 
 sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
+# app.py imports `serve` for PEERS; run as a script this module is __main__,
+# and without the alias that import would load a second, empty copy.
+sys.modules.setdefault("serve", sys.modules[__name__])
 
 import uvicorn
 
@@ -32,6 +35,9 @@ TLS_ACTIVE = bool(os.environ.get("UI_TLS_ACTIVE", "").strip())
 UI_PORT = 443 if TLS_ACTIVE else int(os.environ.get("UI_PORT", "8090").strip() or "8090")
 INTERNAL_PORT = 8443          # loopback-only TLS listener behind the demux
 CERT_BASE = os.path.join("ui", "data", "certs", "live", UI_DOMAIN)
+# Real client address per spliced connection, keyed by the local port of the
+# demux's socket to uvicorn (what uvicorn reports as the client port).
+PEERS: dict[int, str] = {}
 
 
 async def _pump(reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
@@ -59,8 +65,13 @@ async def _handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
             return
         if first == b"\x16":          # TLS handshake → splice to uvicorn
             up_r, up_w = await asyncio.open_connection("127.0.0.1", INTERNAL_PORT)
-            up_w.write(first)
-            await asyncio.gather(_pump(reader, up_w), _pump(up_r, writer))
+            port = up_w.get_extra_info("sockname")[1]
+            PEERS[port] = writer.get_extra_info("peername")[0]
+            try:
+                up_w.write(first)
+                await asyncio.gather(_pump(reader, up_w), _pump(up_r, writer))
+            finally:
+                PEERS.pop(port, None)
             return
         # plain HTTP → one 301 and close
         line = first + await asyncio.wait_for(reader.readline(), timeout=10)
~~~~

Run: `make test-ui`
Expected (trimmed):
~~~~
test_all_paths_both_specs (test_proxy.ReleaseTest...) ... ok
test_client_abort_is_charged_the_floor (test_proxy.ReleaseTest...) ... ok
test_bad_stream_flags_get_400 (test_proxy.ProxyTest...) ... ok
test_duplicate_stream_options_collapse_to_one (test_proxy.ProxyTest...) ... ok
test_stream_without_usage_gets_it_injected_and_stripped (test_proxy.ProxyTest...) ... ok
Ran 49 tests in 0.17s
OK
~~~~

Step 3: commit
~~~~bash
git add ui/tests/test_proxy.py
git -c user.name=Pau -c user.email=pau@dabax.net commit \
  -m "feat(ui): gate the /v1 proxy with per-token access checks and usage capture" \
  -m "The proxy checks each bearer against the token store, parses JSON bodies once
(rejecting non-boolean stream flags), asks streaming completions for usage and
strips the injected usage chunk, reads usage from SSE or JSON responses with a
floor estimate when none arrives, and releases every request exactly once.
serve.py records the real peer behind the TLS demux." \
  -- ui/app.py ui/serve.py ui/tests/test_proxy.py
~~~~

Interfaces this task provides: module globals `app.store` (a `tokens.Store`), `app._upstream`, `app.client` (both replaced by tests), `app._pin_payload(payload, info)`, `app._oai_error(...)`, `serve.PEERS: dict[int, str]`.

### Task 4: `/api/tokens*` management API, launches with `upstream_key`, `up.sh`
Model: standard   Repo: /path/to/rtx5090-vllm   Files: `ui/app.py`, `ui/tokens.py` (adds `new_secret()`), `ui/tests/test_api.py` (new), `up.sh`
Goal: AC7 (422 with the field name via the API), AC9 (no `secret` in the list, no `upstream_key` in any response, rotated/deleted secret → 401, hostile path logged as data without query or bearer), AC13 (rotation keeps id, name, restrictions, usage), AC12 (launcher gets `upstream_key`, unit level), F7 (`up.sh` fallback and refusal), spec "Damaged state" at runtime (500, store keeps serving).
Patch: .delivery/2026-12-14-api-tokens/patches/task-4.patch

Notes:
- `ApiCase.tearDown` asserts `upstream_key` appears in no response body the test collected.
- `/api/token` and `/api/token/renew` are deleted; `api_start` saves overrides through `state.mutate` and passes `api_key=st["upstream_key"]`.
- `up.sh` was checked on the host with stdlib only (no model started): the `TOKEN=` line yields `upstream_key` when present, `api_token` for a pre-migration state, and `''` for a state with neither or no file; `bash -n up.sh` passes. The refusal sits on the start-a-model branch only, so a re-run that leaves a running model alone is never refused.

Step 1: write the failing test
~~~~diff
diff --git a/ui/tests/test_api.py b/ui/tests/test_api.py
new file mode 100644
index 0000000..708689a
--- /dev/null
+++ b/ui/tests/test_api.py
@@ -0,0 +1,195 @@
+"""Session-gated /api/tokens* (AC7, AC9, AC13). Same isolation as test_proxy:
+stubbed upstream, mock transport, TestClient never entered."""
+
+import json
+import unittest
+from unittest import mock
+
+import httpx
+
+import helpers
+import app
+import state
+import tokens
+from fastapi.testclient import TestClient
+from test_proxy import Upstream, _stub_upstream
+
+
+class ApiCase(unittest.TestCase):
+    def setUp(self):
+        helpers.reset_data_dir()
+        st = state.load()                                 # fresh install: one "default"
+        app.store = tokens.Store(st["tokens"], state.DATA_DIR / "usage.json")
+        app._upstream = _stub_upstream
+        self.up = Upstream()
+        self.up.json({"data": [], "usage": {"prompt_tokens": 1, "completion_tokens": 1}})
+        app.client = httpx.AsyncClient(transport=httpx.MockTransport(self.up))
+        self.http = TestClient(app.app)
+        self.texts = []
+        self.assertEqual(self.http.post("/auth/login", json={"password": "test"}).status_code, 200)
+
+    def call(self, method, path, **kw):
+        r = self.http.request(method, path, **kw)
+        self.texts.append(r.text)
+        return r
+
+    def v1(self, secret, path="/v1/models"):
+        return self.http.get(path, headers={"Authorization": f"Bearer {secret}"})
+
+    def create(self, **fields):
+        r = self.call("POST", "/api/tokens", json={"name": "pi laptop", **fields})
+        self.assertEqual(r.status_code, 200, r.text)
+        self.assertEqual(r.headers["cache-control"], "no-store")
+        return r.json()
+
+    def tearDown(self):
+        key = state.load()["upstream_key"]
+        for t in self.texts:
+            self.assertNotIn(key, t)
+
+
+class TokensApiTest(ApiCase):
+    def test_needs_a_session(self):
+        self.http.cookies.clear()
+        self.assertEqual(self.http.get("/api/tokens").status_code, 401)
+
+    def test_list_never_returns_secrets(self):
+        made = self.create()
+        r = self.call("GET", "/api/tokens")
+        body = r.json()
+        self.assertIn("Europe/Madrid", body["timezones"])
+        self.assertEqual(len(body["tokens"]), 2)
+        for t in body["tokens"]:
+            self.assertNotIn("secret", t)
+            self.assertEqual(t["status"], "active")
+        self.assertNotIn(made["secret"], r.text)
+        for t in state.load()["tokens"]:
+            self.assertNotIn(t["secret"], r.text)
+        listed = [t for t in body["tokens"] if t["id"] == made["id"]][0]
+        self.assertEqual(listed["prefix"], made["secret"][:10])
+
+    def test_show_secret(self):
+        made = self.create()
+        r = self.call("GET", f"/api/tokens/{made['id']}/secret")
+        self.assertEqual((r.json()["secret"], r.headers["cache-control"]), (made["secret"], "no-store"))
+        self.assertEqual(self.call("GET", "/api/tokens/tok_nope/secret").status_code, 404)
+
+    def test_validation_422_names_the_field(self):
+        w = {"days": [1], "start": "10:00", "end": "11:00"}
+        cases = [({"tz": "Mars/Base"}, "tz"),
+                 ({"windows": [{**w, "start": "25:00"}]}, "windows[0].start"),
+                 ({"windows": [{**w, "days": []}]}, "windows[0].days"),
+                 ({"windows": [{**w, "end": "10:00"}]}, "windows[0].end"),
+                 ({"colour": "red"}, "colour"),
+                 ({"rate_per_min": -5}, "rate_per_min")]
+        made = self.create()
+        for body, field in cases:
+            with self.subTest(field=field):
+                r = self.call("POST", "/api/tokens", json={"name": "x", **body})
+                self.assertEqual(r.status_code, 422)
+                self.assertTrue(r.json()["detail"].startswith(field + ":"), r.json())
+                r = self.call("PATCH", f"/api/tokens/{made['id']}", json=body)
+                self.assertEqual(r.status_code, 422)
+        self.assertEqual(len(state.load()["tokens"]), 2)
+        self.assertEqual(self.call("POST", "/api/tokens", content=b"{").status_code, 422)
+
+    def test_patch_is_a_shallow_merge(self):
+        made = self.create(windows=[{"days": [5, 6], "start": "00:00", "end": "24:00"}],
+                           quota={"period": "day", "tokens": 9}, rate_per_min=5)
+        r = self.call("PATCH", f"/api/tokens/{made['id']}",
+                      json={"windows": [{"days": [0], "start": "09:00", "end": "10:00"}],
+                            "enabled": False})
+        self.assertNotIn("secret", r.json())
+        saved = [t for t in state.load()["tokens"] if t["id"] == made["id"]][0]
+        self.assertEqual(saved["windows"], [{"days": [0], "start": "09:00", "end": "10:00"}])
+        self.assertEqual((saved["rate_per_min"], saved["quota"]["tokens"], saved["enabled"]),
+                         (5, 9, False))
+        self.assertEqual(self.v1(made["secret"]).json()["error"]["code"], "token_disabled")
+
+    def test_rotate_keeps_identity_and_usage(self):
+        made = self.create(rate_per_min=100, note="n")
+        self.assertEqual(self.v1(made["secret"]).status_code, 200)
+        r = self.call("POST", f"/api/tokens/{made['id']}/rotate")
+        self.assertEqual(r.headers["cache-control"], "no-store")
+        new = r.json()["secret"]
+        self.assertEqual(self.v1(made["secret"]).status_code, 401)
+        self.assertEqual(self.v1(new).status_code, 200)
+        listed = [t for t in self.call("GET", "/api/tokens").json()["tokens"]
+                  if t["id"] == made["id"]][0]
+        self.assertEqual((listed["name"], listed["rate_per_min"], listed["note"]),
+                         ("pi laptop", 100, "n"))
+        self.assertEqual(listed["usage"]["requests"], 2)
+
+    def test_delete(self):
+        made = self.create()
+        self.assertEqual(self.v1(made["secret"]).status_code, 200)
+        self.assertEqual(self.call("DELETE", f"/api/tokens/{made['id']}").status_code, 200)
+        self.assertEqual(self.v1(made["secret"]).status_code, 401)
+        self.assertNotIn(made["id"], app.store.usage)
+        self.assertEqual(self.call("DELETE", f"/api/tokens/{made['id']}").status_code, 404)
+
+    def test_token_cap(self):
+        with mock.patch.object(tokens, "MAX_TOKENS", 2):
+            self.create()
+            r = self.call("POST", "/api/tokens", json={"name": "third"})
+            self.assertEqual(r.status_code, 422)
+
+    def test_usage_and_requests(self):
+        made = self.create()
+        self.v1(made["secret"])
+        b = self.call("GET", f"/api/tokens/usage?range=7d&token={made['id']}").json()["buckets"]
+        self.assertEqual(len(b), 168)
+        self.assertEqual(b[-1][1], 1)
+        self.assertEqual(self.call("GET", "/api/tokens/usage?range=1y").status_code, 422)
+        self.assertEqual(self.call("GET", "/api/tokens/requests?limit=0").status_code, 422)
+
+    def test_hostile_path_is_logged_as_data(self):
+        path = "/v1/<img src=x onerror=alert(1)>" + "a" * 300
+        r = self.http.get(path + "?k=secret", headers={"Authorization": "Bearer bogus-bearer-123"})
+        self.assertEqual(r.status_code, 401)
+        r = self.call("GET", "/api/tokens/requests?limit=5")
+        entry = r.json()["requests"][0]
+        self.assertIsNone(entry["token_id"])
+        self.assertEqual(entry["path"], path[:200])
+        self.assertEqual(entry["reason"], "invalid_api_key")
+        self.assertNotIn("k=secret", r.text)
+        self.assertNotIn("bogus-bearer", r.text)
+
+    def test_old_token_endpoints_are_gone(self):
+        self.assertEqual(self.call("GET", "/api/token").status_code, 404)
+        self.assertEqual(self.call("POST", "/api/token/renew").status_code, 404)
+
+    def test_damaged_state_at_runtime(self):
+        made = self.create()
+        good = state.STATE_FILE.read_bytes()
+        state.STATE_FILE.write_text("{")
+        try:
+            http = TestClient(app.app, raise_server_exceptions=False)
+            http.cookies = self.http.cookies
+            r = http.patch(f"/api/tokens/{made['id']}", json={"note": "x"})
+            self.assertEqual(r.status_code, 500)
+            self.assertEqual(state.STATE_FILE.read_text(), "{")
+            self.assertEqual(self.v1(made["secret"]).status_code, 200)   # store keeps serving
+        finally:
+            state.STATE_FILE.write_bytes(good)
+
+
+class LaunchKeyTest(ApiCase):
+    def test_ui_launch_passes_upstream_key(self):
+        seen = {}
+
+        async def start(key, args, bind=None, api_key=None):
+            seen["api_key"] = api_key
+        with mock.patch.object(app.vllm_mgr, "parse_run_sh", return_value={"m": {}}), \
+                mock.patch.object(app.launcher, "busy", return_value=False), \
+                mock.patch.object(app.launcher, "start", start):
+            r = self.call("POST", "/api/models/m/start", json={"overrides": {}})
+        self.assertEqual(r.status_code, 200, r.text)
+        st = state.load()
+        self.assertEqual(seen["api_key"], st["upstream_key"])
+        self.assertNotIn(seen["api_key"], [t["secret"] for t in st["tokens"]])
+        self.assertEqual(st["last_model"], "m")
+
+
+if __name__ == "__main__":
+    unittest.main()
~~~~

Run: `make test-ui` (with Task 3's code)
Expected: `Ran 62 tests` / `FAILED (failures=10, errors=3)`, e.g. `AssertionError: 404 != 200` (no `/api/tokens` yet) and `KeyError: 'api_token'` in `api_start`.

Step 2: implement
~~~~diff
diff --git a/ui/app.py b/ui/app.py
index a0b6538..a4ce84c 100644
--- a/ui/app.py
+++ b/ui/app.py
@@ -1,8 +1,9 @@
 """vllm-ui — password-gated web UI + token-gated OpenAI reverse proxy.
 
 Three route classes, three gates:
-  /v1/*            Bearer-token gate (the single API token from state.json).
-                   Streaming reverse proxy to whatever vLLM container runs.
+  /v1/*            Bearer-token gate: the named API tokens of tokens.py, each
+                   with its own restrictions and usage. Streaming reverse proxy
+                   to whatever model container runs.
   /api/*, /        session-cookie gate (login with UI_PASSWORD).
   /auth/login,
   /ui-health,
@@ -148,9 +149,8 @@ async def _upstream() -> tuple[str | None, dict | None]:
 
 def _upstream_auth(info: dict | None) -> dict:
     """Authorization header for the live container's /v1 endpoints, using the
-    key IT was launched with (not the current UI token — a renewed token only
-    reaches the direct port on the next model start, and manual launches may
-    carry their own .env key). Empty for an unauthenticated container."""
+    key IT was launched with: upstream_key for UI and make launches, whatever
+    .env held for manual ones. Empty for an unauthenticated container."""
     key = vllm_mgr.container_api_key(info) if info else None
     return {"Authorization": f"Bearer {key}"} if key else {}
 
@@ -412,12 +412,13 @@ async def api_start(key: str, request: Request):
         override_args = vllm_mgr.overrides_to_args(overrides)
     except ValueError as e:
         raise HTTPException(422, str(e))
-    st = state.load()
-    st["overrides"][key] = overrides
-    st["last_model"] = key
-    state.save(st)
+
+    def remember(st):
+        st["overrides"][key] = overrides
+        st["last_model"] = key
+    st = state.mutate(remember)
     await launcher.start(key, override_args, bind=st.get("serve_bind"),
-                         api_key=st["api_token"])
+                         api_key=st["upstream_key"])
     return {"ok": True, "key": key, "args": override_args}
 
 
@@ -513,16 +514,115 @@ async def api_gpu(request: Request):
     return {"available": stats is not None, **(stats or {})}
 
 
-@app.get("/api/token")
-async def api_token(request: Request):
+# ─── API tokens (session-gated) ─────────────────────────────────────────────
+# Changes go through state.mutate and reach the in-memory store only after the
+# save. Secrets leave only through the no-store create, show and rotate replies.
+
+NO_STORE = {"Cache-Control": "no-store"}
+_TOKEN_PUBLIC = ("id", "name", "created", "enabled", "expires", "tz", "windows",
+                 "rate_per_min", "max_concurrent", "quota", "note")
+_RANGES = {"24h": 24, "7d": 7 * 24, "30d": 30 * 24}
+
+
+def _token_public(tok: dict) -> dict:
+    return {**{k: tok.get(k) for k in _TOKEN_PUBLIC}, "prefix": tok["secret"][:10]}
+
+
+async def _json_body(request: Request):
+    try:
+        return json.loads(await request.body())
+    except (ValueError, UnicodeDecodeError):
+        raise HTTPException(422, "body: must be JSON")
+
+
+def _find_token(toks: list, tid: str) -> dict:
+    for t in toks:
+        if t["id"] == tid:
+            return t
+    raise HTTPException(404, "unknown token")
+
+
+def _save_tokens(fn) -> list:
+    """Run fn on the saved token list, save, then swap the store in."""
+    try:
+        st = state.mutate(lambda st: fn(st["tokens"]))
+    except tokens.Invalid as e:
+        raise HTTPException(422, str(e))
+    store.set_tokens(st["tokens"])
+    return st["tokens"]
+
+
+@app.get("/api/tokens")
+async def api_tokens_list(request: Request):
     require_session(request)
-    return {"token": state.load()["api_token"]}
+    return {"tokens": [{**_token_public(t), **store.summary(t)} for t in store.tokens.values()],
+            "timezones": tokens.TIMEZONES}
 
 
-@app.post("/api/token/renew")
-async def api_token_renew(request: Request):
+@app.post("/api/tokens")
+async def api_tokens_create(request: Request):
     require_session(request)
-    return {"token": state.renew_token()}
+    try:
+        fields = tokens.validate(await _json_body(request), partial=False)
+    except tokens.Invalid as e:
+        raise HTTPException(422, str(e))
+    new = tokens.new_token(**fields)
+
+    def add(toks):
+        if len(toks) >= tokens.MAX_TOKENS:
+            raise HTTPException(422, f"tokens: at most {tokens.MAX_TOKENS}")
+        toks.append(new)
+    _save_tokens(add)
+    return JSONResponse(new, headers=NO_STORE)
+
+
+@app.get("/api/tokens/usage")
+async def api_tokens_usage(request: Request, range: str = "24h", token: str | None = None):
+    require_session(request)
+    if range not in _RANGES:
+        raise HTTPException(422, "range: must be 24h, 7d or 30d")
+    return {"buckets": store.buckets(_RANGES[range], token)}
+
+
+@app.get("/api/tokens/requests")
+async def api_tokens_requests(request: Request, token: str | None = None, limit: int = 100):
+    require_session(request)
+    if not 1 <= limit <= 1000:
+        raise HTTPException(422, "limit: must be from 1 to 1000")
+    return {"requests": store.requests(token, limit)}
+
+
+@app.get("/api/tokens/{tid}/secret")
+async def api_tokens_secret(tid: str, request: Request):
+    require_session(request)
+    tok = _find_token(list(store.tokens.values()), tid)
+    return JSONResponse({"secret": tok["secret"]}, headers=NO_STORE)
+
+
+@app.patch("/api/tokens/{tid}")
+async def api_tokens_update(tid: str, request: Request):
+    require_session(request)
+    try:
+        fields = tokens.validate(await _json_body(request), partial=True)
+    except tokens.Invalid as e:
+        raise HTTPException(422, str(e))
+    toks = _save_tokens(lambda toks: _find_token(toks, tid).update(fields))
+    return _token_public(_find_token(toks, tid))
+
+
+@app.post("/api/tokens/{tid}/rotate")
+async def api_tokens_rotate(tid: str, request: Request):
+    require_session(request)
+    secret = tokens.new_secret()
+    _save_tokens(lambda toks: _find_token(toks, tid).update(secret=secret))
+    return JSONResponse({"secret": secret}, headers=NO_STORE)
+
+
+@app.delete("/api/tokens/{tid}")
+async def api_tokens_delete(tid: str, request: Request):
+    require_session(request)
+    _save_tokens(lambda toks: toks.remove(_find_token(toks, tid)))
+    return {"ok": True}
 
 
 # ─── chat sharing ───────────────────────────────────────────────────────────
diff --git a/ui/tokens.py b/ui/tokens.py
index 1878947..d478a66 100644
--- a/ui/tokens.py
+++ b/ui/tokens.py
@@ -31,12 +31,16 @@ FIELDS = ("name", "note", "enabled", "expires", "tz", "windows",
           "rate_per_min", "max_concurrent", "quota")
 
 
+def new_secret() -> str:
+    return "sk-vl-" + secrets.token_urlsafe(32)
+
+
 def new_token(name: str, secret: str | None = None, **fields) -> dict:
     """An unrestricted token; fields (already validated) override the defaults."""
     tok = {
         "id": "tok_" + secrets.token_hex(4),
         "name": name,
-        "secret": secret or "sk-vl-" + secrets.token_urlsafe(32),
+        "secret": secret or new_secret(),
         "created": int(time.time()),
         "enabled": True,
         "expires": None,
diff --git a/up.sh b/up.sh
index f8a3e99..92a98fe 100755
--- a/up.sh
+++ b/up.sh
@@ -95,12 +95,10 @@ else
     && echo "up.sh: warning — UI_TLS is set but the UI is serving plain http (no certificate; see make ui-logs)" >&2
 fi
 
-# The UI mints the bearer token that gates its OpenAI proxy; handing the same
-# token to the model keeps the model's own port from being open tokenless,
-# exactly as a launch from the UI would. state.json exists once the app has
-# imported, which the readiness probe above has already proven.
-TOKEN="$(python3 -c "import json;print(json.load(open('ui/data/state.json'))['api_token'])" 2>/dev/null || true)"
-[[ -n "$TOKEN" ]] || echo "up.sh: warning — could not read the UI token; the model port will not be gated" >&2
+# The model's port takes the UI's internal upstream_key (api_token on a UI still
+# on the old code), so clients reach it only through the token-gated proxy.
+# state.json exists once the app has imported, as the probe above proved.
+TOKEN="$(python3 -c "import json;s=json.load(open('ui/data/state.json'));print(s.get('upstream_key') or s.get('api_token') or '')" 2>/dev/null || true)"
 
 # ── 3. the model ────────────────────────────────────────────────────────────
 # Only an EXPLICIT MODEL= switches what is served. A bare `make` re-run must not
@@ -117,6 +115,11 @@ if [[ "$running_key" == "$MODEL" && "$running_state" == "true" ]]; then
   step "Model '$MODEL' already running — leaving it alone"
   [[ -z "$MODEL_EXPLICIT" ]] && echo "    (switch with: make up MODEL=<key>; keys: make list)"
 else
+  # Never start a tokenless model: without a key its port is open to anyone.
+  if [[ -z "$TOKEN" && -z "${VLLM_API_KEY:-}" ]]; then
+    echo "up.sh: could not read the model key from ui/data/state.json; restart the UI (make ui) and re-run" >&2
+    exit 1
+  fi
   step "Starting model '$MODEL'"
   echo "    first run for a model downloads its weights, and a llama.cpp-backed"
   echo "    one also compiles its image (~20 min) — later runs skip both."
~~~~

Run: `make test-ui`, then `bash -n up.sh`, then the host check:
~~~~bash
line=$(grep '^TOKEN=' up.sh); d=$(mktemp -d ~/.cache/rtx5090-vllm/uptest.XXXX); mkdir -p $d/ui/data; cd $d
for st in '{"upstream_key":"UK","api_token":"OLD"}' '{"api_token":"OLD"}' '{"session_secret":"s"}' missing; do
  rm -f ui/data/state.json; [[ $st != missing ]] && echo "$st" > ui/data/state.json
  eval "$line"; echo "$st -> TOKEN='$TOKEN'"; done; cd ~ && rm -rf "$d"
~~~~
Expected: `Ran 62 tests in 0.25s` / `OK`; then
~~~~
{"upstream_key":"UK","api_token":"OLD"} -> TOKEN='UK'
{"api_token":"OLD"} -> TOKEN='OLD'
{"session_secret":"s"} -> TOKEN=''
missing -> TOKEN=''
~~~~

Step 3: commit
~~~~bash
git add ui/tests/test_api.py
git -c user.name=Pau -c user.email=pau@dabax.net commit \
  -m "feat(ui): manage API tokens from /api/tokens; launch models with the upstream key" \
  -m "Session-gated create, list, show, edit, rotate and delete, plus hourly usage
and the request log. /api/token and /api/token/renew are removed. UI and make
launches hand the model upstream_key; up.sh falls back to api_token for a UI
on the old code and refuses to start a tokenless model." \
  -- ui/app.py ui/tokens.py ui/tests/test_api.py up.sh
~~~~

Interfaces this task provides (used by Task 5): `GET /api/tokens` → `{tokens: [{id, name, created, enabled, expires, tz, windows, rate_per_min, max_concurrent, quota, note, prefix, status, tz_error, in_flight, usage{requests, ok, errors, denied, prompt_tokens, completion_tokens, last_used, last_ip, last_ua}, usage_24h{requests, tokens}, quota_used, quota_resets}], timezones: [...]}`; `POST /api/tokens` → full token with `secret`; `GET /api/tokens/{id}/secret` → `{secret}`; `PATCH /api/tokens/{id}`; `POST /api/tokens/{id}/rotate` → `{secret}`; `DELETE /api/tokens/{id}`; `GET /api/tokens/usage?range=24h|7d|30d[&token=]` → `{buckets: [[hour, req, prompt, completion], ...]}`; `GET /api/tokens/requests?[token=&]limit=1..1000` → `{requests: [...]}`. Errors are `{"detail": "<field>: <message>"}`.

### Task 5: Tokens tab (frontend)
Model: standard   Repo: /path/to/rtx5090-vllm   Files: `ui/static/index.html`, `ui/static/app.js`, `ui/static/style.css`
Goal: Goal 3 / spec "Frontend: Tokens tab" (table, form with window presets, usage charts on the existing SVG `drawChart`, request log), the "Rendering" rule (API values only through `textContent`/`setAttribute`), the API access panel change; AC9's and AC11's browser halves are the controller's Playwright run.
Patch: .delivery/2026-12-14-api-tokens/patches/task-5.patch

Notes:
- All new DOM goes through `el()`, which sets text with `textContent` and attributes with `setAttribute`; the tab adds no `innerHTML`. `drawChart` (existing) still builds its SVG with `innerHTML`, but the Tokens tab feeds it only `Number(...)`-coerced bucket values and locally formatted dates; it gains an optional `def.fmtTs` so 7 d / 30 d axes show dates.
- Status badges are `pill` + text, never color alone; the quota bar is `role="meter"` with `aria-valuenow`.
- Times use a text `HH:MM` input, since `<input type=time>` cannot hold `24:00`.
- `docs/images/ui-api-access.png` still shows the removed token row; re-capture it during the controller's Playwright run (anonymized as the CLAUDE.md conventions require).

Step 1: no unit test (vanilla JS, no build step). The browser checks are AC9 (hostile path renders as literal text) and AC11, done by the controller.

Step 2: implement
~~~~diff
diff --git a/ui/static/app.js b/ui/static/app.js
index 191b989..9be10f5 100644
--- a/ui/static/app.js
+++ b/ui/static/app.js
@@ -14,8 +14,6 @@ let modelsCache = [];
 let runningKey = null;
 let launching = false;
 let logSource = null;        // EventSource when following logs
-let tokenVisible = false;
-let tokenValue = null;
 let apiBase = location.origin + "/v1";   // overridden by UI_DOMAIN via /api/state
 let browsingAvailable = false;           // obscura image present (from /api/state)
 let pythonAvailable = false;             // vllm-pysandbox image present
@@ -62,7 +60,8 @@ async function showMain() {
   $("main").hidden = false;
   $("api-url").textContent = apiBase;
   loadChats(); renderConvList(); renderMessages(); bindSettings();
-  await Promise.all([loadModels(), loadTokenMasked(), loadBind()]);
+  renderCurl();
+  await Promise.all([loadModels(), loadBind()]);
   pollState();
 }
 
@@ -103,7 +102,7 @@ async function pollState() {
   if (st.api_base && st.api_base !== apiBase) {
     apiBase = st.api_base;
     $("api-url").textContent = apiBase;
-    renderToken();
+    renderCurl();
   }
   browsingAvailable = !!st.browsing_available;
   pythonAvailable = !!st.python_available;
@@ -514,24 +513,16 @@ $("follow-btn").addEventListener("click", () => {
   btn.textContent = "Stop following";
 });
 
-// ─── token panel ───────────────────────────────────────────────────────────
+// ─── API access panel ──────────────────────────────────────────────────────
 
-function renderToken() {
-  $("token-value").textContent = tokenVisible && tokenValue
-    ? tokenValue : "••••••••••••••••••••";
-  $("token-show").textContent = tokenVisible ? "Hide" : "Show";
+function renderCurl() {
   $("curl-example").textContent =
     `curl ${apiBase}/chat/completions \\\n` +
-    `  -H "Authorization: Bearer ${tokenVisible && tokenValue ? tokenValue : "<token>"}" \\\n` +
+    `  -H "Authorization: Bearer <token>" \\\n` +
     `  -H "Content-Type: application/json" \\\n` +
     `  -d '{"model":"default","messages":[{"role":"user","content":"hi"}]}'`;
 }
 
-async function loadTokenMasked() {
-  tokenValue = (await api("/api/token")).token;
-  renderToken();
-}
-
 // ─── serving bind ──────────────────────────────────────────────────────────
 
 async function loadBind() {
@@ -581,38 +572,24 @@ $("url-copy").addEventListener("click", async () => {
   setTimeout(() => { $("url-copy").textContent = "Copy URL"; }, 1200);
 });
 
-$("token-show").addEventListener("click", () => {
-  tokenVisible = !tokenVisible;
-  renderToken();
-});
-
-$("token-copy").addEventListener("click", async () => {
-  await copyText(tokenValue);
-  $("token-copy").textContent = "Copied!";
-  setTimeout(() => { $("token-copy").textContent = "Copy"; }, 1200);
-});
-
-$("token-renew").addEventListener("click", async () => {
-  if (!confirm("Renew the API token? Every client using the old token stops working immediately. " +
-               "The model's direct port keeps the old token until the next model start.")) return;
-  tokenValue = (await api("/api/token/renew")).token;
-  tokenVisible = true;
-  renderToken();
-});
+$("open-tokens").addEventListener("click", () => showTab("tokens"));
 
 // ─── tabs ──────────────────────────────────────────────────────────────────
 
 function showTab(name) {
-  for (const t of ["manage", "monitor", "chat"]) {
+  for (const t of ["manage", "monitor", "tokens", "chat"]) {
     $(`tab-${t}`).hidden = t !== name;
     $(`tab-btn-${t}`).classList.toggle("active", t === name);
   }
   if (name === "chat") { renderChatHeader(); $("chat-input").focus(); }
   if (name === "monitor") pollHistory();
   else stopHistory();
+  if (name === "tokens") pollTokens();
+  else stopTokens();
 }
 $("tab-btn-manage").addEventListener("click", () => showTab("manage"));
 $("tab-btn-monitor").addEventListener("click", () => showTab("monitor"));
+$("tab-btn-tokens").addEventListener("click", () => showTab("tokens"));
 $("tab-btn-chat").addEventListener("click", () => showTab("chat"));
 
 // ─── monitor: history charts ───────────────────────────────────────────────
@@ -667,6 +644,7 @@ function chartTooltip() {
 }
 
 function drawChart(def, samples, interval) {
+  const clock = def.fmtTs || fmtClock;
   const W = 600, H = 150, padL = 44, padR = 10, padT = 8, padB = 20;
   const card = document.createElement("div");
   card.className = "chart-card";
@@ -716,8 +694,8 @@ function drawChart(def, samples, interval) {
     inner += `<line x1="${padL}" y1="${gy}" x2="${W - padR}" y2="${gy}" class="grid"/>` +
              `<text x="${padL - 6}" y="${gy + 3.5}" class="tick" text-anchor="end">${fmt(val, val >= 100 ? 0 : 1)}</text>`;
   }
-  inner += `<text x="${padL}" y="${H - 5}" class="tick">${fmtClock(t0)}</text>` +
-           `<text x="${W - padR}" y="${H - 5}" class="tick" text-anchor="end">${fmtClock(t1)}</text>`;
+  inner += `<text x="${padL}" y="${H - 5}" class="tick">${clock(t0)}</text>` +
+           `<text x="${W - padR}" y="${H - 5}" class="tick" text-anchor="end">${clock(t1)}</text>`;
   // series: break the line where samples are missing or far apart
   let seg = [];
   const segs = [];
@@ -758,7 +736,7 @@ function drawChart(def, samples, interval) {
     hdot.setAttribute("cx", x(best[0])); hdot.setAttribute("cy", y(best[1]));
     hdot.removeAttribute("visibility");
     tip.hidden = false;
-    tip.textContent = `${fmt(best[1])} ${def.unit} · ${fmtClock(best[0])}`;
+    tip.textContent = `${fmt(best[1])} ${def.unit} · ${clock(best[0])}`;
     tip.style.left = `${e.clientX + 12}px`;
     tip.style.top = `${e.clientY - 28}px`;
   });
@@ -791,6 +769,356 @@ function stopHistory() {
   historyTimer = null;
 }
 
+// ─── tokens tab ────────────────────────────────────────────────────────────
+// Every API value reaches the DOM through textContent or setAttribute (el()
+// below): names, notes, paths and IPs are attacker-influenced text.
+
+let tokensTimer = null;
+let tokenList = [];
+let timezones = ["UTC"];
+let usageRange = "24h";
+let editingId = null;           // null = the form creates a token
+
+const STATUS_PILL = {
+  active: ["pill-ok", "active"],
+  disabled: ["pill-off", "disabled"],
+  expired: ["pill-bad", "expired"],
+  outside_hours: ["pill-busy", "outside hours"],
+  quota_exhausted: ["pill-bad", "quota exhausted"],
+};
+const DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
+const WEEKDAYS = [0, 1, 2, 3, 4];
+const PRESETS = {
+  always: null,
+  weekends: [{ days: [5, 6], start: "00:00", end: "24:00" }],
+  weekdays: [{ days: WEEKDAYS, start: "00:00", end: "24:00" }],
+  evenings: [{ days: WEEKDAYS, start: "18:00", end: "21:00" }],
+};
+
+function el(tag, attrs = {}, ...children) {
+  const n = document.createElement(tag);
+  for (const [k, v] of Object.entries(attrs)) {
+    if (k === "text") n.textContent = v;
+    else if (k.startsWith("on")) n.addEventListener(k.slice(2), v);
+    else n.setAttribute(k, v);
+  }
+  for (const c of children) if (c != null) n.append(c);
+  return n;
+}
+
+function fmtCount(n) {
+  if (n >= 1e9) return `${+(n / 1e9).toFixed(1)}B`;
+  if (n >= 1e6) return `${+(n / 1e6).toFixed(1)}M`;
+  if (n >= 1e3) return `${+(n / 1e3).toFixed(1)}K`;
+  return String(n);
+}
+
+function fmtAgo(ts) {
+  if (!ts) return "never";
+  const s = Math.max(0, Date.now() / 1000 - ts);
+  if (s < 60) return "just now";
+  if (s < 3600) return `${Math.floor(s / 60)} min ago`;
+  if (s < 86400) return `${Math.floor(s / 3600)} h ago`;
+  return `${Math.floor(s / 86400)} d ago`;
+}
+
+const fmtDate = (ts) => new Date(ts * 1000).toISOString().slice(0, 10);
+
+function presetOf(windows) {
+  const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);
+  for (const [k, v] of Object.entries(PRESETS))
+    if (k !== "always" && same(windows, v)) return k;
+  return windows && windows.length ? "custom" : "always";
+}
+
+function restrictionSummary(t) {
+  const parts = [];
+  const p = presetOf(t.windows);
+  if (p === "custom") parts.push(t.windows.map((w) =>
+    `${w.days.map((d) => DAYS[d]).join(",")} ${w.start}–${w.end}`).join("; ") + ` ${t.tz}`);
+  else if (p !== "always") parts.push({ weekends: "Weekends", weekdays: "Weekdays",
+    evenings: "Weekday evenings 18–21" }[p] + ` ${t.tz}`);
+  if (t.rate_per_min) parts.push(`${t.rate_per_min}/min`);
+  if (t.max_concurrent) parts.push(`${t.max_concurrent} concurrent`);
+  if (t.quota) parts.push(`${fmtCount(t.quota.tokens)} tokens/${t.quota.period}`);
+  if (t.expires != null) parts.push(`expires ${fmtDate(t.expires)}`);
+  return parts.length ? parts.join(" · ") : "no restrictions";
+}
+
+async function secretOf(id) {
+  return (await api(`/api/tokens/${encodeURIComponent(id)}/secret`)).secret;
+}
+
+function showSecret(title, secret) {
+  $("tok-created-title").textContent = title;
+  $("tok-created-secret").textContent = secret;
+  $("tok-created").hidden = false;
+}
+
+function tokenRow(t) {
+  const [cls, label] = STATUS_PILL[t.status] || ["pill-off", t.status];
+  const secretCode = el("code", { class: "tok-prefix", text: `${t.prefix}…` });
+  let shown = false;
+  const showBtn = el("button", { class: "btn ghost small-btn", text: "Show", onclick: async () => {
+    shown = !shown;
+    secretCode.textContent = shown ? await secretOf(t.id) : `${t.prefix}…`;
+    showBtn.textContent = shown ? "Hide" : "Show";
+  } });
+  const copyBtn = el("button", { class: "btn ghost small-btn", text: "Copy", onclick: async () => {
+    await copyText(await secretOf(t.id));
+    copyBtn.textContent = "Copied!";
+    setTimeout(() => { copyBtn.textContent = "Copy"; }, 1200);
+  } });
+  const u = t.usage || {};
+  const day = t.usage_24h || {};
+  const use = el("td", {},
+    el("div", { text: `${fmtCount(day.requests || 0)} req · ${fmtCount(day.tokens || 0)} tok` }));
+  if (t.quota) {
+    const pct = Math.min(100, Math.round(100 * t.quota_used / t.quota.tokens));
+    const bar = el("div", { class: "quota-bar", role: "meter", "aria-valuemin": "0",
+      "aria-valuemax": "100", "aria-valuenow": String(pct),
+      "aria-label": `quota ${pct}% used`, title: `${fmtCount(t.quota_used)} of ${fmtCount(t.quota.tokens)} this ${t.quota.period}` },
+      el("div", { class: "quota-fill" }));
+    bar.firstChild.style.width = `${pct}%`;
+    use.append(bar);
+  }
+  const name = el("td", {}, el("div", { class: "tok-name", text: t.name }),
+    el("div", { class: "row" }, secretCode, showBtn, copyBtn));
+  if (t.note) name.append(el("div", { class: "muted small-note", text: t.note }));
+  const status = el("td", {}, el("span", { class: `pill ${cls}`, text: label }));
+  if (t.tz_error) status.append(el("div", { class: "error", text: `timezone ${t.tz} does not load` }));
+  const act = (text, fn, danger) => el("button",
+    { class: `btn ${danger ? "danger" : "ghost"} small-btn`, text, onclick: fn });
+  return el("tr", {}, name, status,
+    el("td", { class: "small-cell", text: restrictionSummary(t) }),
+    use,
+    el("td", { class: "small-cell", text: u.last_used ? `${fmtAgo(u.last_used)} · ${u.last_ip}` : "never" }),
+    el("td", { class: "tok-actions" },
+      act("Edit", () => openForm(t)),
+      act(t.enabled ? "Disable" : "Enable", () => patchToken(t.id, { enabled: !t.enabled })),
+      act("Rotate", async () => {
+        if (!confirm(`Rotate "${t.name}"? The old secret stops working at once.`)) return;
+        const r = await api(`/api/tokens/${encodeURIComponent(t.id)}/rotate`, { method: "POST" });
+        showSecret(`New secret for "${t.name}"`, r.secret);
+        loadTokens();
+      }),
+      act("Delete", async () => {
+        if (!confirm(`Delete "${t.name}"? Its secret stops working at once and its usage is deleted.`)) return;
+        await api(`/api/tokens/${encodeURIComponent(t.id)}`, { method: "DELETE" });
+        loadTokens();
+      }, true)));
+}
+
+async function patchToken(id, body) {
+  try {
+    await api(`/api/tokens/${encodeURIComponent(id)}`, { method: "PATCH", body: JSON.stringify(body) });
+  } catch (e) { alert(`Not saved: ${e.message}`); }
+  loadTokens();
+}
+
+async function loadTokens() {
+  let r;
+  try { r = await api("/api/tokens"); } catch { return; }
+  tokenList = r.tokens || [];
+  timezones = r.timezones || ["UTC"];
+  const rows = $("tok-rows");
+  rows.textContent = "";
+  for (const t of tokenList) rows.append(tokenRow(t));
+  $("tok-empty").hidden = tokenList.length > 0;
+  const sel = $("usage-token");
+  const keep = sel.value;
+  sel.textContent = "";
+  sel.append(el("option", { value: "", text: "All tokens" }));
+  for (const t of tokenList) sel.append(el("option", { value: t.id, text: t.name }));
+  sel.value = tokenList.some((t) => t.id === keep) ? keep : "";
+}
+
+// ── usage charts + request log ──
+
+async function loadUsage() {
+  const tok = $("usage-token").value;
+  const q = `range=${usageRange}` + (tok ? `&token=${encodeURIComponent(tok)}` : "");
+  let r;
+  try { r = await api(`/api/tokens/usage?${q}`); } catch { return; }
+  const samples = (r.buckets || []).map(([h, req, p, c]) =>
+    ({ ts: Number(h), requests: Number(req), tokens: Number(p) + Number(c) }));
+  const when = usageRange === "24h" ? fmtClock
+    : (ts) => new Date(ts * 1000).toLocaleDateString([], { month: "short", day: "numeric" });
+  const grid = $("usage-charts");
+  grid.textContent = "";
+  grid.append(drawChart({ key: "requests", title: "Requests per hour", unit: "", fmtTs: when }, samples, 3600),
+              drawChart({ key: "tokens", title: "LLM tokens per hour", unit: "tok", fmtTs: when }, samples, 3600));
+}
+
+async function loadRequests() {
+  const tok = $("usage-token").value;
+  let r;
+  try { r = await api("/api/tokens/requests?limit=200" + (tok ? `&token=${encodeURIComponent(tok)}` : "")); }
+  catch { return; }
+  const names = Object.fromEntries(tokenList.map((t) => [t.id, t.name]));
+  const rows = $("req-rows");
+  rows.textContent = "";
+  for (const e of r.requests || []) {
+    const toks = e.prompt + e.completion;
+    rows.append(el("tr", {},
+      el("td", { text: new Date(e.ts * 1000).toLocaleString() }),
+      el("td", { text: e.token_id ? (names[e.token_id] || e.token_id) : "unknown token" }),
+      el("td", { class: "req-path", text: `${e.method} ${e.path}` }),
+      el("td", { text: String(e.status) }),
+      el("td", { text: toks ? (e.estimated ? `~${fmtCount(toks)}` : fmtCount(toks)) : "—",
+                 title: e.estimated ? "estimated: the engine reported no usage" : "" }),
+      el("td", { text: `${e.ms} ms` }),
+      el("td", { text: e.ip || "—" }),
+      el("td", { text: e.reason || "" })));
+  }
+  $("req-empty").hidden = (r.requests || []).length > 0;
+}
+
+async function pollTokens() {
+  clearTimeout(tokensTimer);
+  await loadTokens();
+  await Promise.all([loadUsage(), loadRequests()]);
+  if (!$("tab-tokens").hidden) tokensTimer = setTimeout(pollTokens, 10000);
+}
+
+function stopTokens() {
+  clearTimeout(tokensTimer);
+  tokensTimer = null;
+}
+
+for (const b of document.querySelectorAll("#usage-range button")) {
+  b.addEventListener("click", () => {
+    usageRange = b.dataset.range;
+    for (const o of document.querySelectorAll("#usage-range button"))
+      o.setAttribute("aria-pressed", String(o === b));
+    loadUsage();
+  });
+}
+$("usage-token").addEventListener("change", () => { loadUsage(); loadRequests(); });
+
+// ── create / edit form ──
+
+function windowRow(w) {
+  const row = el("div", { class: "win-row" });
+  for (let d = 0; d < 7; d++) {
+    const chip = el("button", { type: "button", class: "btn ghost small-btn day-chip",
+      "aria-pressed": String(w.days.includes(d)), text: DAYS[d] });
+    chip.addEventListener("click", () => {
+      chip.setAttribute("aria-pressed", String(chip.getAttribute("aria-pressed") !== "true"));
+      $("tf-preset").value = "custom";
+    });
+    row.append(chip);
+  }
+  const time = (v, label) => el("input", { class: "win-time", value: v, placeholder: "HH:MM",
+    maxlength: "5", "aria-label": label, oninput: () => { $("tf-preset").value = "custom"; } });
+  row.append(time(w.start, "from"), el("span", { class: "muted", text: "–" }), time(w.end, "to"),
+    el("button", { type: "button", class: "btn ghost small-btn", text: "Remove",
+      onclick: () => { row.remove(); $("tf-preset").value = "custom"; } }));
+  return row;
+}
+
+function setWindows(windows) {
+  const box = $("tf-windows");
+  box.textContent = "";
+  for (const w of windows || []) box.append(windowRow(w));
+}
+
+function readWindows() {
+  const out = [];
+  for (const row of $("tf-windows").children) {
+    const days = [...row.querySelectorAll(".day-chip")]
+      .map((c, i) => c.getAttribute("aria-pressed") === "true" ? i : -1).filter((i) => i >= 0);
+    const [start, end] = [...row.querySelectorAll(".win-time")].map((i) => i.value.trim());
+    out.push({ days, start, end });
+  }
+  return out.length ? out : null;
+}
+
+function toLocalInput(ts) {
+  const d = new Date(ts * 1000);
+  return new Date(d.getTime() - d.getTimezoneOffset() * 60000).toISOString().slice(0, 16);
+}
+
+function openForm(t) {
+  editingId = t ? t.id : null;
+  $("tf-title").textContent = t ? `Edit "${t.name}"` : "New token";
+  $("tf-error").textContent = "";
+  const sel = $("tf-tz");
+  sel.textContent = "";
+  for (const z of timezones) sel.append(el("option", { value: z, text: z }));
+  const browserTz = Intl.DateTimeFormat().resolvedOptions().timeZone;
+  sel.value = t ? t.tz : (timezones.includes(browserTz) ? browserTz : "UTC");
+  $("tf-name").value = t ? t.name : "";
+  $("tf-note").value = t ? t.note : "";
+  $("tf-never").checked = !t || t.expires == null;
+  $("tf-expires").value = t && t.expires != null ? toLocalInput(t.expires) : "";
+  $("tf-expires").disabled = $("tf-never").checked;
+  $("tf-preset").value = presetOf(t ? t.windows : null);
+  setWindows(t ? t.windows : null);
+  $("tf-rate").value = t && t.rate_per_min ? t.rate_per_min : "";
+  $("tf-conc").value = t && t.max_concurrent ? t.max_concurrent : "";
+  $("tf-quota").value = t && t.quota ? t.quota.tokens : "";
+  $("tf-period").value = t && t.quota ? t.quota.period : "day";
+  $("tok-form").hidden = false;
+  $("tf-name").focus();
+}
+
+const intOrNull = (v) => (v.trim() === "" ? null : Number(v));
+
+$("tf-never").addEventListener("change", () => { $("tf-expires").disabled = $("tf-never").checked; });
+$("tf-preset").addEventListener("change", () => {
+  const p = $("tf-preset").value;
+  if (p !== "custom") setWindows(PRESETS[p]);
+  else if (!$("tf-windows").children.length)
+    setWindows([{ days: WEEKDAYS, start: "09:00", end: "17:00" }]);
+});
+$("tf-add-window").addEventListener("click", () => {
+  $("tf-windows").append(windowRow({ days: [], start: "09:00", end: "17:00" }));
+  $("tf-preset").value = "custom";
+});
+$("tf-cancel").addEventListener("click", () => { $("tok-form").hidden = true; });
+$("tok-new").addEventListener("click", () => openForm(null));
+$("tok-created-copy").addEventListener("click", async () => {
+  await copyText($("tok-created-secret").textContent);
+  $("tok-created-copy").textContent = "Copied!";
+  setTimeout(() => { $("tok-created-copy").textContent = "Copy"; }, 1200);
+});
+$("tok-created-close").addEventListener("click", () => {
+  $("tok-created").hidden = true;
+  $("tok-created-secret").textContent = "";
+});
+
+$("tok-form").addEventListener("submit", async (e) => {
+  e.preventDefault();
+  const quota = intOrNull($("tf-quota").value);
+  let expires = null;
+  if (!$("tf-never").checked) {
+    const ms = new Date($("tf-expires").value).getTime();
+    if (Number.isNaN(ms)) { $("tf-error").textContent = "expires: pick a date and time, or never"; return; }
+    expires = Math.floor(ms / 1000);
+  }
+  const body = {
+    name: $("tf-name").value, note: $("tf-note").value, tz: $("tf-tz").value, expires,
+    windows: readWindows(),
+    rate_per_min: intOrNull($("tf-rate").value),
+    max_concurrent: intOrNull($("tf-conc").value),
+    quota: quota === null ? null : { period: $("tf-period").value, tokens: quota },
+  };
+  try {
+    if (editingId) {
+      await api(`/api/tokens/${encodeURIComponent(editingId)}`, { method: "PATCH", body: JSON.stringify(body) });
+    } else {
+      const t = await api("/api/tokens", { method: "POST", body: JSON.stringify(body) });
+      showSecret(`Secret for "${t.name}"`, t.secret);
+    }
+  } catch (err) {
+    $("tf-error").textContent = err.message;
+    return;
+  }
+  $("tok-form").hidden = true;
+  loadTokens();
+});
+
 // markdown renderer + copyText live in md.js (shared with the public
 // share viewer page)
 
diff --git a/ui/static/index.html b/ui/static/index.html
index 2765faa..90682e0 100644
--- a/ui/static/index.html
+++ b/ui/static/index.html
@@ -26,6 +26,7 @@
       <nav class="tabs">
         <button id="tab-btn-manage" class="tab active">Manage</button>
         <button id="tab-btn-monitor" class="tab">Monitor</button>
+        <button id="tab-btn-tokens" class="tab">Tokens</button>
         <button id="tab-btn-chat" class="tab">Chat</button>
       </nav>
       <div id="status-pill" class="pill pill-off">no model</div>
@@ -59,22 +60,19 @@
           <code id="api-url" class="token api-url"></code>
           <button id="url-copy" class="btn small-btn">Copy URL</button>
         </div>
-        <p>Bearer token (send as <code>Authorization: Bearer …</code>).
-          Renewing invalidates the old token immediately:</p>
         <div class="row token-row">
-          <code id="token-value" class="token">••••••••••••••••••••</code>
-          <button id="token-show" class="btn ghost small-btn">Show</button>
-          <button id="token-copy" class="btn small-btn">Copy</button>
-          <button id="token-renew" class="btn danger small-btn">Renew</button>
+          <p class="spacer">Clients send an API token as <code>Authorization: Bearer …</code>.
+            Each token has its own restrictions and usage.</p>
+          <button id="open-tokens" class="btn small-btn">Manage tokens</button>
         </div>
         <pre class="log small" id="curl-example"></pre>
         <div class="bind-block">
           <h3>Model serving bind</h3>
           <p class="muted small-note">Where the vLLM container listens.
             Applies on the next model start. Wherever it binds, the model
-            port requires the same bearer token as the proxy (only
-            <code>/health</code> and <code>/metrics</code> stay open).
-            A renewed token reaches this port on the next model start.</p>
+            port accepts only the UI's internal key, so clients go through
+            the token-gated endpoint above (only <code>/health</code> and
+            <code>/metrics</code> stay open).</p>
           <div class="row bind-row">
             <select id="bind-host"></select>
             <input id="bind-port" type="number" min="1" max="65535" placeholder="port">
@@ -131,6 +129,93 @@
     </section>
   </main>
 
+  <!-- tokens tab -->
+  <main id="tab-tokens" hidden>
+    <section>
+      <div class="row">
+        <h2>API tokens</h2>
+        <div class="spacer"></div>
+        <button id="tok-new" class="btn small-btn">New token</button>
+      </div>
+      <div id="tok-created" class="card tok-created" hidden>
+        <p id="tok-created-title"></p>
+        <div class="row token-row">
+          <code id="tok-created-secret" class="token"></code>
+          <button id="tok-created-copy" class="btn small-btn">Copy</button>
+          <button id="tok-created-close" class="btn ghost small-btn">Done</button>
+        </div>
+        <p class="muted small-note">Show and Copy in the table fetch it again later.</p>
+      </div>
+      <form id="tok-form" class="card tok-form" hidden>
+        <h3 id="tf-title">New token</h3>
+        <div class="field"><label for="tf-name">Name</label>
+          <input id="tf-name" maxlength="64" required></div>
+        <div class="field"><label for="tf-note">Note</label>
+          <input id="tf-note" maxlength="500" placeholder="(optional)"></div>
+        <div class="field"><label for="tf-expires">Expires</label>
+          <input id="tf-expires" type="datetime-local">
+          <label class="inline-check"><input id="tf-never" type="checkbox"> never</label></div>
+        <div class="field"><label for="tf-tz">Timezone</label>
+          <select id="tf-tz"></select></div>
+        <div class="field"><label for="tf-preset">Allowed hours</label>
+          <select id="tf-preset">
+            <option value="always">Always</option>
+            <option value="weekends">Weekends</option>
+            <option value="weekdays">Weekdays</option>
+            <option value="evenings">Weekday evenings 18:00–21:00</option>
+            <option value="custom">Custom</option>
+          </select>
+          <button id="tf-add-window" type="button" class="btn ghost small-btn">Add window</button></div>
+        <div id="tf-windows" class="win-list"></div>
+        <div class="field"><label for="tf-rate">Requests / minute</label>
+          <input id="tf-rate" type="number" min="1" max="10000" placeholder="no limit"></div>
+        <div class="field"><label for="tf-conc">Max concurrent</label>
+          <input id="tf-conc" type="number" min="1" max="64" placeholder="no limit"></div>
+        <div class="field"><label for="tf-quota">Token quota</label>
+          <input id="tf-quota" type="number" min="1" placeholder="no quota">
+          <select id="tf-period" aria-label="quota period">
+            <option value="day">per day</option>
+            <option value="month">per month</option>
+          </select></div>
+        <div class="row">
+          <button type="submit" class="btn small-btn">Save</button>
+          <button id="tf-cancel" type="button" class="btn ghost small-btn">Cancel</button>
+          <span id="tf-error" class="error"></span>
+        </div>
+      </form>
+      <div class="card table-card">
+        <table class="tok-table">
+          <thead><tr><th>Name</th><th>Status</th><th>Restrictions</th><th>Last 24 h</th>
+            <th>Last used</th><th></th></tr></thead>
+          <tbody id="tok-rows"></tbody>
+        </table>
+        <p id="tok-empty" class="muted" hidden>No tokens yet.</p>
+      </div>
+    </section>
+
+    <section>
+      <h2>Usage</h2>
+      <div class="row usage-controls">
+        <div id="usage-range" class="row">
+          <button class="btn ghost small-btn" data-range="24h" aria-pressed="true">24 h</button>
+          <button class="btn ghost small-btn" data-range="7d" aria-pressed="false">7 d</button>
+          <button class="btn ghost small-btn" data-range="30d" aria-pressed="false">30 d</button>
+        </div>
+        <select id="usage-token" aria-label="token"></select>
+      </div>
+      <div id="usage-charts" class="charts-grid"></div>
+      <h3>Recent requests</h3>
+      <div class="card table-card">
+        <table class="tok-table">
+          <thead><tr><th>Time</th><th>Token</th><th>Request</th><th>Status</th>
+            <th>Tokens</th><th>Duration</th><th>IP</th><th>Denied</th></tr></thead>
+          <tbody id="req-rows"></tbody>
+        </table>
+        <p id="req-empty" class="muted" hidden>No requests since the UI started.</p>
+      </div>
+    </section>
+  </main>
+
   <!-- chat tab -->
   <div id="tab-chat" class="chat-layout" hidden>
     <aside class="chat-side">
diff --git a/ui/static/style.css b/ui/static/style.css
index 57fd9e6..250f7f6 100644
--- a/ui/static/style.css
+++ b/ui/static/style.css
@@ -645,3 +645,42 @@ main { max-width: 1100px; margin: 0 auto; padding: 4px 24px 72px; }
   .vram-fill { transition: none; }
   .pill-busy::before, .msg .bubble.streaming::after { animation: none; }
 }
+
+/* ─── tokens tab ─── */
+.table-card { overflow-x: auto; padding: 6px 10px; }
+.tok-table { width: 100%; border-collapse: collapse; font: 12px/1.45 var(--mono); }
+.tok-table th {
+  text-align: left;
+  font: 600 9.5px/1.3 var(--mono);
+  letter-spacing: .1em;
+  text-transform: uppercase;
+  color: var(--ink-faint);
+  padding: 6px 8px;
+  border-bottom: 1px solid var(--line);
+}
+.tok-table td { padding: 8px; border-bottom: 1px solid var(--line-soft); vertical-align: top; }
+.tok-table tr:last-child td { border-bottom: none; }
+.tok-name { font-weight: 700; color: var(--ink); overflow-wrap: anywhere; }
+.tok-prefix { color: var(--amber); font-size: 11.5px; }
+.small-cell { color: var(--ink-mut); max-width: 260px; overflow-wrap: anywhere; }
+.req-path { max-width: 320px; overflow-wrap: anywhere; }
+.tok-actions { display: flex; flex-wrap: wrap; gap: 4px; justify-content: flex-end; }
+.quota-bar { height: 5px; margin-top: 6px; background: var(--bg2); border-radius: 1px; overflow: hidden; }
+.quota-fill { height: 100%; background: var(--amber); }
+.tok-form .field select { flex: 1; }
+.field label.inline-check { flex: none; text-transform: none; letter-spacing: 0; display: inline-flex; align-items: center; gap: 4px; font: 12px var(--mono); color: var(--ink-mut); }
+.win-list { margin: 0 0 8px 158px; display: flex; flex-direction: column; gap: 6px; }
+.win-row { display: flex; flex-wrap: wrap; align-items: center; gap: 4px; }
+.day-chip[aria-pressed="true"], #usage-range button[aria-pressed="true"] {
+  color: var(--amber-ink); background: var(--amber); border-color: var(--amber);
+}
+.win-time {
+  width: 64px; background: var(--bg-deep); color: var(--ink);
+  border: 1px solid var(--line); border-radius: 3px; padding: 5px 6px; font: 12px var(--mono);
+}
+.usage-controls { margin-bottom: 10px; }
+#usage-token {
+  background: var(--bg-deep); color: var(--ink); border: 1px solid var(--line);
+  border-radius: 3px; padding: 5px 8px; font: 12px var(--mono);
+}
+.tok-created { border-left: 3px solid var(--ok); }
~~~~

Run: `node --check ui/static/app.js && echo PARSE_OK`, then the ID cross-check below, then `make test-ui`
~~~~bash
cd ui/static && for id in $(grep -oE '\$\("[a-z0-9-]+"\)' app.js | sed -E 's/\$\("(.*)"\)/\1/' | sort -u); do
  grep -q "id=\"$id\"" index.html || echo "MISSING $id"; done
~~~~
Expected: `PARSE_OK`; no `MISSING` line; `Ran 62 tests` / `OK`.

Step 3: commit
~~~~bash
git -c user.name=Pau -c user.email=pau@dabax.net commit \
  -m "feat(ui): Tokens tab to manage API tokens and watch their usage" \
  -m "Token table with status, restrictions, 24 h usage, quota bar and actions;
a create/edit form with window presets; hourly request and token charts on the
existing SVG chart code; the recent-request log. API values reach the DOM only
through textContent and setAttribute. The API access panel links to the tab
instead of showing the single token." \
  -- ui/static/app.js ui/static/index.html ui/static/style.css
~~~~


### Task 6: documentation and stale comments
Model: fast   Repo: /path/to/rtx5090-vllm   Files: `README.md`, `CLAUDE.md`, `run.sh` (comment only), `ui/vllm_mgr.py` (comments only)
Goal: spec "Documentation and comments" (F18): README API access / security / `make` paragraphs, CLAUDE.md "Web UI" contracts (named tokens, `upstream_key`, non-byte-exact proxy, the three release sites, `serve.PEERS`, `make test-ui`), the `vllm_mgr.py` and `run.sh` comments that describe the shared token. (`app.py`, `state.py`, `up.sh` and `index.html` texts were updated with their code in Tasks 1, 3, 4 and 5.)
Patch: .delivery/2026-12-14-api-tokens/patches/task-6.patch

Step 1: no test.

Step 2: implement
~~~~diff
diff --git a/CLAUDE.md b/CLAUDE.md
index 1245f0b..fd9d76b 100644
--- a/CLAUDE.md
+++ b/CLAUDE.md
@@ -8,8 +8,11 @@ OpenAI-compatible API on `:8080`. `pi.models.json` is the model registry for the
 [pi coding agent](https://github.com/earendil-works/pi) so it can talk to that
 server.
 
-There is no build, no test suite, no linter — this repo is bash + JSON config.
-"Testing" means booting a model on the real GPU and hitting it with a request.
+There is no build and no linter — this repo is bash + JSON config plus the
+web UI. "Testing" a model means booting it on the real GPU and hitting it with
+a request. The UI's Python has unit tests: `make test-ui` runs them in a
+throwaway `vllm-ui` container (`--network none`, no docker socket,
+`VLLM_UI_DATA_DIR` pointed off `ui/data`). Never run them in the live `vllm-ui`.
 
 ## Commands
 
@@ -19,7 +22,9 @@ idempotent: already-running pieces are left alone — **including the model**.
 Only an explicit `MODEL=` switches what is served; a bare `make` keeps whatever
 the container holds (e.g. a model picked in the UI) and uses `DEFAULT_MODEL`
 (`qwen4-uncensored`) only when no model container exists. It also hands the model the
-UI's bearer token, so a `make`-launched model port is gated exactly like a
+UI's internal `upstream_key` (falling back to `api_token` for a UI on older
+code, and refusing to start a model with neither), so a `make`-launched model
+port is gated exactly like a
 UI-launched one.
 
 `up.sh`'s UI readiness probe must follow how the UI actually binds: it listens
@@ -63,6 +68,7 @@ benchmarks/security/bench.sh key ...  # security review + patch benchmark → be
 docker ps                            # healthy/unhealthy state of the `vllm` container
 ./run-ui.sh                          # web UI + token-gated OpenAI proxy on :8090
 ./stop-ui.sh | ./logs-ui.sh          # manage the vllm-ui container
+make test-ui                         # UI unit tests in a throwaway container
 ```
 
 Single-model verification (the closest thing to "running one test"):
@@ -187,8 +193,7 @@ differs from the other two in ways the stack absorbs:
 - It answers to **one** model name (`--alias` = the key) and 404s the rest, so
   `SERVED_ALIASES` cannot apply. run.sh stamps `vllm.served-model=<key>` and the
   UI proxy / `/api/chat` / the tool loop rewrite the body's `model` to it
-  (`_pin_model`; only for strict engines — everything else still streams
-  through byte-exact). `test-all-models.sh` and `bench-speed.sh` send the key.
+  (`_pin_payload`/`_pin_model`; only for strict engines). `test-all-models.sh` and `bench-speed.sh` send the key.
 - The key goes in only as `--api-key[-file]`: run.sh passes it as env
   `BASALT_API_KEY` (what the proxy and watchdog read back) and a `/bin/sh`
   wrapper entrypoint writes it to a 0600 file for `--api-key-file`, so it stays
@@ -285,8 +290,11 @@ externally (cron / systemd timer) — it is one-shot by design, do not loop it.
 FastAPI app + vanilla-JS frontend, run by `run-ui.sh` as container `vllm-ui`
 (`--network host`, docker socket + repo mounted at its identical host path,
 non-root). Password gate = `UI_PASSWORD` env; the OpenAI API is re-served at
-`:8090/v1` behind a single bearer token (state in `ui/data/state.json`,
-gitignored). The Monitor tab's history charts are fed by an in-memory 5s
+`:8090/v1` behind named API tokens (`ui/tokens.py`; tokens in
+`ui/data/state.json`, usage in `ui/data/usage.json`, both gitignored and 0600).
+Each token can carry an expiry, time windows, a rate limit, a concurrency cap
+and a daily or monthly LLM-token quota; the Tokens tab manages them through
+session-gated `/api/tokens*`. The Monitor tab's history charts are fed by an in-memory 5s
 sampler in `app.py` (`HISTORY` ring, last hour — cleared on UI restart by
 design). Chat web browsing (`ui/browse.py`): `/api/chat` with
 `"browsing": true` runs a server-side tool loop — `web_search`/`web_fetch`
@@ -313,10 +321,12 @@ Key contracts to preserve when editing:
   "Model serving bind", persisted as `serve_bind` in state): unset = pass no
   `HOST_IP`/`HOST_PORT` so run.sh applies `.env`; an explicit choice is passed
   as real env vars (which win over `.env`). Every UI launch also sets
-  `VLLM_API_KEY` to the UI's bearer token — run.sh forwards it into the
-  container, so the model's direct /v1 port is never tokenless wherever it
-  binds (/health + /metrics stay open; the proxy authenticates upstream with
-  the key from `docker inspect` Env, so token renewal never breaks it). The
+  `VLLM_API_KEY` to `upstream_key`, an internal key no client holds — run.sh
+  forwards it into the container, so the model's direct /v1 port is reachable
+  only through the proxy's token checks wherever it binds (/health + /metrics
+  stay open; the proxy authenticates upstream with the key from
+  `docker inspect` Env, so it also serves containers launched with another
+  key). The
   UI image ships `iproute2` because run.sh's `BIND_CIDR` path shells out to
   `ip`.
 - `ui/vllm_mgr.py` **structurally parses `run.sh`**: `select_model()`'s
@@ -330,6 +340,19 @@ Key contracts to preserve when editing:
 - The proxy derives the upstream address from `docker inspect vllm`
   (PortBindings, `0.0.0.0`→`127.0.0.1`), so it also serves models launched
   manually, wherever they bound.
+- The `/v1` proxy is **not** byte-exact for a POST whose body is a JSON
+  object: it parses the body once, rejects a non-boolean `stream` (400),
+  forwards `json.dumps` of it, asks streaming `/completions` and
+  `/chat/completions` for `include_usage` and strips that injected usage-only
+  chunk unless the client asked for it. Every other SSE event passes unchanged,
+  one whole event per write; upstream always gets `Accept-Encoding: identity`.
+- Each accepted `/v1` request holds one idempotent `release()` (in-flight
+  count, usage, log entry), called from the handler's guard, the body
+  generator's `finally` (no `await` there) and the response's `BackgroundTask`.
+  Keep all three when touching the proxy, or concurrency slots leak.
+- The client IP comes from `serve.PEERS` behind the TLS demux (serve.py
+  aliases itself as module `serve`, since it runs as `__main__`), else the TCP
+  peer; `X-Forwarded-For` is never read.
 
 ## Adding a new model
 
diff --git a/README.md b/README.md
index 3b1ff88..8cec606 100644
--- a/README.md
+++ b/README.md
@@ -45,7 +45,7 @@ Every model in the lineup has been booted and completion-tested on a real
 - **Docker** with the [NVIDIA Container Toolkit](https://docs.nvidia.com/datacenter/cloud-native/container-toolkit/latest/install-guide.html)
   (`--runtime nvidia --gpus all` must work).
 - **`curl`**, **`git`** and **`python3`** — `git` clones the llama.cpp fork for
-  `RUNTIME=llamacpp` models, `python3` reads the UI token and validates JSON.
+  `RUNTIME=llamacpp` models, `python3` reads the UI's model key and validates JSON.
 - **`jq`** for the test scripts (`test-chat.sh`, `bench-ctx.sh`).
 - **`hf` CLI** (`pip install "huggingface_hub[hf_xet]"`) for fast downloads —
   optional, a Docker-based fallback is built in.
@@ -84,7 +84,7 @@ healthcheck, and prints where everything is:
 ==> Up.
 
   web UI      : http://localhost:8090/
-  OpenAI API  : http://localhost:8090/v1   (bearer token — API access panel in the UI)
+  OpenAI API  : http://localhost:8090/v1   (bearer token — Tokens tab in the UI)
   model       : qwen4-uncensored
 ```
 
@@ -158,7 +158,7 @@ curl http://localhost:8080/v1/chat/completions \
 
 A dockerized management UI + authenticated API gateway. Switch models with a
 click, tune launch flags, watch live vLLM metrics/logs/GPU stats, and gate the
-OpenAI API behind a bearer token.
+OpenAI API behind named bearer tokens, each with its own limits and usage.
 
 `make` already started it. To manage it on its own:
 
@@ -167,22 +167,25 @@ OpenAI API behind a bearer token.
 make ui                      # build + start the vllm-ui container
 make ui-logs                 # follow its logs
 make ui-stop                 # stop it
+make test-ui                 # the UI's unit tests, in a throwaway container
 # open http://<host>:8090/  → log in with UI_PASSWORD
 ```
 
-The API access panel is the first thing shown: the OpenAI endpoint URL, the
-bearer token, and a copy-paste curl. Set `UI_DOMAIN` in `.env` (bare hostname,
+The API access panel is the first thing shown: the OpenAI endpoint URL, a
+copy-paste curl, and a link to the Tokens tab. Set `UI_DOMAIN` in `.env` (bare hostname,
 or a full `https://` origin when behind a TLS proxy) and the UI builds the
 displayed URL from it instead of the browser's address.
 
 ### A quick tour
 
-**Hand out one endpoint and one token.** The whole API surface is on the first
-screen: the URL to paste into any OpenAI client, a bearer token you can show,
-copy or renew (renewing kills the old one instantly), and the bind address the
-model itself listens on — which is never tokenless, wherever it binds.
+**Hand out one endpoint and a token per client.** The whole API surface is on
+the first screen: the URL to paste into any OpenAI client, a curl example, and
+the bind address the model itself listens on — which only the UI can call,
+wherever it binds. The **Tokens** tab issues one token per client, each with
+its own expiry, allowed hours, rate limit, concurrency cap and token quota,
+and shows who used the API, when, from where and how much.
 
-![API access panel: OpenAI endpoint URL, masked bearer token with show/copy/renew, a copy-paste curl example, and the model serving bind selector](docs/images/ui-api-access.png)
+![API access panel: OpenAI endpoint URL, a copy-paste curl example, and the model serving bind selector](docs/images/ui-api-access.png)
 
 **Watch the card while it works.** The Monitor tab samples the GPU and the
 engine every 5 seconds and keeps an hour of history — utilization, VRAM,
@@ -238,8 +241,19 @@ revoking kills the link instantly.
   container, `nvidia-smi` details, and a follow-mode log panel. (A
   `RUNTIME=llamacpp` model publishes fewer counters than vLLM — no KV-usage
   ratio and no latency histograms — so those tiles read `—`.)
-- **API access panel** — a single bearer token for the OpenAI API, with
-  show/copy/**renew** (renewing invalidates the old token instantly).
+- **Tokens tab** — any number of named API tokens. Each can be enabled or
+  disabled, rotated (new secret, same identity and stats) or deleted, and
+  carry an expiry, allowed hours (weekday sets and an hour range in a chosen
+  timezone, with Always/Weekends/Weekdays presets), a requests-per-minute
+  limit, a cap on concurrent requests and an LLM-token quota per day or
+  month. Denials use OpenAI's error shape (`401 invalid_api_key`,
+  `403 token_disabled|token_expired|outside_allowed_hours`,
+  `429 quota_exceeded|rate_limited|too_many_concurrent` with `Retry-After`).
+  Per-token status, totals, last use (time and IP), hourly charts for 24 h /
+  7 d / 30 d and a log of recent requests (metadata only, never bodies).
+  Usage comes from the engine's `usage`; a stream cut short is charged an
+  estimate. The client IP is the TCP peer: behind another reverse proxy it is
+  that proxy's address.
 - **Web browsing in chat** — the model can search the web and read pages,
   powered by [obscura](https://github.com/h4ckf0r0day/obscura) (a headless
   browser engine; one throwaway `docker run` per fetch — `run-ui.sh` pulls the
@@ -287,19 +301,21 @@ revoking kills the link instantly.
 
 **Security model.** The UI is password-gated (`UI_PASSWORD`). The UI also
 serves the OpenAI API at `http://<host>:8090/v1` as a reverse proxy that
-requires `Authorization: Bearer <token>`. Where the *model itself* listens is
+requires `Authorization: Bearer <token>` with a token from the Tokens tab.
+Where the *model itself* listens is
 configurable from the API access panel ("Model serving bind"): by default it
 follows `.env` (`HOST_IP` / `BIND_CIDR` / `HOST_PORT`), with presets for
 `127.0.0.1` (loopback), each of the host's configured network addresses, or
-`0.0.0.0`. **The model port is never open tokenless**: UI launches pass the
-bearer token to vLLM itself (`VLLM_API_KEY`), so the direct port demands the
-same token as the proxy wherever it binds (only `/health` and `/metrics` stay
-unauthenticated, for the healthcheck and monitoring). A renewed token reaches
-the direct port on the next model start; the proxy always works because it
-authenticates upstream with the key the live container was launched with.
-`make` does the same thing: it reads the UI's token and passes it to the
-model it starts. Set `VLLM_API_KEY` in `.env` to gate bare `make run` launches
-too:
+`0.0.0.0`. **The model port takes only the UI's internal key**: UI launches
+pass `upstream_key` from `ui/data/state.json` to the engine (`VLLM_API_KEY`),
+a key no client holds, so every client goes through the proxy and its token
+checks, wherever the model binds (only `/health` and `/metrics` stay
+unauthenticated, for the healthcheck and monitoring). The proxy authenticates
+upstream with the key the live container was launched with. `make` does the
+same: it passes `upstream_key` to the model it starts, and refuses to start a
+model when it cannot read a key. A container started before this change keeps
+its old key until a UI or `make` launch re-creates it. Set `VLLM_API_KEY` in
+`.env` to gate bare `make run` launches too:
 
 ```bash
 curl http://<host>:8090/v1/chat/completions \
@@ -328,7 +344,8 @@ password and token travel in plaintext — keep the UI behind a VPN.
 How it runs: the `vllm-ui` container mounts the docker socket and the repo (at
 its identical host path) and drives `./run.sh` — the hand-tuned launch configs
 stay the single source of truth. `make ui-stop` / `make ui-logs` manage it; the
-UI's own state (token, overrides) lives in `ui/data/` (gitignored).
+UI's own state (tokens, the model key, overrides, usage counters) lives in
+`ui/data/` (gitignored, files mode 0600).
 
 ---
 
diff --git a/run.sh b/run.sh
index 6a105a7..eb89749 100755
--- a/run.sh
+++ b/run.sh
@@ -884,9 +884,10 @@ RUN_ARGS=(
 
 # Optional bearer token gating vLLM's own /v1 endpoints (vLLM reads
 # VLLM_API_KEY; equivalent to --api-key but passed as env so the secret never
-# shows up in `ps` output or launch logs). The web UI always sets this to its
-# API token so the model port is never open tokenless, wherever it binds; set
-# VLLM_API_KEY in .env to gate manual launches too. /health and /metrics stay
+# shows up in `ps` output or launch logs). The web UI and `make` set this to the
+# UI's internal upstream_key, so clients reach the model only through the
+# token-gated proxy, wherever it binds; set VLLM_API_KEY in .env to gate manual
+# launches too. /health and /metrics stay
 # unauthenticated (healthcheck + monitoring depend on that).
 # llama-server reads the same secret from LLAMA_API_KEY (its --api-key flag,
 # as env so it stays out of `ps`). Unlike vLLM it gates /metrics behind that key
diff --git a/ui/vllm_mgr.py b/ui/vllm_mgr.py
index ad722e6..b2017dd 100644
--- a/ui/vllm_mgr.py
+++ b/ui/vllm_mgr.py
@@ -342,19 +342,17 @@ class Launcher:
         # Serving bind: an explicit UI choice is passed as real env vars, which
         # beat .env inside run.sh. With no UI choice the launcher passes
         # nothing and run.sh applies its own defaults (.env HOST_IP/BIND_CIDR/
-        # HOST_PORT). Anything but 127.0.0.1 exposes raw, tokenless vLLM on
-        # that interface — the UI warns, the proxy keeps working either way.
+        # HOST_PORT). Anything but 127.0.0.1 exposes the model port (gated by
+        # upstream_key) on that interface; the proxy keeps working either way.
         env = dict(os.environ)
         bind = bind or {}
         if bind.get("host"):
             env["HOST_IP"] = bind["host"]
         if bind.get("port"):
             env["HOST_PORT"] = str(bind["port"])
-        # The model port itself is never open tokenless: run.sh forwards
-        # VLLM_API_KEY into the vLLM container, gating its /v1 endpoints with
-        # the same bearer token as the proxy (env, not argv — keeps the secret
-        # out of the launch log). Renewing the token in the UI applies to the
-        # direct port on the NEXT model start.
+        # The model port only takes the UI's internal upstream_key, which run.sh
+        # forwards into the container (env, not argv — keeps the secret out of
+        # the launch log), so clients must go through the proxy's token checks.
         if api_key:
             env["VLLM_API_KEY"] = api_key
         bind_note = f" [bind {env.get('HOST_IP', '.env default')}:{env.get('HOST_PORT', '.env default')}]"
~~~~

Run:
~~~~bash
bash -n run.sh && bash -n up.sh && make test-ui 2>&1 | tail -3
git grep -n 'renew_token\|/api/token"\|/api/token/renew\|single API token\|same bearer token' -- ':!docs'
git grep -nE '([0-9]{1,3}\.){3}[0-9]{1,3}' -- ui/tests ui/tokens.py ui/static/app.js | grep -vE '192\.0\.2|127\.0\.0\.1|0\.0\.0\.0'
~~~~
Expected: `Ran 62 tests` / `OK`; both `git grep` commands print nothing (no stale shared-token text, no non-documentation IPs).

Step 3: commit
~~~~bash
git -c user.name=Pau -c user.email=pau@dabax.net commit \
  -m "docs: describe API tokens, the internal model key and make test-ui" \
  -m "README and CLAUDE.md now describe named tokens and their limits, the
upstream_key that gates the model's own port, the proxy's non-byte-exact
handling of JSON bodies, the three release sites, and make test-ui. Stale
comments in vllm_mgr.py and run.sh about the shared token are rewritten." \
  -- README.md CLAUDE.md run.sh ui/vllm_mgr.py
~~~~


## Merge and release
1. Full suite: `make test-ui` on feat/api-tokens → expected `Ran 62 tests` / `OK`; `node --check ui/static/app.js`; `bash -n up.sh run.sh`; `python3 -c "import json;json.load(open('pi.models.json'))"`.
2. Merge order: feat/api-tokens → main, **only after the gate audit and the owner's OK**. No version bump or tag (the repo has none).
3. **Owner OK required, each separately:** (a) the merge; (b) any push; (c) `docker restart vllm-ui`; (d) re-launching the model so its port takes `upstream_key`.
4. Rollout (controller, after (c)):
   - Before the restart, AC10(a): copy the real `ui/data/state.json` into a scratch dir and run `state.load()` on it in a throwaway container (`docker run --rm --network none -e UI_PASSWORD=test -e VLLM_UI_DATA_DIR=/tmp/x -v <copy>:/tmp/x/state.json ...`, copying the file in rather than mounting the real `ui/data`); expect one unrestricted "default (migrated)" token with the old secret and every other key unchanged.
   - `docker restart vllm-ui`; the migration runs on first load (check `ui/data/state.json.bak-pre-tokens` exists, mode 0600).
   - AC10(b): through the proxy, with the old token, one streamed and one non-streamed request → 200; the Tokens tab shows their usage and the caller's real address (not 127.0.0.1).
   - AC11 and AC9 (browser half) with Playwright; re-capture `docs/images/ui-api-access.png` (anonymized).
   - After (d), AC12: the migrated token gets 401 on the direct port and 200 through the proxy; `docker inspect vllm` shows the engine's key variable equal to `upstream_key` and different from every token secret; `make` with a pre-migration state hands the model `api_token`, and with neither key and no `VLLM_API_KEY` exits non-zero before `run.sh`.
5. Rollback (per spec): (1) with the new UI still running, write the clients' token back as `api_token`: `python3 -c "import json;p='ui/data/state.json';s=json.load(open(p));s['api_token']=s['tokens'][0]['secret'];json.dump(s,open(p,'w'),indent=2)"` (pick the token by name if the first is not the one in use); (2) revert the merge and `docker restart vllm-ui` — the old code ignores `tokens` and `upstream_key`, and the proxy still reaches the model with the key from `docker inspect`; (3) if step 1 was skipped, restore `state.json.bak-pre-tokens` (settings of the migration moment). Other tokens and usage data are lost. Delete the backup once the upgrade is confirmed.
