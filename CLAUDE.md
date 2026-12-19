# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

One-click vLLM serving for the RTX 5090 (32 GB, Blackwell sm_120). `run.sh`
launches a curated, hand-tuned model in a Docker container exposing an
OpenAI-compatible API on `:8080`. `pi.models.json` is the model registry for the
[pi coding agent](https://github.com/earendil-works/pi) so it can talk to that
server.

There is no build and no linter — this repo is bash + JSON config plus the
web UI. "Testing" a model means booting it on the real GPU and hitting it with
a request. The UI's Python has unit tests: `make test-ui` runs them in a
throwaway `vllm-ui` container (`--network none`, no docker socket,
`VLLM_UI_DATA_DIR` pointed off `ui/data`). Never run them in the live `vllm-ui`.

## Commands

`make` with no target runs `up.sh`, the one-command path from nothing to a
served model (preflight → `run-ui.sh` → `run.sh` → wait for healthy). It is
idempotent: already-running pieces are left alone — **including the model**.
Only an explicit `MODEL=` switches what is served; a bare `make` keeps whatever
the container holds (e.g. a model picked in the UI) and uses `DEFAULT_MODEL`
(`qwen4-uncensored`) only when no model container exists. It also hands the model the
UI's internal `upstream_key` (falling back to `api_token` for a UI on older
code, and refusing to start a model with neither), so a `make`-launched model
port is gated exactly like a
UI-launched one.

`up.sh`'s UI readiness probe must follow how the UI actually binds: it listens
on `UI_HOST` only (`ui/serve.py`), so the probe targets `UI_HOST` unless it is
the wildcard, and it tries both https:443 and http:`UI_PORT` because
`run-ui.sh` falls back to plain http when `UI_TLS` is set but no certificate
can be obtained. Never hardcode `127.0.0.1` or infer the scheme from config.

`preflight.sh` checks disk where it is actually consumed — `cache/` for
weights, Docker's `DockerRootDir` for images (summed when they share a
device). Low disk is fatal only on an unprovisioned host (no `vllm-ui` image
or no cached weights); otherwise it warns, so a re-run of a working stack is
never refused.

Every command below also has a `Makefile` target (`make help` lists them; e.g.
`make run MODEL=<key> ARGS="…"`, `make status`, `make ui`). The Makefile is a
thin wrapper — the scripts stay the source of truth, so a new script or flag
means adding a matching target. README instructions are written in `make` form;
keep them that way when adding commands.

```bash
make                                 # DEFAULT: preflight → UI → model → wait → report
make up MODEL=<key>                  # same, and serve <key> (replaces the current model)
./preflight.sh                       # host checks only; halts with instructions
./update-vllm.sh                     # docker pull vllm/vllm-openai:latest
./run.sh                             # interactive picker
./run.sh <key> [extra vllm args]     # boot detached; downloads weights if missing
./run.sh --list                      # keys + descriptions
./run.sh -h                          # prints the leading comment block of run.sh
./logs-vllm.sh                       # docker logs -f --tail 200 vllm
./stop-vllm.sh                       # docker rm -f vllm
./test-chat.sh "prompt"              # one-shot chat completion against :8080
./test-all-models.sh [key ...]       # boot → health → completion → stop, per model
./bench-ctx.sh [key ...]             # context-ceiling sweep → bench-ctx-results.txt
./bench-speed.sh [key ...]           # decode / ttft / 16K prefill / 4-way speed → bench-speed-results.txt
benchmarks/standard/bench.sh key ...  # Inspect: CyberMetric, BFCL, MMLU-Pro, BigCodeBench-Hard → benchmarks/STANDARD.md
./build-llamacpp.sh | ./build-basalt.sh   # build the 2nd/3rd engine images (run.sh does it on a miss)
./build-basalt-pack.sh <recipe>      # convert a .basalt pack locally (run.sh does it on a miss)
./download-model.sh <user/repo>      # or --all for DEFAULT_REPOS
./watchdog-vllm.sh                   # one-shot hang recovery; schedule via cron/timer
docker ps                            # healthy/unhealthy state of the `vllm` container
./run-ui.sh                          # web UI + token-gated OpenAI proxy on :8090
./stop-ui.sh | ./logs-ui.sh          # manage the vllm-ui container
./run-node.sh                        # worker node agent (container vllm-node) dialling a master UI
./stop-node.sh | ./logs-node.sh      # manage the vllm-node container
make test-ui                         # UI unit tests in a throwaway container
```

