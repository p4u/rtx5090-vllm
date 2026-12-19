# rtx5090-vllm

**One-click vLLM serving for the RTX 5090 (32 GB, Blackwell sm_120).**

A curated set of large language models that actually fit on a single RTX 5090,
each with a hand-tuned launch config (quant, context length, KV precision,
tool-call parser) verified to boot and serve on a 32 GB card. Pick a model and
go — weights download automatically on first run.

```bash
make                        # host check → web UI → a served model, ready to use
make MODEL=qwen4-uncensored # ...with the model you name
```

The server exposes an **OpenAI-compatible HTTP API** at
`http://<host>:8080/v1`, so it drops straight into any OpenAI client, agent
framework, or coding tool.

There is also an optional [web UI](#web-ui): switch models with a click, watch
the GPU while it serves, and talk to the running model in a full chat app with
web browsing, a Python sandbox and file uploads.

![The model lineup in the web UI — every tuned config as a card, one click to switch](docs/images/ui-models.png)

---

## Why this exists

The 5090's 32 GB of VRAM and **native NVFP4/MXFP4 tensor cores** put it in an
awkward spot: big enough for serious 27–35B models, but only with the right
quant and context math. Get a flag wrong and you OOM on boot, silently fall
back to a slow kernel, or get garbage tool calls from a mismatched parser.

This repo encodes the working configs so you don't have to rediscover them.
Every model in the lineup has been booted and completion-tested on a real
32 GB 5090.

---

## Requirements

- **RTX 5090** (32 GB). Other 32 GB Blackwell cards likely work; smaller cards
  will OOM on most models — drop `--max-model-len` and bump quant aggressiveness.
- **NVIDIA driver** with CUDA 12.8+ (Blackwell sm_120 support).
- **Docker** with the [NVIDIA Container Toolkit](https://docs.nvidia.com/datacenter/cloud-native/container-toolkit/latest/install-guide.html)
  (`--runtime nvidia --gpus all` must work).
- **`curl`**, **`git`** and **`python3`** — `git` clones the llama.cpp fork for
  `RUNTIME=llamacpp` models, `python3` reads the UI's model key and validates JSON.
- **`jq`** for the test scripts (`test-chat.sh`, `bench-ctx.sh`).
- **`hf` CLI** (`pip install "huggingface_hub[hf_xet]"`) for fast downloads —
  optional, a Docker-based fallback is built in.
- Disk: ~45 GB free to start — ~25 GB where weights go (`cache/`) and ~20 GB
  for Docker images (its data root, often the same disk); ~20 GB per
  additional model, ~200 GB for the whole lineup — plus ~300 GB for
  `deepseek-uncensored` alone, which also wants ~110 GB of free RAM, and ~130 GB
  for `qwen38-flash-next` (~70 GB of free RAM).

No local Python/PyTorch/CUDA install needed — vLLM runs entirely inside the
`vllm/vllm-openai:latest` container.

`make preflight` checks all of this and tells you exactly what to do about
anything missing. `make` runs it for you before touching anything.

---

## Quickstart

```bash
git clone https://github.com/p4u/rtx5090-vllm.git
cd rtx5090-vllm

cp .env.example .env     # then set UI_PASSWORD=<something real>
make                     # that's it
```

`make` is the whole install. It checks the host first and **stops with an
instruction if anything is missing** (no Docker, no GPU access, no
`UI_PASSWORD`, not enough disk) rather than failing twenty minutes into a
build. Then it starts the web UI, downloads the default model's weights,
builds whatever runtime image that model needs, serves it, waits for the
healthcheck, and prints where everything is:

```
==> Up.

  web UI      : http://localhost:8090/
  OpenAI API  : http://localhost:8090/v1   (bearer token — Tokens tab in the UI)
  model       : qwen4-uncensored
```

On a fresh host the model is `qwen4-uncensored` — the best all-rounder in
the lineup (Qwen4-35B-A3B, ~360 t/s, 1M context; a 58 GB download). Pick another with
`make MODEL=<key>` (`make list` shows them all). Re-running `make` is cheap and
safe: it leaves running pieces alone and only does what's actually missing —
including the model. A bare `make` keeps whatever is already serving (say, a
model you switched to in the UI); only an explicit `MODEL=` replaces it.

Everything else is a target too:

```bash
make list                        # model keys + descriptions
make MODEL=gpt-oss               # switch the served model (replaces the current one)
make status                      # what's running
make logs                        # follow the model's logs
make test-chat PROMPT="Write a haiku about GPUs."
make stop                        # stop the model   (make ui-stop for the UI)
make help                        # every target
```

And the API is plain OpenAI, from anywhere:

```bash
curl http://localhost:8080/v1/chat/completions \
  -H "Content-Type: application/json" \
  -d '{"model":"default","messages":[{"role":"user","content":"hi"}]}'
```

> Every target is a thin wrapper around a script, and the scripts stay the
> source of truth and remain directly runnable: `make run MODEL=gpt-oss` *is*
> `./run.sh gpt-oss`. Only `make`/`make up` adds anything of its own — the
> host checks and the ordering. `make help` lists every target.

> **Binding:** by default the server binds `0.0.0.0:8080` (reachable on your
> LAN). For localhost-only, run `HOST_IP=127.0.0.1 make MODEL=<key>` — make
> passes the environment straight through to the script.
>
> **Restrict to one network:** set `BIND_CIDR=<subnet>` and the published port
> binds only to this host's address on that subnet, so vLLM is reachable only
> from that network — e.g. a WireGuard VPN:
>
> ```bash
> BIND_CIDR=10.200.0.0/24 make MODEL=gpt-oss   # binds to the host's 10.200.0.x addr only
> ```
>
> `HOST_IP` (an explicit address) overrides `BIND_CIDR`. A socket binds a single
> address, not a CIDR, so this restricts the **interface**, not the source IP —
> for an isolated subnet/VPN that is the practical lock. For strict per-source
> filtering, also add a firewall rule, e.g.:
>
> ```bash
> sudo iptables -A INPUT -p tcp --dport 8080 ! -s 10.200.0.0/24 -j DROP
> ```
>
> **Config via `.env`:** `run.sh` auto-sources a `.env` file in the repo root if
> present, so you can persist `HOST_IP` / `HOST_PORT` / `BIND_CIDR` / `HF_TOKEN`
> instead of typing them each run. Copy the template and edit:
>
> ```bash
> cp .env.example .env      # then uncomment what you need
> ```
>
> Real environment variables still override `.env` (e.g. `BIND_CIDR=… make`).
> `.env` is gitignored (it may hold `HF_TOKEN`); `.env.example` is committed.

---

## Worker nodes

A second GPU host can serve models through the master's UI and `/v1` endpoint.
The worker dials the master over `wss://` (outbound only, no published ports).

Master (once; `make ui` recreates `vllm-ui`, so in-flight `/v1` streams are
cut, and a `docker restart` does **not** pick up env changes):

```bash
openssl rand -hex 32          # put it in .env as CLUSTER_KEY=<that> (>=32 chars)
make ui
```

Worker (`git pull` first). Provision once, not through the agent (its image has
no `git`, so it cannot build engine images):

```bash
make preflight ARGS=--node && make build-basalt
# only if gemma4-uncensored will run there:
BASALT_IMAGE=basalt:49ff256 BASALT_REF=49ff2569c191a55d37b43171d8cfa8fb3baf8ede ./build-basalt.sh
# .env: NODE_MASTER_URL=https://vllm.example.com  NODE_CLUSTER_KEY=<same key>  [NODE_NAME=gpu2]
make node                     # make node-logs | make node-stop
```

The UI's Manage tab has a **Connect** section: the pi extension install command,
a pi `models.json` download and an agent setup prompt (both for the models served now, with the token you pick),
and, once `CLUSTER_KEY` and a public https `UI_DOMAIN` are set, a one-line
`curl … /node/install.sh | NODE_CLUSTER_KEY=… bash` command that sets up a worker
(the command contains the cluster key).

Re-run `make node` after every `git pull` on the worker (the model list is sent
only when it connects). Rollback: remove `CLUSTER_KEY` from the master's `.env`
and `make ui`; `make node-stop` on the worker. Its running models keep running.

---

## Using it from pi

This repo is also a [pi](https://github.com/earendil-works/pi) package. Its
extension (`pi/rtx5090-vllm.ts`) asks the server which models it serves, with
their context size, output limit, image input and reasoning support, every time
pi starts. Models you start, stop or move between nodes show up in pi without
editing any `models.json`.

1. In the UI, open **Manage → Connect**, pick an API token and copy the
   **pi extension** command. It looks like this (your domain and token filled in):

   ```bash
   pi install https://<domain>/pi/rtx5090-vllm.git && mkdir -p ~/.pi/agent && \
     (umask 077; printf '%s\n' '{"url": "https://<domain>", "apiKey": "<token>"}' > ~/.pi/agent/rtx5090-vllm.json)
   ```

2. Run it once on the machine where you use pi. It installs the package from
   the UI itself (a read-only git repo the UI serves at `/pi/rtx5090-vllm.git`,
   public, no secrets) and saves the server and token in `~/.pi/agent/rtx5090-vllm.json` (mode 0600).
   Instead of that file you can export `RTX5090_VLLM_URL` and
   `RTX5090_VLLM_API_KEY`.
3. Start pi and pick a model: `/model`, or `pi --model rtx5090-vllm/<key>`.
   `pi --list-models` shows them with their limits.
4. After you start, stop or move a model while pi is open, run `/rtx5090-vllm`
   to reload the list. `/rtx5090-vllm <url> <token>` switches to another
   server or token.

Update the package with `pi update --extensions`; remove it with
`pi remove https://<domain>/pi/rtx5090-vllm.git`. If you used the static
`pi.models.json` before, delete its `vllm` provider from `~/.pi/agent/models.json`
so the models don't appear twice.

Other clients get the same metadata from `GET /v1/models`: each served model
carries `context_window` (also as vLLM's `max_model_len` and OpenRouter's
`context_length`), `max_tokens`, `input_modalities` and `reasoning`. The static
`pi.models.json` still works too: it ships pointed at `http://localhost:8090/v1`;
set `baseUrl` and `apiKey` to yours.

## Web UI

A dockerized management UI + authenticated API gateway. Switch models with a
click, tune launch flags, watch live vLLM metrics/logs/GPU stats, and gate the
OpenAI API behind named bearer tokens, each with its own limits and usage.

`make` already started it. To manage it on its own:

```bash
# .env: set UI_PASSWORD=... (required), optionally UI_HOST / UI_PORT / UI_DOMAIN
make ui                      # build + start the vllm-ui container
make ui-logs                 # follow its logs
make ui-stop                 # stop it
make test-ui                 # the UI's unit tests, in a throwaway container
# open http://<host>:8090/  → log in with UI_PASSWORD
```

The API access panel is the first thing shown: the OpenAI endpoint URL, a
copy-paste curl, and a link to the Tokens tab. Set `UI_DOMAIN` in `.env` (bare hostname,
or a full `https://` origin when behind a TLS proxy) and the UI builds the
displayed URL from it instead of the browser's address.

### A quick tour

**Hand out one endpoint and a token per client.** The whole API surface is on
the first screen: the URL to paste into any OpenAI client, a curl example, and
the bind address the model itself listens on — which only the UI can call,
wherever it binds. The **Tokens** tab issues one token per client, each with
its own expiry, allowed hours, rate limit, concurrency cap and token quota,
and shows who used the API, when, from where and how much.

![API access panel: OpenAI endpoint URL, a copy-paste curl example, and the model serving bind selector](docs/images/ui-api-access.png)

**Watch the card while it works.** The Monitor tab samples the GPU and the
engine every 5 seconds and keeps an hour of history — utilization, VRAM,
temperature, power, KV cache, generation and prefill speed, requests in flight
— plus the *effective* launch flags of the live container and a follow-mode log
tail. The screenshot below is a 27B model mid-generation: 96% GPU, 501 W,
178 tok/s.

![Monitor tab under load: live tiles, an hour of history charts, effective launch flags and a streaming log panel](docs/images/ui-monitor.png)

**Talk to the model that's running.** The Chat tab is a full chat app — streamed
markdown, collapsible reasoning for thinking models, per-reply token counts and
tok/s, and a context meter that tracks how much of the window you've used.

![Chat tab: a streamed markdown answer with the reasoning fold expanded, token count and tokens/s on the reply, and the context meter above the composer](docs/images/ui-chat.png)

**It can run code.** Turn on `PY` and the model gets a `run_python` tool. Each
call runs in a throwaway sandbox container with no network and a read-only
rootfs; matplotlib figures are captured and rendered inline, while the model
only ever sees stdout and stderr.

![Chat with the Python sandbox: generated code, an inline matplotlib bar chart, and the run_python debug log showing exit code and duration](docs/images/ui-chat-python.png)

**It can read the web.** Turn on `WEB` and the model can search and fetch pages
through [obscura](https://github.com/h4ckf0r0day/obscura), one throwaway
container per fetch. Every query, URL and duration shows inline, with the
browser engine's own trace behind an expandable debug log — so you can see
exactly what it read.

![Chat with web browsing: inline activity rows for each search and fetch, an expandable obscura debug log, and the model reasoning over what it found](docs/images/ui-chat-browsing.png)

**And you can share the result.** One click publishes a read-only copy at an
unguessable URL. Tick *Live* and viewers follow the conversation as it streams;
revoking kills the link instantly.

![Share panel: a public share URL with copy button, the Live checkbox for real-time following, and a Stop sharing button](docs/images/ui-chat-share.png)

### Everything it does

- **Model switching** — every model in the lineup as a card; Start/Stop/switch
  with a confirmation. Boot progress is streamed (download → load → ready),
  and crash-loops from bad overrides are detected and surfaced.
- **Model details** — per-model override form (`--max-model-len`,
  `--gpu-memory-utilization`, `--max-num-seqs`, `--max-num-batched-tokens`,
  `--kv-cache-dtype`, free-form extra args). Overrides are appended after the
  verified per-model flags (last-wins), persisted across restarts, and never
  written back into `run.sh`. A reset button returns to the verified defaults.
- **Monitor tab** — live tiles from vLLM `/metrics` (tokens/s, KV-cache usage,
  running/waiting requests, TTFT, spec-decode acceptance) plus an hour of
  history charts sampled every 5 s server-side (GPU utilization, VRAM,
  temperature, power, KV cache, generation/prefill speed, requests) with
  hover crosshairs; below them the effective launch flags of the live
  container, `nvidia-smi` details, and a follow-mode log panel. (A
  `RUNTIME=llamacpp` model publishes fewer counters than vLLM — no KV-usage
  ratio and no latency histograms — so those tiles read `—`.)
- **Tokens tab** — any number of named API tokens. Each can be enabled or
  disabled, rotated (new secret, same identity and stats) or deleted, and
  carry an expiry, allowed hours (weekday sets and an hour range in a chosen
  timezone, with Always/Weekends/Weekdays presets), a requests-per-minute
  limit, a cap on concurrent requests and an LLM-token quota per day or
  month. Denials use OpenAI's error shape (`401 invalid_api_key`,
  `403 token_disabled|token_expired|outside_allowed_hours`,
  `429 quota_exceeded|rate_limited|too_many_concurrent` with `Retry-After`).
  Per-token status, totals, last use (time and IP), hourly charts for 24 h /
  7 d / 30 d and a log of recent requests (metadata only, never bodies).
  Usage comes from the engine's `usage`; a stream cut short is charged an
  estimate. The client IP is the TCP peer: behind another reverse proxy it is
  that proxy's address.
- **Web browsing in chat** — the model can search the web and read pages,
  powered by [obscura](https://github.com/h4ckf0r0day/obscura) (a headless
  browser engine; one throwaway `docker run` per fetch — `run-ui.sh` pulls the
  image). On by default via the `Web` toggle in the composer; tool calls show
  as an inline activity block (queries, URLs, durations) with an expandable
  browsing debug log (obscura's tracing output). Search uses DuckDuckGo's
  HTML endpoint; obscura's private-network/SSRF protection is intentionally
  left on, and fetched content is treated as untrusted data. Requires a model
  with an active `--tool-call-parser` (all lineup models qualify).
- **Python execution in chat** — a `Py` toggle (on by default) gives the
  model a `run_python` tool: each call executes in a throwaway sandbox
  container (`vllm-pysandbox`, built by `run-ui.sh`) with numpy, pandas,
  matplotlib, scipy, sympy, pillow and networkx baked in — **no network,
  read-only rootfs, 1 GB/2-cpu/30 s limits**, run as nobody. Open matplotlib
  figures are captured automatically and rendered inline in the chat
  (ChatGPT-style); the model sees stdout/stderr, the human sees the charts.
  Each run's code and output sit in a collapsible fold.
- **Chat tab** — a ChatGPT-style chat with whatever model is running:
  streamed responses with markdown rendering, collapsible reasoning for
  thinking models, multiple conversations (kept in your browser's
  localStorage), a system-prompt/temperature/max-tokens panel, stoppable
  generation, and file uploads — text files are inlined into the message as
  fenced code blocks; images go as vision input (gated on the running model
  actually having vision); **PDFs** are converted server-side (poppler):
  text-layer extraction for normal PDFs on any model, and page-image
  rendering for scanned PDFs when a vision model is running; **DOCX** text
  is extracted too. Other binary formats are rejected with a clear message. Conversation management: **rename** sessions (pencil or
  double-click), **export to Markdown** (per chat, includes reasoning and
  browsing activity), search across chats, per-message **copy**,
  **regenerate** the last reply, and **edit & resubmit** a user message
  (truncates and regenerates from that point). Each reply is stamped with
  the model that produced it, a timestamp, and measured tokens + tok/s.
  **Share Chat**: a button creates a public read-only link under an
  unguessable URL (`/share/<192-bit token>` — possession of the link is the
  credential; `noindex`, revocable, dies instantly on revoke). With the
  **Live** option, viewers follow the conversation in real time as replies
  stream (the owner's browser pushes updates; viewers poll until the share
  goes static). Debug logs, tool stdout and text-file contents are stripped
  before anything leaves the browser.
  A **context meter** above the composer shows live utilization of the
  model's effective context window (from the stream's `prompt_tokens`), and
  a **Compact** button replaces the conversation with a model-written
  summary that stays in context (viewable in a fold, included in exports) —
  freeing the window while preserving continuity.

**Security model.** The UI is password-gated (`UI_PASSWORD`). The UI also
serves the OpenAI API at `http://<host>:8090/v1` as a reverse proxy that
requires `Authorization: Bearer <token>` with a token from the Tokens tab.
Where the *model itself* listens is
configurable from the API access panel ("Model serving bind"): by default it
follows `.env` (`HOST_IP` / `BIND_CIDR` / `HOST_PORT`), with presets for
`127.0.0.1` (loopback), each of the host's configured network addresses, or
`0.0.0.0`. **The model port takes only the UI's internal key**: UI launches
pass `upstream_key` from `ui/data/state.json` to the engine (`VLLM_API_KEY`),
a key no client holds, so every client goes through the proxy and its token
checks, wherever the model binds (only `/health` and `/metrics` stay
unauthenticated, for the healthcheck and monitoring). The proxy authenticates
upstream with the key the live container was launched with. `make` does the
same: it passes `upstream_key` to the model it starts, and refuses to start a
model when it cannot read a key. A container started before this change keeps
its old key until a UI or `make` launch re-creates it. Set `VLLM_API_KEY` in
`.env` to gate bare `make run` launches too:

```bash
curl http://<host>:8090/v1/chat/completions \
  -H "Authorization: Bearer <token from the UI>" \
  -H "Content-Type: application/json" \
  -d '{"model":"default","messages":[{"role":"user","content":"hi"}]}'
```

A bare `make run` from a shell keeps its own binding behavior (`HOST_IP` /
`BIND_CIDR`) — the UI detects and manages externally-launched containers too,
whatever address they bound.

**TLS.** Set `UI_TLS=1` (with `UI_DOMAIN`, optional `TLS_EMAIL`) in `.env`
and `run-ui.sh` obtains a real Let's Encrypt certificate via acme.sh
**TLS-ALPN-01** and serves the UI + OpenAI proxy at `https://<domain>/` —
**always on port 443** (`UI_PORT` is ignored; TLS on other ports is not
supported). Plain http hitting 443 or 80 redirects to https. Renewal is
fully automatic: a daily task launches a detached helper that briefly stops
the UI to free :443, renews, and restarts it (~30 s every ~60 days). The
only requirement: **public inbound port 443** must reach the host (open
`443/tcp` — and optionally `80/tcp` — in your firewall). Without TLS,
password and token travel in plaintext — keep the UI behind a VPN.
`UI_DOMAIN` may list several hostnames, comma-separated (first = primary): one
certificate covers them all, each serves the whole UI and API, and changing the
list re-issues the certificate on the next `make ui`.

How it runs: the `vllm-ui` container mounts the docker socket and the repo (at
its identical host path) and drives `./run.sh` — the hand-tuned launch configs
stay the single source of truth. `make ui-stop` / `make ui-logs` manage it; the
UI's own state (tokens, the model key, overrides, usage counters) lives in
`ui/data/` (gitignored, files mode 0600).

---

## Model lineup

Nine models, each filling a specific role. `make list` prints the keys,
`make run` with no `MODEL` gives an interactive picker, and `./run.sh --help`
dumps the full per-model rationale (the VRAM math and OOM boundaries).

`gpt-oss` runs on the vLLM image; `qwen4-uncensored(-fast)`,
`qwen38-uncensored-basalt`, `defender`, `inkling2-mini`, `qwen38-flash-next`, `deepseek-uncensored` and `gemma4-uncensored` on Basalt — see [Three runtimes](#three-runtimes) below. Measured speed for every
key is in [Speed](#speed-measured-on-one-rtx-5090).

| key                | params        | quant      | ctx (5090) | vision | role |
|--------------------|---------------|------------|------------|--------|------|
| `qwen4-uncensored` | 35B MoE, 3B act.+vis | MXFP8 experts+DFlash2 | **1M** | ✓ | ⭐ **Qwen4-35B-A3B** abliterated, **8-bit** ([KokoAdvice](https://huggingface.co/KokoAdvice/Qwen4-35B-A3B-Uncensored-MXFP8-Basalt), 57.6 GB pack) on **Basalt**: ~360 t/s, 21K t/s prefill, 1M read in 62 s, up to 64 slots |
| `qwen4-uncensored-fast` | 35B MoE, 3B act.+vis | NVFP4 experts+DFlash2 | **1M** | ✓ | The same model 4-bit ([Shockem, Heretic ARA](https://huggingface.co/Shockem/Qwen4-35B-A3B-Abliterated-NVFP4-Basalt): 3/100 refusals, KL 0.048): fastest entry (~440 t/s, 34K t/s prefill) |
| `muse-uncensored` | 30B dense+vis | NVFP4 (Meta QAD)+DFlash2 | **1M** | ✓ | Meta's Muse Glimmer 1.5 30B abliterated ([Bzzimmy](https://huggingface.co/Bzzimmy/Muse-Glimmer-1.5-30B-NVFP4-Uncensored): 4-5/100 refusals per the publisher), pack built locally from Meta's NVFP4 release; ~240 t/s, 13K t/s prefill |
| `qwen38-uncensored-basalt`| 27B dense+vis | NVFP4+DFlash2 | 262K | ✓ | ⭐ The same abliterated RVN weights on **Basalt**: ~2–3× the decode, ~5× the prefill, slots from a shared KV pool; pack built locally on first run |
| `defender`         | 27B dense+vis | NVFP4+DFlash2 | 262K | ✓ | [BLACKBOX AI's Defender-1.0-27B](https://huggingface.co/blackboxai-org/defender-1.0-27b): Qwen3.8-27B fine-tuned (SFT + DPO) for security agents — crash reproduction, patch verification. ~190 t/s. Released only in FP32, so the pack is quantized + built locally on first run (109 GB download, ~12 min of GPU) |
| `inkling2-mini`    | MoE, 3.4B act.| NVFP4 experts | 524K (1M boots) | ✓ | ⭐ [Inkling 2 Mini](https://huggingface.co/jesdga/Inkling-2-Mini-Basalt) (Thinking Machines) on **Basalt**: ~280 t/s, slots from a shared KV pool |
| `deepseek-uncensored` | DeepSeek-V4.1-Flash MoE (384 experts, top-6)+vis | UD-IQ2_XXS | **1M** | ✓ | ⭐ **Biggest model here**: DeepSeek V4.1 Flash **1214** abliterated ([OpenUncensored, jamessmhong pack](https://huggingface.co/jamessmhong/DeepSeek-V4.1-Flash-1214-OpenUncensored-Basalt), 289 GiB) on **Basalt**, experts offloaded card → RAM → NVMe: ~28 t/s, the best MMLU-Pro here. **Needs ~110 GB of free RAM and a fast NVMe** |
| `qwen38-flash-next` | 125B MoE, 6B act.+vis | NVFP4 experts+MTP | **1M** | ✓ | **Qwen3.8-Flash-Next**, the open preview of the Qwen4 architecture (stock, [jesdga pack](https://huggingface.co/jesdga/Qwen3.8-Flash-Next-Basalt), 122.6 GiB) on **Basalt**, experts in RAM: ~180 t/s, 1M read in 108 s. **Needs ~70 GB of free RAM**; censored |
| `gemma4-uncensored` | 26B MoE, 4B act.+vis | NVFP4 experts+drafter | 262K | ✓ | ⭐ **Gemma 4 26B A4B** abliterated ([llmfan46's ultra Heretic](https://huggingface.co/llmfan46/gemma-4-26B-A4B-it-ultra-uncensored-heretic): 3/100 refusals; [reah74 pack](https://huggingface.co/reah74/Gemma-4-26B-A4B-it-ultra-uncensored-heretic-Basalt), 17.2 GiB) on **Basalt**: ~395 t/s, 24K t/s prefill, up to 64 slots. Pins a post-0.8.0 Basalt build that fixes Gemma 4 tool calls |
| `gpt-oss`          | 21B/3.6B MoE  | MXFP4      | 131K       | —      | OpenAI open weights, `Reasoning: low/med/high` |

`ctx` = verified boot + completion ceiling on a single 32 GB card.
The container tracks `vllm/vllm-openai:latest` (currently **0.35.0**; every vLLM
entry re-verified on it 2026-12-11). An entry a newer release breaks gets pinned
in `run.sh` (`VLLM_IMAGE=`, pulled automatically); none is pinned today.

Entries **removed 2026-12-11** as superseded (each dominated by a newer
entry in the same role): the Qwen3.6 family (`qwen36`,
`qwen36-fast`, `qwen36-27b-awq/-nvfp4/-unsloth`), the stock Qwen3.8-27B vLLM
flavors (`qwen38-27b/-fast/-vision`, 26–56 t/s), `qwen38-uncensored` (the same
RVN weights now run on Basalt, ~2× faster), `qwen3-coder` (dominated by
`qwen4-uncensored`), `gemma4-vision` (67 t/s; `qwen4-uncensored` and
`inkling2-mini` read images at 280–360 t/s), `qwen38-fable` (~4× slower than
`qwen4-uncensored`, with half the context), and
the Nemotron Mamba2 MoEs `cascade2` and `nemotron3` (34–47 t/s decode on vLLM).

### Speed (measured on one RTX 5090)

`make bench-speed` (`./bench-speed.sh [key ...]`) boots each key, measures it and
stops it; rows land in `bench-speed-results.txt`. Measured 2026-12-10/11 (the
`qwen4-uncensored` row 2026-12-10), each key on its own engine as shipped, every
key with its shipped flags — drafting/MTP on where it ships, one slot where it
ships with one:

- **decode** — tokens/s of one streamed ~1K-token prose answer (thinking off
  where the template allows), timed from the first token
- **ttft** — seconds to that answer's first token (short prompt)
- **prefill** — prompt tokens/s reading a fresh ~16K-token prompt
- **4 at once** — total tokens/s with four such answers in flight (what several
  agents sharing the server get together; a one-slot model serves them in turn,
  so this equals its decode)

| key | engine | decode t/s | ttft s | prefill t/s (16K) | 4 at once t/s |
|---|---|---:|---:|---:|---:|
| `qwen4-uncensored-fast` | Basalt 0.7.2 | **464** | 0.06 | **35,770** | **963** |
| `qwen4-uncensored` | Basalt 0.7.2 | 358 | 0.07 | 21,182 | 700 |
| `gpt-oss` | vLLM 0.35 | 314 | 0.02 | 23,882 | 964 |
| `gemma4-uncensored` | Basalt 49ff256 | 395 | 0.02 | 24,234 | 692 |
| `muse-uncensored` | Basalt 0.10.0 | 238 | 0.06 | 12,919 | 506 |
| `inkling2-mini` | Basalt 0.7.2 | 272 | 0.04 | 19,894 | 536 |
| `qwen38-uncensored-basalt` | Basalt 0.7.2 | 203 | 0.08 | 14,658 | 494 |
| `defender` | Basalt 0.7.2 | 192 | 0.08 | 14,779 | 483 |
| `qwen38-flash-next` | Basalt 0.7.2 | 180 | 0.27 | 6,981 | 205 |
| `deepseek-uncensored` | Basalt 0.7.2 | 28 | 0.90 | 2,236 | 30 |

Reading it: Basalt and the light MoE `gpt-oss` lead;
`qwen38-flash-next` and `deepseek-uncensored` (packs 4–8× the card, served
partly or mostly from RAM and NVMe) are bound by host memory bandwidth, not the
card. The
stock Qwen3.8-27B ran at 23–56 t/s on vLLM (those entries were removed); the
same 27B runs ~2–3× faster in decode on llama.cpp with MTP and ~5–7× on Basalt.
Drafting speeds depend on the text: structured or repetitive output drafts far
better than prose (Basalt's own numbers for Inkling: 613 t/s structured).

How *good* they are is measured with four standard benchmarks run through
Inspect, thinking off — [benchmarks/STANDARD.md](benchmarks/STANDARD.md):
CyberMetric (security knowledge), BFCL (function calling), MMLU-Pro and
BigCodeBench-Hard. The lineup lands within a few points of each other (mean
69.6–71.5%; `qwen38-flash-next`, `inkling2-mini` and `gemma4-uncensored` on
top, `deepseek-uncensored` best on MMLU-Pro), except `gpt-oss` (58.4%: it
cannot call tools in parallel). The 8-bit and 4-bit Qwen4 packs tie.

### Three runtimes

`run.sh` carries a `RUNTIME` per model: `vllm`, `basalt` (most of the lineup)
or `llamacpp` (a llama.cpp fork, unused today). Everything around the engine stays the same — container
name and port, the `vllm.model-key` label, the bearer token, `/health` and
`/metrics` for the healthcheck and watchdog, the UI and its proxy.

#### llama.cpp fork

`RUNTIME=llamacpp` launches prism-ml's llama.cpp fork (`llama-server`) instead of
vLLM. No entry uses it today: it came in for `bonsai2` (removed 2026-12-11), a
ternary Qwen3.8-27B whose weights only the fork can run — 402 of its tensors use
ggml type id 142 and a Walsh-Hadamard activation transform, and any other loader
returns fluent garbage instead of an error. The fork also runs ordinary GGUFs,
so the runtime stays for future GGUF entries.

Everything around it is unchanged: same container name and port, same
`vllm.model-key` label, the same alias list (via `--alias`), the same bearer
token (via `LLAMA_API_KEY`), and `/health` + `/metrics` for the healthcheck and
watchdog (llama-server keeps `/metrics` behind the token; the watchdog and UI
send it). Override-panel flags are translated, keeping vLLM's meaning:
`--max-num-seqs N` becomes `-np N --kv-unified`, so every slot still gets the
full context. A GGUF entry fetches only the files it names (`GGUF_FILE`,
`MMPROJ_FILE`), never the whole repo. The image is built on first use, or with:

```bash
make build-llamacpp
```

It detects your GPU's compute capability, fetches the fork at a pinned, verified
commit (`build-llamacpp.sh`; `FORK_REF=prism` tracks the branch tip instead,
untested) and compiles CUDA kernels for that one architecture (~20 min).

#### Basalt

[Basalt](https://github.com/jesdga95/basalt) (MIT) is a Blackwell-only engine
for `.basalt` packs: one file holding the weights, vision encoder, tokenizer,
chat template and a speculative drafter. On this card it is the fastest engine
in the repo by a wide margin — the same RVN weights run ~2–3× faster in decode
and ~5× faster in prefill than on llama.cpp, and Qwen4-35B-A3B decodes at
~360–440 t/s — and it can spill a MoE's least-used experts to RAM (how `inkling2-mini`
boots at 1M) or keep a lookup table in RAM (Qwen4's 10.7 GiB n-gram embedding,
`--ple-io ram`, which is how `qwen4-uncensored` fits 1M on the card; at 8
bits it also leaves ~5.6 GiB of experts in RAM).

```bash
make build-basalt          # image from upstream's Dockerfile, pinned release (run.sh also does this on a miss)
```

- **Packs** come from Hugging Face like any weights (`inkling2-mini`,
  `qwen4-uncensored-fast`; `qwen4-uncensored`'s is published in two parts,
  which run.sh joins and checks against the publisher's sha256), or are
  built locally when nobody publishes one: `qwen38-uncensored-basalt` converts
  Dirys' NVFP4 checkpoint of RVN with Basalt's own converter on first launch
  (`./build-basalt-pack.sh qwen38-rvn`, about a minute of CPU). That checkpoint
  lost Qwen3.8's MTP layer on its way through GGUF, so the recipe grafts the
  stock one back in (range-read from the official release — RVN never touched
  it) and adds z-lab's DFlash 2 drafter. `defender` goes one step further:
  its only release is FP32, so the `defender` recipe first quantizes it to the
  same NVFP4A16 layout with llm-compressor's GPTQ (`quantize-nvfp4.py`, ~12 min
  on the card), then converts it the same way. `muse-uncensored` converts
  Bzzimmy's edit of Meta's NVFP4 release plus Meta's drafter
  (`./build-basalt-pack.sh muse-uncensored`, 19 GB download, under a minute).
- **One model name.** Basalt answers only to its key and returns 404 for
  anything else, so `default`/`gpt-4`-style aliases don't apply on its direct
  port. The UI proxy (and the Chat tab) rewrite the request's `model` for you,
  so clients going through the UI can send anything.
- **Slots** come from one elastic KV pool (Basalt ≥ 0.7, which dropped
  `--parallel`): up to 64 requests run at once, any of them may grow to the
  whole `--max-context`, and requests queue when the pool is full.
  `--max-running N` caps them (Basalt 0.7.2 made it default to 1, so every
  entry sets 64). 4 requests at once give 970 / 700 / 537 / 477 t/s in total on
  `qwen4-uncensored-fast` / `qwen4-uncensored` / `inkling2-mini` /
  `qwen38-uncensored-basalt`.
- Override-panel flags are mapped too: `--max-model-len` → `--max-context`,
  `--max-num-seqs` → `--max-running`.

### Picking one at a glance

- **Newest Qwen, uncensored, fast, 1M context** → `qwen4-uncensored` (Qwen4-35B-A3B 8-bit on Basalt, ~360 t/s, 64 slots) — or `qwen4-uncensored-fast` (4-bit, ~440 t/s)
- **Fast, agentic, vision, 524K context** → `inkling2-mini` (Basalt, ~280 t/s)
- **Uncensored and accurate, several agents at once** → `qwen38-uncensored-basalt` (RVN on Basalt, ~200–325 t/s, 262K)
- **Security agent (crash reproduction, patch verification)** → `defender` (BLACKBOX AI's Qwen3.8-27B fine-tune on Basalt, ~190 t/s, 262K)
- **Biggest Qwen, accurate, vision, 1M** → `qwen38-flash-next` (Qwen3.8-Flash-Next on Basalt, ~180 t/s; stock; needs ~70 GB free RAM)
- **Biggest model, DeepSeek, uncensored, 1M** → `deepseek-uncensored` (DeepSeek-V4.1-Flash-1214 on Basalt, ~28 t/s; needs ~110 GB free RAM + fast NVMe)
- **Google Gemma 4, uncensored, fast, vision** → `gemma4-uncensored` (26B MoE on Basalt, ~395 t/s, 262K)
- **Meta Muse Glimmer 1.5, uncensored, dense, 1M, best single-call tool use** → `muse-uncensored` (30B on Basalt 0.10, ~240 t/s; pack built locally)
- **OpenAI weights with a reasoning dial** → `gpt-oss` 

---

## How it works

- vLLM runs in the `vllm/vllm-openai:latest` Docker container, one model at a
  time, bound to `:8080`.
- Weights live in `./cache/` using HuggingFace's
  `models--<user>--<repo>/snapshots/<rev>/` layout and are bind-mounted into
  the container (no network at serve time).
- `--served-model-name` registers a long list of **aliases** (`default`, every
  model key, plus generic placeholders like `gpt-4`, `llama`, `model`). Any of
  those route to whatever model is currently loaded, so clients that hardcode a
  model ID work without reconfiguration.
- Per-model launch flags live in `select_model()` in `run.sh`. They are
  measured fits for 32 GB — read the inline comments before changing them.

`make help` lists every target; each one wraps a script, and the scripts below
stay directly runnable if you prefer them:

```
Makefile                # make — brings the whole stack up; make help lists targets
up.sh                   # make up   — preflight → UI → model → wait → report
preflight.sh            # make preflight — host checks, halts with instructions
run.sh                  # main launcher: ./run.sh (picker) | ./run.sh <model> [args]
download-model.sh       # ./download-model.sh <user/repo> [glob] | --all
build-llamacpp.sh       # build the llama.cpp fork image (RUNTIME=llamacpp models)
stop-vllm.sh            # docker rm -f vllm
update-vllm.sh          # docker pull vllm/vllm-openai:latest
logs-vllm.sh            # docker logs -f --tail 200 vllm
watchdog-vllm.sh        # restart the container if it hangs (schedule via cron/systemd)
test-chat.sh            # one-shot chat completion against the server
test-all-models.sh      # boot every model, health-check, completion, summarize
bench-ctx.sh            # context-ceiling sweep across the lineup
run-ui.sh               # web UI + token-gated API proxy (see "Web UI" above)
stop-ui.sh, logs-ui.sh  # manage the vllm-ui container
ui/                     # the UI app (FastAPI + vanilla JS, runs in Docker)
cache/                  # downloaded weights (gitignored)
```

### Resilience — keeping the served model up

The container is launched to survive failure, not just to start:

- **Restart on crash / reboot.** The container runs with `--restart unless-stopped`
  (override with `RESTART_POLICY=...`). If vLLM exits — OOM, CUDA error, assert —
  or the host reboots, Docker brings it back automatically (with exponential
  backoff, so a genuinely broken config won't hammer the GPU). It stays down only
  when you `make stop` it. *Verified:* killing the engine process restarts the
  container and it recovers to `healthy` on its own.
- **Healthcheck.** Docker probes `/health` (`docker ps` shows `healthy`/`unhealthy`).
  A long `--health-start-period` (5 min) avoids false alarms during slow model
  loads + autotune warmup.
- **Hang recovery.** Docker's restart policy only fires when the process *exits* —
  a deadlocked-but-alive server never does. `watchdog-vllm.sh` closes that gap
  — including **livelocks** where `/health` keeps answering while a wedged
  request burns the GPU at ~zero tokens/s (it snapshots the `/metrics` token
  counters and restarts when they freeze with requests running):
  it restarts the container once it's been `unhealthy` for a couple of checks.
  Schedule it (one-shot, don't loop):

  ```bash
  # cron — every minute
  * * * * * /home/you/rtx5090-vllm/watchdog-vllm.sh >> /home/you/rtx5090-vllm/logs/watchdog.log 2>&1
  ```

  or a `systemd` `Type=oneshot` service driven by a `OnUnitActiveSec=60s` timer.

### Common overrides

```bash
# Push context above the per-model default:
make run MODEL=gpt-oss ARGS="--max-model-len 65536"

# Free more VRAM for KV:
make run MODEL=gpt-oss ARGS="--gpu-memory-utilization 0.97"

# Different bind address / port:
HOST_IP=127.0.0.1 HOST_PORT=9090 make run MODEL=gpt-oss

# Any extra vllm serve args are forwarded verbatim:
make run MODEL=gpt-oss ARGS="--max-num-seqs 64"
```

`make run` starts the model alone; `make up` (the default) is the one that also
brings up the UI and waits for health. A `RUNTIME=llamacpp` model takes
llama-server flags instead, and `run.sh` translates the vLLM spellings above —
see [Three runtimes](#three-runtimes).

Arg precedence is last-wins: shared defaults → per-model flags → your CLI args.

### Download ahead of time

```bash
make download-all                                        # every model in the lineup
make download REPO=openai/gpt-oss-20b                    # a specific repo
make download REPO=user/repo GLOB="*.gguf"               # just the matching files
```

Export `HF_TOKEN=hf_...` to avoid unauthenticated HuggingFace rate limits.

---

## Notes on the RTX 5090 (Blackwell)

The 32 GB of VRAM is the binding constraint: weights + KV cache + activations +
CUDA-graph buffers must all fit. After a ~20 GB weight load you have ~10 GB for
everything else.

**Quant format ranking for throughput × quality on sm_120:**

1. **NVFP4** — native FP4 tensor-core path, no dequant, best precision at 4-bit.
2. **MXFP4** — same FP4 path, slightly different scale layout (gpt-oss MoE).
3. **AWQ INT4** — mature, dequants to FP16/BF16; a step slower than NVFP4 but
   often the most *robust* and, in practice, faster to decode on some kernels.
4. **GPTQ INT4** — similar to AWQ, marginally slower.
5. **FP8** — usually too big for 32 GB above ~13B params.
6. **GGUF** — *not supported by vLLM*; use [llama.cpp](https://github.com/ggml-org/llama.cpp).

### Context-maximization ladder

Want max context without OOM? Apply in order:

1. Read the model's `config.json` → `max_position_embeddings` is the hard
   native ceiling (above it vLLM errors, it doesn't OOM).
2. Try native ctx + `--kv-cache-dtype fp8`. Check the boot log for
   `Available KV cache memory: N GiB`.
3. OOM by ≤1 GB → bump `--gpu-memory-utilization` from 0.92 toward 0.97
   (~300 MB per 0.01 step; don't exceed 0.97, the allocator needs headroom).
4. OOM by 1–3 GB → add `--enforce-eager` (frees ~2.5 GB of CUDA-graph memory;
   costs ~6% decode and hurts TTFT on big prefills). Optionally lower
   `--max-num-seqs`.
5. OOM by more → drop `--max-model-len` to the value vLLM prints in the error.

### Tool-call parser cheat sheet

A mismatched `--tool-call-parser` is the most common "it kind of works but tool
calls are broken" failure. The call leaks into `content` as raw text instead of
populating `tool_calls`. Common parsers:

| parser        | emitted format                                          | used by |
|---------------|---------------------------------------------------------|---------|
| `qwen3_coder` | `<tool_call>...<function=...>...</tool_call>` XML        | Qwen3-Coder, Nemotron |
| `gemma4`      | `<\|tool_call>call:NAME{args}<tool_call\|>`             | Gemma 4 family |
| `openai`      | OpenAI JSON / function_call                             | gpt-oss, OpenAI clones |

`--reasoning-parser` is separate; it splits `<think>` blocks into the response's
`reasoning` field (`qwen3`, `nemotron_v3`, `openai_gptoss`, …).

> vLLM ≥0.22.1 renamed the response field `reasoning_content` → `reasoning`.
> Clients reading the chain-of-thought should handle both.

---

## Gotchas

- **One container, one port.** Only one model serves at a time on `:8080`.
  `run.sh` stops any previous container before starting. Switching models means
  `make MODEL=<other>` (30–120s reload).
- **Root-owned cache after first run.** The container runs as root internally,
  so `cache/` and `logs/` end up root-owned, which breaks user-mode
  `hf download`. Fix once: `sudo chown -R "$USER:$USER" cache logs`.
- **Recurrent hybrids may need prefix caching off on vLLM.** DeltaNet/Mamba
  layers carry a recurrent state not reflected in KV blocks; on older vLLM
  prefix caching produced wrong outputs. Already handled per-model (`--no-enable-prefix-caching` +
  `--max-num-batched-tokens 4096`).
- **compressed-tensors vs awq_marlin.** Some AWQ quants ship as
  `compressed-tensors`. If vLLM complains the quantization method doesn't match,
  drop `--quantization` and let it auto-detect.
- **Mount the whole cache tree.** HF snapshots symlink into `blobs/`; bind-mount
  the entire `cache/` dir, not just one snapshot, or the symlinks break inside
  the container. `run.sh` already does this.

---

## Adding a model

1. Confirm on-disk weight size leaves room for KV (≤ ~20 GB is comfortable on
   32 GB; > 26 GB will OOM at any useful context).
2. Prefer NVFP4 → MXFP4 → AWQ on Blackwell. Avoid GGUF (use llama.cpp).
3. Verify the chat template matches a vLLM-registered tool-call parser **before**
   committing to a download.
4. Add a `case <key>)` block in `select_model()` (`run.sh`) with the launch
   flags and a comment explaining the VRAM/context math.
5. Add the key + description to the `MODELS` array and `SERVED_ALIASES`.
6. Add the repo to `DEFAULT_REPOS` in `download-model.sh`.
7. Verify with `make test-all MODEL=<key>`.