Single-model verification (the closest thing to "running one test"):

```bash
./run.sh <key> && ./logs-vllm.sh     # wait for "Application startup complete";
                                     #   note "GPU KV cache size: N tokens" — N must be
                                     #   >= --max-model-len or it won't serve that ctx
./test-chat.sh "Write a haiku"       # output must be coherent, not garbage
./stop-vllm.sh
```

`./test-all-models.sh <key>` does that whole cycle unattended for one key.
For a context-ceiling check, send a prompt near `--max-model-len` and confirm it
doesn't OOM *and* recalls content (needle-in-haystack), not just that it boots.

Validate JSON after editing: `python3 -c "import json;json.load(open('pi.models.json'))"`.

## Measuring model quality

`benchmarks/standard/` (see `benchmarks/STANDARD.md`) is the only quality
measure in this repo: CyberMetric, BFCL, MMLU-Pro and BigCodeBench-Hard through
Inspect, thinking off, fixed seed. Quality claims in `run.sh`, `README.md`,
this file and the UI picker cite its numbers. A new model gets a full run
before it is added or replaces another.

## Golden rule

**Every config value in this repo is empirically verified on a real 32 GB
5090.** `ctx` columns mean "booted + completion-tested at this `--max-model-len`,
did not OOM." Never invent a context size, util, or quant flag from a model
card alone — boot it and confirm. If you change a flag, re-test before
committing.

## Architecture

Everything lives in `run.sh` (~1000 lines). The flow, top to bottom:

1. **`.env` sourcing** — simple `KEY=value` lines, real env vars win. Holds
   `HOST_IP` / `HOST_PORT` / `BIND_CIDR` / `HF_TOKEN` / `RESTART_POLICY`.
2. **Network binding** — `BIND_CIDR` resolves *this host's* IPv4 inside that
   subnet and publishes the port only there (interface lock, not source
   filtering). `HOST_IP` overrides it. Default `0.0.0.0`.
3. **`SERVED_ALIASES`** — every model key plus generic placeholders (`default`,
   `gpt-4`, `llama`, `claude`, …) passed to `--served-model-name`, so any client
   model ID resolves to whatever is currently loaded.
4. **`COMMON_ARGS`** — shared defaults (util 0.92, chunked prefill, prefix
   caching on, `--max-num-seqs 64`).
5. **`MODELS`** — the picker list; its order is the interactive numbering.
6. **`select_model()`** — the heart of the repo. One `case <key>)` branch per
   model sets `SNAPSHOT_REPO`, `MODEL_ARGS`, and optionally `EXTRA_ENV`,
   `EXTRA_VOLS`, `SPECULATOR_REPO` (an EAGLE3 draft head, resolved into cache
   like the main weights — see `gpt-oss`). Each branch carries a dense comment
   encoding the VRAM math and OOM boundaries.
7. **`resolve_snapshot()`** — maps `user/repo` → `cache/models--user--repo/snapshots/<rev>/`,
   auto-invoking `download-model.sh` on a miss, choosing the newest revision
   that holds a `config.json` (the newest dir alone can be a partial one left
   by a later single-file fetch). The whole `cache/` tree is
   bind-mounted (snapshots symlink into `blobs/`, so mounting one snapshot dir
   breaks). `download-model.sh`'s no-`hf`-CLI fallback runs as root in a
   container: it passes repo/glob as env (never spliced into the inner script)
   and `chown -h`s root-owned files back to the caller afterwards. `RUNTIME=llamacpp` entries use **`resolve_cached_file()`** instead:
   it fetches one named file at a time (a GGUF repo holds several mutually
   exclusive quants — the removed bonsai2's F16 alone was 53.8 GB) and resolves each to
   whichever `snapshots/<rev>/` actually holds it, newest first. Those two files
   genuinely can land under different revisions, since HuggingFace opens a new
   snapshot dir whenever the repo revision moves, so each gets its own container
   path rather than being joined to one assumed-complete snapshot.
8. **`docker run`** — detached, `--restart unless-stopped`, `/health` healthcheck
   with a 300s start period. Before the `docker rm -f` of the old container,
   run.sh refuses (naming the owner) if *another* container already publishes
   an overlapping `HOST_IP:HOST_PORT` — Docker only says "port is already
   allocated" after the old model is gone, leaving the new one in `Created`. Arg order is `COMMON_ARGS` → `MODEL_ARGS` → `"$@"`;
   vLLM's argparse is **last-wins**, so your CLI args override everything.

### Three runtimes

Most of the lineup is Basalt; only `gpt-oss` is vLLM. A case block
that sets `RUNTIME="llamacpp"` launches `LLAMACPP_IMAGE` — prism-ml's llama.cpp
fork, built locally by `./build-llamacpp.sh`. No entry uses it since `bonsai2`
was removed (2026-12-11: dominated by `qwen4-uncensored`), but the runtime stays for GGUF entries. It came in because
vLLM *cannot* load ternary Bonsai weights at any version: 402 of 851 tensors use
ggml type id 142 (upstream ggml defines 0–41) and the GGUF carries
`prism.hadamard.*` metadata for a runtime activation transform. A loader that
ignores it emits fluent garbage instead of failing, so never "just try" such
weights on a stock engine to check.

Lessons from the since-removed Qwen3.8 GGUF entries (`qwen38-uncensored`,
`qwen38-fable`) still apply to any GGUF served past its native length via
YaRN: llama-server caps each slot at the GGUF's `n_ctx_train`, so the
`context_length` key must be overridden (`--override-kv`) or a larger `-c` is
silently served as 262144 — check the `n_ctx_slot` log line, not just that it
boots. Several slots need `-np N --kv-unified` (one shared pool); a single slot
queued multi-agent traffic until clients timed out. run.sh gives every llama.cpp launch a
host-RAM prompt cache of 40% of MemTotal (`--cache-ram`, before `MODEL_ARGS` so
a model or CLI value wins): a second conversation evicts the slot, and only a
saved state avoids re-prefilling ~170K tokens (~100 s, i.e. client timeouts).

A third engine, **Basalt** (`RUNTIME=basalt`; MIT, Blackwell-only), runs
`.basalt` packs — one file with weights, vision, tokenizer, template and
drafter — which nothing else reads (`qwen4-uncensored`, `qwen4-uncensored-fast`,
`inkling2-mini`, `qwen38-uncensored-basalt`, `defender`, `qwen38-flash-next`,
`deepseek-uncensored`, `gemma4-uncensored`, `muse-uncensored`).
Qwen4-35B-A3B needs Basalt ≥ 0.7.0, its MXFP8 (8-bit) pack and DeepSeek
≥ 0.7.2; Gemma 4 tool calls need a post-0.8.0 build (see Conventions).
`build-basalt.sh` builds its image from upstream's Dockerfile at a pinned
release tag (`BASALT_REF`; `run.sh`'s `BASALT_IMAGE` tag follows it). Packs
come from HF like weights (`BASALT_FILE`), or, when nobody publishes one, from
`build-basalt-pack.sh <recipe>` (`BASALT_RECIPE` in the case block; built on
a miss into `cache/basalt-packs/`). A pack published in pieces lists them in
`BASALT_PARTS` (plus `BASALT_SHA256` of the whole): run.sh fetches each with
`resolve_cached_file`, joins them into `cache/basalt-packs/BASALT_FILE`, checks
the hash and deletes the parts — walking each part's whole symlink chain, since
newer `hf` versions link the repo blob onward into a shared `cache/blobs/`
store (deleting only `readlink -f`'s target left dangling links). The qwen38-rvn recipe grafts the stock
release's 15 `mtp.*` tensors into an overlay checkpoint (range requests, no
55 GB download) because the RVN NVFP4 checkpoint lost them and Basalt's qwen35
converter requires them; the graft must be named like a shard
(`model-NNNNN-of-NNNNN`) or the converter loads and then drops it. The
qwen35 converter reads only NVFP4 projections, so a full-precision release
(`defender`: FP32 only) uses a `gptq:` checkpoint in its recipe:
`quantize-nvfp4.py` (llm-compressor GPTQ, NVFP4A16, Dirys' recipe) runs once
into `cache/quant/<recipe>/` on the GPU. It must save shards (a lone
`model.safetensors` is rejected next to the graft) and a
`preprocessor_config.json` (the vision step reads it; newer exports keep it
inside `processor_config.json`). Basalt
differs from the other two in ways the stack absorbs:

- It answers to **one** model name (`--alias` = the key) and 404s the rest, so
  `SERVED_ALIASES` cannot apply. run.sh stamps `vllm.served-model=<key>` and the
  UI proxy / `/api/chat` / the tool loop rewrite the body's `model` to it
  (`_pin_payload`/`_pin_model`; only for strict engines). `test-all-models.sh` and `bench-speed.sh` send the key.
- The key goes in only as `--api-key[-file]`: run.sh passes it as env
  `BASALT_API_KEY` (what the proxy and watchdog read back) and a `/bin/sh`
  wrapper entrypoint writes it to a 0600 file for `--api-key-file`, so it stays
  out of `ps`. The pack must be `basalt serve`'s first argument.
- `/metrics` is JSON. The watchdog parses it; a prompt *read* exposes no
  progress counter (a 1M read takes ~11 min), so a read reports `running=0`
  (never killed) and stalls are caught while generating. Basalt also gives
  each request a thinking budget by default (24K tokens, answer room kept),
  which llama-server does not.
- Since 0.7 `--parallel` is **gone** (a launch carrying it stops at start):
  slots come from one elastic KV pool, up to 64, each able to reach the whole
  `--max-context`; `--max-running N` caps them, and the override panel's
  `--max-num-seqs` maps to it. 0.7.2 made `--max-running` default to **1**,
  so every Basalt entry sets `--max-running 64` explicitly. So `--max-context` is the per-request ceiling
  (capped at the model's native length: qwen35 refuses 360448 > 262144) and
  the UI meter reads it as `--max-model-len`.
- run.sh starts Basalt containers with `--user 0:0`: images from 0.10 run as
  uid 1000, which cannot enter the 0700 `/root` holding the cache mount. A
  recipe's last field lists checkpoint files to leave out of the conversion
  (`muse-uncensored`: the publisher's inspection-only edit vectors, which the
  converter rejects as a stray shard).
- run.sh adds `--ulimit memlock=-1` to Basalt containers: `--ple-io ram`
  (Qwen4's 10.7 GiB n-gram table kept in RAM, off the card) mlocks it, and
  Docker's 8 MiB default makes that fail ("PLE table lock incomplete").
- `qwen38-flash-next` (122.6 GiB) and `deepseek-uncensored` (289 GiB) are
  bigger than the card. Flash-Next keeps ~40 GiB of experts in RAM and
  nothing on SSD (same `--ram-reserve-mib 8192`). `deepseek-uncensored`
  (DeepSeek-V4.1-Flash-1214) is the extreme case: Basalt places experts card → RAM → the file on
  NVMe by routing frequency, so free host RAM at start decides its speed.
  Two flags are load-bearing, found by engine restarts (one 503 each) in
  hour-long runs: `--ram-reserve-mib 8192` (at 2 GiB the RAM guard SIGKILLed
  the engine when anything else grew; at 4 GiB the 100 GB RAM-tier load
  thrashed) and `--expert-cache 960` (a total over 40 layers, not per layer;
  on auto the VRAM tier OOMed taking its slots back after a long prompt,
  and `--vram-reserve-mib` did not stop it); both were found on the 1017
  pack. The 1214 IQ2_XXS pack leaves 52 GiB on NVMe (28 t/s; the 1017
  IQ1_M did 33): heavy writes to the same disk stalled prompt reads past
  Basalt's 150 s guard and restarted the engine, so keep big downloads off
  that disk while it serves. It replaced 1017 for its MMLU-Pro (84.3 vs 81.0)
  at the cost of BFCL and BigCodeBench.
- Qwen4-35B-A3B thinks briefly (median ~1.7K tokens per answer, ~2K at
  `reasoning_effort: "xhigh"`) and is the fastest model here. The 8-bit
  MXFP8 pack is `qwen4-uncensored`, the 4-bit NVFP4 one
  `qwen4-uncensored-fast` (~20% faster); on the standard
  benchmark (thinking off) the two tie within the standard error (MMLU-Pro
  80.7% both, BigCodeBench-Hard 32.4% vs 35.1%).
  It ships `--temperature 0.6`; an 8-bit GGUF on llama.cpp ran at ~78 t/s,
  which makes it pointless.

The branch is deliberately narrow — everything the rest of the stack depends on
is preserved rather than special-cased downstream:

- Same container name, same `CONTAINER_PORT`, same `vllm.model-key` label, same
  `/health` healthcheck command (the fork's image ships `python3` and `curl`).
- `SERVED_ALIASES` is passed as llama-server's comma-separated `--alias`, so
  alias resolution behaves the same (it accepts any `model` value anyway).
- The bearer token goes in as `LLAMA_API_KEY` instead of `VLLM_API_KEY`, so the
  port is never tokenless either way. **Caveat:** llama-server puts `/metrics`
  behind that key (vLLM leaves it open), which is why `watchdog-vllm.sh`
  authenticates its scrape — without that, a livelock reads as an idle server.
  The watchdog feeds that header to curl on stdin (`-H @-`), never argv:
  the key goes into the container as env specifically to stay out of `ps`.
- `COMMON_ARGS` is vLLM-only and is **not** passed to llama-server.
- `translate_vllm_args()` maps the UI override panel's vLLM spellings to
  llama-server ones (`--max-model-len`→`-c`,
  `--max-num-seqs N`→`-np N --kv-unified`, `--max-num-batched-tokens`→`-b`,
  fp8 KV→`q8_0`), drops `--gpu-memory-utilization` (llama.cpp sizes KV from
  `-c`) with a warning, and passes anything unrecognised straight through.
  Translate the *meaning*, not the spelling: a bare `-np` turns unified KV off
  and splits `-c` across slots (verified: `-np 4` at 262K → 65K per request,
  while the UI and pi still advertise 262K), hence `--kv-unified`.
- `build-llamacpp.sh` pins `FORK_REF` to the last verified fork commit, not
  the `prism` branch tip — the golden rule applies to the engine too. Moving
  the pin means rebuilding, re-running a GGUF entry's checks (speed, deep
  needle, vision, tools) and updating the SHA. It fetches by
  `init`+`fetch`, since `git clone --branch` rejects a SHA.

`watchdog-vllm.sh` understands all three engines' metrics (`vllm:*`,
`llamacpp:*`, Basalt's JSON). llama-server's prompt counter only moves when a
read finishes, so `llamacpp:n_decode_total` (one per batch) is part of the
progress sum — without it a 430K-token read (~8–11 min) looked like a livelock
and got restarted mid-request. The stall snapshot is tagged with the
container's `StartedAt` and dropped when it changes or the counters go
backwards: counters restart at zero with every container, and a stale
snapshot once read as negative progress and restarted a healthy server. The UI is runtime-aware too: `parse_run_sh()` returns `runtime`
per key, `fold_flags(..., short=True)` handles single-dash flags, and `-c` is
surfaced as `--max-model-len` so the chat context meter reads one key.

Resilience is layered: Docker's restart policy covers *exits* (crash, OOM,
reboot); the healthcheck only labels a hung-but-alive server `unhealthy`;
`watchdog-vllm.sh` is what actually restarts on a hang, and must be scheduled
externally (cron / systemd timer) — it is one-shot by design, do not loop it.

### Web UI (`ui/`)

FastAPI app + vanilla-JS frontend, run by `run-ui.sh` as container `vllm-ui`
(`--network host`, docker socket + repo mounted at its identical host path,
non-root). Password gate = `UI_PASSWORD` env; the OpenAI API is re-served at
`:8090/v1` behind named API tokens (`ui/tokens.py`; tokens in
`ui/data/state.json`, usage in `ui/data/usage.json`, both gitignored and 0600).
Each token can carry an expiry, time windows, a rate limit, a concurrency cap
and a daily or monthly LLM-token quota; the Tokens tab manages them through
session-gated `/api/tokens*`. The Monitor tab's history charts are fed by an in-memory 5s
sampler in `app.py` (`HISTORY` ring, last hour — cleared on UI restart by
design). Chat web browsing (`ui/browse.py`): `/api/chat` with
`"browsing": true` runs a server-side tool loop — `web_search`/`web_fetch`
tools injected, executed as per-call `docker run --rm h4ckf0r0day/obscura`,
activity + debug streamed as `{"browsing": …}` SSE events. Obscura's
private-network SSRF protection is intentionally left on (never set
`OBSCURA_ALLOW_PRIVATE_NETWORK`); tool calling requires the model's
`--tool-call-parser`; completed turns replay flattened (assistant text only,
no historical tool messages). Python execution (`ui/pyexec.py` +
`ui/sandbox/`): the same loop's `run_python` tool, one throwaway
`vllm-pysandbox` container per call — `--network none`, read-only rootfs,
resource caps, 30s timeout; libraries are baked into the image because pip
at runtime is impossible by design. Figures auto-save (runner.py) and stream
to the frontend as data URLs; the model only gets text. The image is code-free (deps + docker CLI + iproute2 only) — the app runs
from the mounted `ui/`, so it can't drift from `run.sh` across rebuilds; a
`docker restart vllm-ui` picks up code changes, no rebuild needed. The Chat
tab talks to the running model through session-gated `/api/chat` (the browser
never sees the bearer token); conversations live in browser localStorage.

Multi-node: a worker host runs `vllm-node` (`run-node.sh`, same image as
`vllm-ui`, `python ui/node_agent.py`, `--gpus all` for `nvidia-smi`) which dials
the master's control websocket `/api/node/ws` (no published ports; auth is the
shared `CLUSTER_KEY` = worker `NODE_CLUSTER_KEY`, unset = endpoint off). Each
proxied request opens a per-request work websocket `/api/node/stream/<sid>`.
The agent starts models with `HOST_IP=127.0.0.1`, so a worker's model port is
never off-host. UI endpoints take a `node` query parameter (default `local`).
`CLUSTER_KEY` is read at `docker run`: changing it needs `make ui`, not a restart.

`GET /v1/models` is always built by the UI (local engine list + worker keys) and
enriched from `pi.models.json` (`connect.enrich_models`): that is the contract of
the pi package in `pi/rtx5090-vllm.ts` (root `package.json`), so keep both in step.
The UI also serves that package as a public, secret-free git repo over the dumb
HTTP protocol (`/pi/rtx5090-vllm.git`, built in memory by `ui/pirepo.py`), which
is what the Connect card's `pi install` points at.
The Manage tab's Connect section (`ui/connect.py`): `/api/connect/*` are session-gated; `/node/install.sh` is public and must never contain a secret (the cluster key travels only in the copied command).

Key contracts to preserve when editing:

- The UI **executes `./run.sh <key> [overrides]`**. It never re-implements
  launch flags. The serving bind is user-configurable (API access panel →
  "Model serving bind", persisted as `serve_bind` in state): unset = pass no
  `HOST_IP`/`HOST_PORT` so run.sh applies `.env`; an explicit choice is passed
  as real env vars (which win over `.env`). Every UI launch also sets
  `VLLM_API_KEY` to `upstream_key`, an internal key no client holds — run.sh
  forwards it into the container, so the model's direct /v1 port is reachable
  only through the proxy's token checks wherever it binds (/health + /metrics
  stay open; the proxy authenticates upstream with the key from
  `docker inspect` Env, so it also serves containers launched with another
  key). The
  UI image ships `iproute2` because run.sh's `BIND_CIDR` path shells out to
  `ip`.
- `ui/vllm_mgr.py` **structurally parses `run.sh`**: `select_model()`'s
  `key)` labels, `SNAPSHOT_REPO="…"`, `MODEL_ARGS=( … )`, plus `COMMON_ARGS`
  and `./run.sh --list`. Keep that layout, or fix the parser in the same
  change. It also merges metadata from `pi.models.json` by key.
- `run.sh` stamps `--label "vllm.model-key=$target"` on the container — the
  UI's primary way to know what's loaded (`/v1/models` can't tell: it always
  returns the full `SERVED_ALIASES` list). Snapshot-path fallback covers
  pre-label containers.
- The proxy derives the upstream address from `docker inspect vllm`
  (PortBindings, `0.0.0.0`→`127.0.0.1`), so it also serves models launched
  manually, wherever they bound.
- The `/v1` proxy is **not** byte-exact for a POST whose body is a JSON
  object: it parses the body once, rejects a non-boolean `stream` (400),
  forwards `json.dumps` of it, asks streaming `/completions` and
  `/chat/completions` for `include_usage` and strips that injected usage-only
  chunk unless the client asked for it. Every other SSE event passes unchanged,
  one whole event per write; upstream always gets `Accept-Encoding: identity`.
- Each accepted `/v1` request holds one idempotent `release()` (in-flight
  count, usage, log entry), called from the handler's guard, the body
  generator's `finally` (no `await` there) and a `finally` around the response's
  `__call__` (`_TicketResponse`; Starlette skips `background` when send raises).
  Keep all three when touching the proxy, or concurrency slots leak.
- `UI_DOMAIN` is a comma-separated list (first = primary): parse it only with
  `ui/domains.py` / `domains.sh`; one SAN cert lives under `live/<primary>/`
  with its `domains` file, and a changed list re-issues it.
- The client IP comes from `serve.PEERS` behind the TLS demux (serve.py
  aliases itself as module `serve`, since it runs as `__main__`), else the TCP
  peer; `X-Forwarded-For` is never read.

## Adding a new model

A model is fully added only when **all five** of these are updated. Missing any
one leaves the repo inconsistent.

### 1. `run.sh` — `select_model()` case block

Add a new `<key>)` branch. Set `SNAPSHOT_REPO` to the HuggingFace repo and
`MODEL_ARGS` to the launch flags. (A GGUF model that vLLM cannot load also sets
`RUNTIME="llamacpp"` plus `GGUF_FILE` / `MMPROJ_FILE` (the removed `bonsai2`
is in git history as an example); its `MODEL_ARGS` are llama-server flags, not
vLLM ones. A Basalt pack sets
`RUNTIME="basalt"` plus `BASALT_FILE`, and `BASALT_RECIPE` when it is built
locally — see `inkling2-mini` / `qwen38-uncensored-basalt`; Basalt flags.) Write a comment block above it explaining:
weights size, architecture, why each non-obvious flag is set, and the verified
`ctx` ceiling (with what OOMs above it).

Common knobs (defaults in `COMMON_ARGS`; per-model `MODEL_ARGS` override them;
your CLI args override everything — last-wins):
- `--max-model-len` — the verified context ceiling.
- `--max-num-seqs 1` — single-user serving; frees the whole KV pool for one
  sequence. Set this for any model where you want maximum context.
- `--gpu-memory-utilization` — higher = more KV, but leave headroom for the
  warmup forward pass and autotuner (going too high OOMs *after* KV allocation).
- `--kv-cache-dtype fp8` — halves KV on Blackwell; use unless a model misbehaves.
- `--quantization` — set explicitly for `modelopt_fp4` (NVFP4) when vLLM does
  not auto-detect it; omit for AWQ/compressed-tensors that self-describe.
- `--tool-call-parser` / `--reasoning-parser` — must match the model family.
- `--enforce-eager`, `--no-enable-prefix-caching` — needed by some hybrid/
  recurrent architectures (DeltaNet, Mamba2) and to save memory.
- `--limit-mm-per-prompt` — disable image/video/audio to skip encoder profiling
  that OOMs on text-only use.
- `EXTRA_VOLS` / `EXTRA_ENV` — bind a chat template, or set
  `PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True` to fight fragmentation.

### 2. `run.sh` — `SERVED_ALIASES`

Add the new key so vLLM serves the loaded model under that name (clients
addressing it by key resolve correctly). Aliases for the same model may share a
case branch (e.g. `gemma4-text|gemma4-coder`).

### 3. `run.sh` — `MODELS` array + header comment

- Add a `"<key>|<desc>"` entry to the `MODELS` array (the interactive picker).
- Add a row to the `─── Model lineup ───` table in the leading comment, and a
  line to the `─── Picking one at a glance ───` guide if it fills a new role.

### 4. `README.md`

Add a row to the **Model lineup** table (`key | params | quant | ctx | vision |
role`) and update the disk-footprint total if relevant.

### 5. `pi.models.json` — REQUIRED, do not skip

Add a model object under `providers.vllm.models`. This is what makes the model
usable from the pi coding agent. **Keep it in lockstep with `run.sh`** — same
`id`, same context size.

```json
{
  "id": "<key>",                      // MUST equal the run.sh key / a served alias
  "name": "<Model> <quant> (vLLM) — <ctx>, <notes>",
  "reasoning": true,                  // true only if a --reasoning-parser is ACTIVE
  "input": ["text"],                  // add "image" only if vision is served (mm not disabled)
  "contextWindow": 262144,            // MUST equal --max-model-len in run.sh
  "maxTokens": 32768,                 // output cap; 32768 is the repo convention
  "cost": { "input": 0, "output": 0, "cacheRead": 0, "cacheWrite": 0 },
  "compat": { "thinkingFormat": "qwen-chat-template" }  // Qwen thinking only; omit otherwise
}
```

Field rules:
- `contextWindow` **must** equal the model's `--max-model-len` in `run.sh`. If
  you change the ceiling in one file, change it in the other.
- `reasoning`: `true` only when a `--reasoning-parser` is actually enabled and
  emitting `reasoning_content` (Basalt splits thinking itself). If the
  parser is disabled or the model is a non-thinking Instruct, set `false`.
- `input`: `["text","image"]` only when vision is the intended, tested path.
  If `run.sh` sets `--limit-mm-per-prompt` to suppress the vision encoder (even
  `image:1` as an OOM workaround), treat it as `["text"]`.
- `compat.thinkingFormat: "qwen-chat-template"` for the Qwen3.x family (they
  need `chat_template_kwargs.enable_thinking`). Other families omit it; the
  provider-level `supportsDeveloperRole:false` / `supportsReasoningEffort:false`
  already cover vLLM's quirks.

### Helper scripts carry their own model lists — and they drift

Three helpers duplicate the lineup (in sync as of the 2026-12-11 cleanup).
Update them alongside the five above, or fix the drift when you touch them:

- `download-model.sh` → `DEFAULT_REPOS` (drives `--all`; a missing entry means
  `--all` silently skips that model, though `run.sh` still auto-downloads it).
- `test-all-models.sh` → `ALL_MODELS`.
- `bench-ctx.sh` → `ALL_MODELS` (entries are `key|target_ctx|notes`, and
  `target_ctx` must match `--max-model-len` in `run.sh`).

## Conventions

- Commit only when asked. Match the existing author (`Pau <pau@dabax.net>`).
- **No host-specific or private data in tracked files.** Real domains, IPs,
  paths and tokens live only in the gitignored `.env` (and `ui/data/`).
  Examples use placeholders: `vllm.example.com`, RFC 5737 documentation
  addresses (`192.0.2.x`, `198.51.100.x`, `203.0.113.x`) or a generic private
  one (`10.200.0.10`), `/path/to/rtx5090-vllm`. `pi.models.json` ships with
  `baseUrl: http://localhost:8090/v1` — users point it at their own UI.
  Screenshots in `docs/images/` are anonymized the same way (API responses
  rewritten in flight before capture). Check with `git grep` before committing.
- Keep comments in `run.sh` dense and specific — they encode hard-won OOM
  boundaries; do not trim them to "clean up."
- A vLLM entry that a newer `:latest` breaks is pinned in its case block with
  `VLLM_IMAGE=vllm/vllm-openai:vX.Y.Z` plus a comment saying why (0.34.0 left
  several entries short of KV at their verified ctx; none is pinned since the
  2026-12-11 cleanup on 0.35.0). Re-test pinned entries on each new release
  and drop the pin when it fits again.
- A Basalt entry that needs a fix newer than the pinned release sets
  `BASALT_IMAGE` and `BASALT_REF` (full SHA) in its case block; run.sh builds
  that image on a miss from that commit (`gemma4-uncensored`: Gemma 4 tool
  calls). Drop the pin once a release carries the fix.
- The container tracks `vllm/vllm-openai:latest`. Flags can break across vLLM
  releases (the `unsloth` NVFP4-dynamic entries need ≥0.24; a quantized
  `lm_head` broke the old Gemma 4 text model on ≥0.24). Note the verified vLLM
  version in the comment when a model is version-sensitive.
