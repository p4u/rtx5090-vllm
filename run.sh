#!/usr/bin/env bash
# ─── vLLM launcher for the RTX 5090 ─────────────────────────────────────────
# Target hardware:
#   GPU: RTX 5090 (32 GB VRAM, Blackwell sm_120, native NVFP4/MXFP4 tensor cores)
#   CPU: any modern x86_64
#   RAM: 32 GB+ recommended
#
# vLLM runs inside a Docker container (image: vllm/vllm-openai:latest).
# Weights live in ./cache and are bind-mounted into the container so the
# server starts without touching HuggingFace at runtime. If the weights for
# the chosen model are missing, this script downloads them first.
#
# Exposes an OpenAI-compatible HTTP API on http://<HOST_IP>:8080/v1.
# Only one container can bind the port at a time.
#
# Each launch aliases the loaded model under many names (`default`, every
# model key below, plus the generic placeholders OpenAI clients tend to send)
# so any familiar model ID routes to whatever is currently booted. See
# SERVED_ALIASES below.
#
# ─── Usage ──────────────────────────────────────────────────────────────────
#   ./run.sh                           # pick a model (numbered menu), start server
#   ./run.sh <model>                   # start detached — tail with ./logs-vllm.sh
#   ./run.sh <model> -d                # same (always detached; -d kept for compat)
#   ./run.sh <model> [vllm args...]    # extra args forwarded to `vllm serve`
#   ./run.sh --help | -h               # this block
#   ./run.sh --list                    # list model keys only
#
# Stop a running container with ./stop-vllm.sh (docker rm -f vllm).
# Pull the latest image with ./update-vllm.sh.
#
# ─── Model lineup (measured on RTX 5090) ────────────────────────────────────
# Image is vllm/vllm-openai:latest; entries a newer release broke are pinned in
# their case block (VLLM_IMAGE=...). Re-check a model if its numbers look off
# after an image pull. REMOVED as superseded (2026-12-11): the Qwen3.6 entries
# (qwen36, qwen36-fast, qwen36-27b-awq/-nvfp4/-unsloth → Qwen4-35B-A3B and
# Qwen3.8-27B), qwen3-coder (dominated by qwen4-uncensored), gemma4-vision
# (67 t/s; qwen4/inkling read images
# at 280-360 t/s), the stock Qwen3.8-27B vLLM flavors (qwen38-27b/-fast/-vision,
# 26-56 t/s → qwen38-uncensored-basalt, same model at ~200 t/s) and the
# llama.cpp RVN build (qwen38-uncensored → the same weights on Basalt, ~2x
# faster) and qwen38-fable (DavidAU's Qwen3.8 fine-tune on llama.cpp, ~4x
# slower than qwen4-uncensored with half the context); cascade2 and nemotron3 (Nemotron Mamba2 MoEs,
# 34-47 t/s decode on vLLM); bonsai2 (prism-ml's ternary Qwen3.8-27B on
# llama.cpp: 6.8 GB of weights at ~155 t/s — qwen4-uncensored beats it on
# everything but download size). REMOVED 2026-12-17: gemma4, the stock
# Gemma 4 26B A4B AWQ on vLLM → gemma4-uncensored, the same model abliterated
# on Basalt (1.7x the decode, 64 slots, vision). Earlier: the LilaRest
# text-only Gemma 4 (gemma4-coder; its quantized lm_head breaks vLLM >= 0.24).
#
# Only gpt-oss runs on that vLLM image now. A second engine, RUNTIME=llamacpp (a
# locally-built prism-ml llama.cpp fork, ./build-llamacpp.sh), stays supported
# for GGUF entries, though none is in the lineup since bonsai2 left.
# inkling2-mini, qwen4-uncensored(-fast), muse-uncensored, qwen38-uncensored-basalt, defender,
# qwen38-flash-next, deepseek-uncensored and gemma4-uncensored run on a third engine, Basalt (RUNTIME=basalt,
# ./build-basalt.sh): its .basalt pack format is readable by nothing else.
#
#   model              params         quant         ctx     tool-parser   notes
#   ─────────────────  ─────────────  ────────────  ──────  ────────────  ─────────────────
#   qwen4-uncensored   MoE 3B act+vis MXFP8+DFlash2 1M     engine        ⭐ Qwen4-35B-A3B abliterated, 8-bit, ~360 t/s, 21K t/s prefill, 64 slots [Basalt]
#   qwen4-uncensored-fast MoE 3B act  NVFP4+DFlash2 1M     engine        Same model family 4-bit (Heretic ARA): ~440 t/s, 34K t/s prefill [Basalt]
#   muse-uncensored    30B dense+vis  NVFP4+DFlash2 1M     engine        Meta Muse Glimmer 1.5 abliterated, ~240 t/s, 13K t/s prefill, 64 slots [Basalt 0.10; pack built locally]
#   qwen38-uncensored-basalt 27B+vis NVFP4+DFlash2 262K  engine      ⭐ RVN uncensored on Basalt, ~200-325 t/s, 14.7K t/s prefill, KV-pool slots [Basalt]
#   defender           27B+vis NVFP4+DFlash2 262K  engine        BLACKBOX AI security-agent fine-tune of Qwen3.8-27B, ~190 t/s [Basalt; pack built locally]
#   inkling2-mini      MoE 3.4B act   NVFP4 experts 524K    engine        ⭐ Inkling 2 Mini, ~280 t/s, vision, KV-pool slots, 1M boots [Basalt]
#   qwen38-flash-next  125B MoE 6B act NVFP4+MTP    1M     engine        Qwen4-architecture preview, stock, 122 GiB pack (experts in RAM), ~180 t/s [Basalt; ~70 GB free RAM]
#   deepseek-uncensored DS-V4.1-Flash  UD-IQ1_M      1M     engine        DeepSeek V4.1 Flash abliterated, 243 GiB pack offloaded to RAM+SSD, ~33 t/s [Basalt; 64+ GB RAM]
#   gemma4-uncensored  26B MoE 4B act NVFP4+drafter 262K engine        Gemma 4 abliterated (ultra Heretic), ~395 t/s, 24K t/s prefill, vision, 64 slots [Basalt; fixed-engine pin]
#   gpt-oss            21B/3.6B MoE   MXFP4         131K    openai        ~314 t/s; Reasoning: low|medium|high
#
#   ctx = verified boot+completion ceiling on a single 32 GB 5090.
#
# ─── Picking one at a glance ────────────────────────────────────────────────
#   Newest Qwen, uncensored, fast, 1M?      → qwen4-uncensored (Qwen4-35B-A3B abliterated, 8-bit, Basalt)
#   ...and even faster, 4-bit?              → qwen4-uncensored-fast
#   Fast + vision + agentic, 524K?          → inkling2-mini  (~280 t/s MoE, Basalt; 1M boots)
#   Uncensored dense 27B, several agents?   → qwen38-uncensored-basalt (Qwen3.8-27B RVN, Basalt)
#   Security agent (crash repro, patches)?  → defender (BLACKBOX AI Defender-1.0-27B, Basalt)
#   Biggest Qwen, accurate, fast decode?    → qwen38-flash-next (125B MoE, ~180 t/s; stock)
#   Most accurate local coder, uncensored?  → deepseek-uncensored (V4.1 Flash, ~33 t/s, RAM+SSD offload)
#   Gemma 4, uncensored, fast, vision?      → gemma4-uncensored (26B MoE, ~395 t/s, 262K, Basalt)
#   OpenAI weights w/ reasoning dial?       → gpt-oss        ("Reasoning: high")
#
# ─── Overrides ──────────────────────────────────────────────────────────────
#   Push context above the default:
#     ./run.sh gpt-oss --max-model-len 65536
#   Free more VRAM for KV (turn memory util up):
#     ./run.sh gpt-oss --gpu-memory-utilization 0.97
#   Bind a different host IP/port (default 0.0.0.0:8080):
#     HOST_IP=127.0.0.1 HOST_PORT=9090 ./run.sh gpt-oss
#   Listen only on one network (binds to this host's address in that subnet):
#     BIND_CIDR=10.200.0.0/24 ./run.sh gpt-oss
#   Persist any of these in a .env file (auto-sourced); see .env.example:
#     cp .env.example .env && $EDITOR .env
#   Extra vllm args:
#     ./run.sh gpt-oss --max-num-seqs 64 --enable-chunked-prefill
#
# ─── Gotchas ────────────────────────────────────────────────────────────────
#   • Only one container at a time binds the port. Stop the previous one first.
#   • vLLM serves one model per container. To switch: ./stop-vllm.sh, then
#     ./run.sh <other>. Loading takes 30–120s depending on model size.
#   • Weights are bind-mounted from ./cache. Missing weights are downloaded
#     automatically; or fetch ahead of time with ./download-model.sh <repo>.
#   • DeltaNet / Mamba hybrids on vLLM may need prefix caching OFF and
#     --max-num-batched-tokens >= 4096 — set per-model below where needed.

set -euo pipefail
SCRIPT_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
cd "$SCRIPT_DIR"

# Load local defaults from .env if present (simple KEY=value lines, optional
# `export` prefix and # comments). Real environment variables take precedence,
# so `BIND_CIDR=… ./run.sh` still overrides the file. See .env.example.
if [[ -f "$SCRIPT_DIR/.env" ]]; then
  while IFS= read -r _line || [[ -n "$_line" ]]; do
    _line="${_line%$'\r'}"                          # tolerate CRLF
    [[ "$_line" =~ ^[[:space:]]*(#|$) ]] && continue # skip comments / blanks
    _line="${_line#export }"
    [[ "$_line" == *=* ]] || continue
    _key="${_line%%=*}"; _key="${_key//[[:space:]]/}"
    [[ "$_key" =~ ^[A-Za-z_][A-Za-z0-9_]*$ ]] || continue
    [[ -n "${!_key+x}" ]] && continue                # already set → env wins
    _val="${_line#*=}"
    _val="${_val%\"}"; _val="${_val#\"}"             # strip surrounding quotes
    _val="${_val%\'}"; _val="${_val#\'}"
    export "$_key=$_val"
  done < "$SCRIPT_DIR/.env"
  unset _line _key _val
fi

IMAGE="vllm/vllm-openai:latest"
# Second runtime (RUNTIME=llamacpp entries only; everything else uses IMAGE; no
# entry in the current lineup uses it). prism-ml's llama.cpp fork: it was added
# for the since-removed bonsai2, whose ternary weights (ggml type id 142 plus a
# Walsh-Hadamard activation transform) only the fork can run — vLLM and stock
# llama.cpp load them silently into fluent garbage. The fork also runs ordinary
# GGUFs. No image is published — ./build-llamacpp.sh builds it, and run.sh
# auto-builds on a miss, like download-model.sh for weights.
LLAMACPP_IMAGE="${LLAMACPP_IMAGE:-bonsai-llamacpp:prism}"
# Third runtime (RUNTIME=basalt): Basalt, a Blackwell-only engine for .basalt
# packs (one file: weights, vision, tokenizer, template, drafter). Built from
# its pinned release by ./build-basalt.sh; auto-built on a miss like the above.
BASALT_IMAGE="${BASALT_IMAGE:-basalt:v0.7.2}"
CONTAINER_NAME="vllm"
HOST_PORT="${HOST_PORT:-8080}"
CONTAINER_PORT=8000

# ─── Resilience ─────────────────────────────────────────────────────────────
# RESTART_POLICY governs what Docker does when the server process EXITS (crash,
# OOM, CUDA error) or the host reboots. Default `unless-stopped`: bring the
# model back after a crash and after a reboot, but stay down if you explicitly
# ./stop-vllm.sh it. Docker applies exponential backoff, so a genuinely broken
# config won't hammer the GPU. Set RESTART_POLICY=no while debugging a config
# that won't boot, or on-failure:N to cap retries.
RESTART_POLICY="${RESTART_POLICY:-unless-stopped}"
# Container HEALTHCHECK: vLLM has no curl, so probe /health with python3. This
# only marks the container healthy/unhealthy in `docker ps` — Docker does NOT
# auto-restart on "unhealthy" (a hung-but-alive server never exits). Pair it
# with ./watchdog-vllm.sh to restart on hangs. Long start-period so slow model
# loads + FlashInfer autotune warmup don't get flagged mid-boot.
HEALTHCHECK_CMD="python3 -c \"import urllib.request; urllib.request.urlopen('http://localhost:${CONTAINER_PORT}/health', timeout=5)\""

# ─── Network binding ────────────────────────────────────────────────────────
# By default the published port listens on every interface (0.0.0.0 — reachable
# from any network that can route to this host). Two ways to lock it down:
#   • HOST_IP=<addr>     — bind the published port to exactly that address
#                          (e.g. HOST_IP=127.0.0.1 for localhost-only).
#   • BIND_CIDR=<subnet> — restrict vLLM to a single network: run.sh finds THIS
#                          host's IPv4 address inside the subnet and binds the
#                          port only there, so the API is reachable only from
#                          that network. E.g. BIND_CIDR=10.200.0.0/24 binds to
#                          the wgN/VPN address and nothing else.
# HOST_IP (if set) wins over BIND_CIDR. A socket binds one address, not a CIDR,
# so this restricts the *interface*, not the source IP — for strict per-source
# filtering add a firewall rule (see README). For an isolated subnet/VPN,
# binding to its interface is the practical lock.
if [[ -z "${HOST_IP:-}" && -n "${BIND_CIDR:-}" ]]; then
  HOST_IP="$(ip -o -4 addr show to "$BIND_CIDR" 2>/dev/null | awk '{print $4}' | cut -d/ -f1 | head -n1 || true)"
  if [[ -z "$HOST_IP" ]]; then
    echo "run.sh: no local IPv4 address found within BIND_CIDR=$BIND_CIDR" >&2
    echo "  this host's IPv4 interfaces:" >&2
    ip -o -4 addr show 2>/dev/null | awk '{print "    "$2"\t"$4}' >&2
    exit 1
  fi
  echo ">>> BIND_CIDR=$BIND_CIDR → binding published port to $HOST_IP only" >&2
fi
HOST_IP="${HOST_IP:-0.0.0.0}"

# `--served-model-name` accepts multiple aliases — any of these names routes
# to whatever model is actually loaded. Keeps clients working without
# reconfiguration when switching models, and lets clients that hardcode a
# placeholder model ID (e.g. "gpt-4", "llama") continue to resolve.
SERVED_ALIASES=(
  default
  # This file's model keys:
  qwen4-uncensored qwen4-uncensored-fast muse-uncensored qwen38-uncensored-basalt defender inkling2-mini deepseek-uncensored qwen38-flash-next gemma4-uncensored gpt-oss
  # Generic placeholders common OpenAI clients / agents default to. vLLM is
  # strict about the `model` field, so alias them to whatever is loaded.
  llama llama2 llama3 llama-3 chat model assistant local
  gpt gpt-3.5 gpt-3.5-turbo gpt-4 gpt-4o gpt-5
  claude claude-3 claude-3.5 claude-opus claude-sonnet
  qwen gemma deepseek mistral
)

# Flags shared across all model launches. Per-model blocks may append more.
COMMON_ARGS=(
  --host 0.0.0.0
  --port "$CONTAINER_PORT"
  --served-model-name "${SERVED_ALIASES[@]}"
  --gpu-memory-utilization 0.92
  --dtype auto
  --trust-remote-code
  --enable-chunked-prefill
  --enable-prefix-caching
  --max-num-seqs 64
)

usage() {
  # print the leading comment block (skip the shebang)
  awk 'NR==1{next} /^#/{sub(/^# ?/,""); print; next} {exit}' "$0"
  exit 0
}

# Interactive picker, shown when run.sh is invoked with no arguments.
# Order here doubles as the "1-N" numbering shown to the user.
MODELS=(
  "qwen38-uncensored-basalt|27B dense NVFP4 RVN abliterated, 262K (shared KV pool), vision (CPU) — uncensored Qwen3.8, ~200-325 t/s [Basalt]"
  "defender|27B dense NVFP4 (BLACKBOX AI Defender-1.0, Qwen3.8-27B security-agent fine-tune), 262K (shared KV pool), vision (CPU) — ~190 t/s; pack built locally [Basalt]"
  "qwen4-uncensored|Qwen4-35B-A3B abliterated, MoE 3B active, 8-bit MXFP8 experts, 1M, vision — newest Qwen, uncensored, ~360 t/s [Basalt]"
  "qwen4-uncensored-fast|Qwen4-35B-A3B abliterated (Heretic ARA), MoE 3B active NVFP4, 1M, vision — 4-bit, ~440 t/s, a bit less accurate [Basalt]"
  "muse-uncensored|Meta Muse Glimmer 1.5 30B abliterated, dense NVFP4 (Meta's QAD weights), 1M, vision — ~240 t/s, DFlash 2; pack built locally [Basalt]"
  "inkling2-mini|MoE 3.4B active NVFP4 (Thinking Machines Inkling 2 Mini), 524K (shared KV pool), vision — ~280 t/s, DSpark drafting [Basalt]"
  "deepseek-uncensored|DeepSeek-V4.1-Flash abliterated, 384-expert MoE IQ1_M (243 GiB, RAM+SSD offload), 1M, vision — biggest model here, ~33 t/s; needs 64+ GB RAM [Basalt]"
  "qwen38-flash-next|Qwen3.8-Flash-Next (Qwen4-architecture preview), 125B MoE 6B active NVFP4 (122 GiB, experts in RAM), 1M, vision — stock, ~180 t/s; needs ~70 GB free RAM [Basalt]"
  "gemma4-uncensored|Gemma 4 26B A4B abliterated (ultra Heretic), MoE 4B active NVFP4, 262K (shared KV pool), vision — ~395 t/s [Basalt]"
  "gpt-oss|21B/3.6B MoE MXFP4 (openai), 131K — ⭐ OpenAI small, Reasoning: low/med/high"
)

pick_model() {
  if ! { exec 9<>/dev/tty; } 2>/dev/null; then
    {
      echo "run.sh: no TTY available — pass a model name, or use -h for help."
      echo "Available models:"
      for entry in "${MODELS[@]}"; do
        echo "  ${entry%%|*}"
      done
    } >&2
    exit 1
  fi
  echo "Select a model:" >&2
  local i=1
  for entry in "${MODELS[@]}"; do
    local id="${entry%%|*}"
    local desc="${entry#*|}"
    printf "  %d) %-16s %s\n" "$i" "$id" "$desc" >&2
    i=$((i + 1))
  done
  echo >&2
  local choice
  read -r -u 9 -p "Choice [1-${#MODELS[@]}] (q to quit): " choice
  exec 9<&-
  case "$choice" in
    q|Q|"") echo "Cancelled." >&2; exit 0 ;;
  esac
  if ! [[ "$choice" =~ ^[0-9]+$ ]] || (( choice < 1 || choice > ${#MODELS[@]} )); then
    echo "Invalid choice: $choice" >&2
    exit 1
  fi
  local entry="${MODELS[$((choice - 1))]}"
  printf '%s' "${entry%%|*}"
}

list_only() {
  for entry in "${MODELS[@]}"; do echo "${entry%%|*}"; done
  exit 0
}

# Resolve model name → MODEL_ARGS array + SNAPSHOT_REPO (+ any EXTRA_ENV/VOLS).
select_model() {
  case "$1" in
    qwen38-uncensored-basalt)
      # 0bserverx's RVN abliteration of Qwen3.8-27B (Heretic ARA + two
      # refinement passes; publisher: 0-1/100 refusals, KL 0.0085 — the
      # lowest-damage Qwen3.8 abliteration in a 2026-10-29 survey) on Basalt.
      # It replaced the GGUF build on llama.cpp (qwen38-uncensored, removed
      # 2026-12-11): 2-3x the decode, ~5x the prefill. No published pack, so run.sh builds one on a miss
      # (build-basalt-pack.sh qwen38-rvn, ~1 min of CPU): Dirys' GPTQ-calibrated
      # compressed-tensors NVFP4A16 of RVN + the stock release's MTP layer
      # (grafted — RVN never touched it) + z-lab's DFlash 2 block drafter.
      # 19.7 GiB pack: 16.0 GiB on the card, the 2.4 GiB embedding in RAM.
      #
      # --max-context 262144 (the native ceiling; more needs YaRN), --kv int8,
      # VERIFIED 2026-12-08 on Basalt 0.7.1: since 0.7 the slots come from one
      # elastic KV pool (up to 64, each able to reach the whole context;
      # --parallel is gone), so a lone request gets all 262K where 0.5.5's
      # `--max-context 360448 --parallel 2` capped each slot at 180K. A needle
      # at 258,247 tokens recalled (29.2 GB, read in 52 s); two concurrent
      # needles at 170K and 173K both recalled. 16.0 GiB of weights on the
      # card, the 2.4 GiB embedding in RAM. Dense slots really batch: 4 at
      # once = 477 t/s total (bench-speed.sh).
      # --vision cpu: the in-engine encoder needs 924 MiB of free VRAM, which a
      # full pool does not leave (HTTP 400 on 0.5.5); on the CPU a 1024x768
      # picture costs 3.8 s, and the context stays whole.
      # SPEED: ~200 t/s decode of prose, ~320-330 on short chat prompts
      # (DFlash 2 drafting, 16 tokens a pass), 14.7K t/s prefill. Tool calls,
      # thinking toggle and the abliteration verified (answers what stock Qwen
      # refuses). Basalt answers ONLY to the key.
      RUNTIME="basalt"
      BASALT_RECIPE="qwen38-rvn"
      SNAPSHOT_REPO="Dirys/Qwen3.8-27B-Heretic-RVN-NVFP4A16"
      BASALT_FILE="Qwen3.8-27B-RVN-NVFP4.basalt"
      MODEL_ARGS=(
        --max-context 262144
        --kv int8
        --vision cpu
        --max-running 64
      )
      ;;
    defender)
      # BLACKBOX AI's Defender-1.0-27B (2026-12-12): Qwen3.8-27B after SFT + on-policy RFT + episode-level DPO
      # on long-horizon security-agent trajectories (crash reproduction, patch verification; qwen3_coder tool
      # calls, native thinking, 262K). Published only as FP32 (109 GB, no MTP layer, no license field), so
      # run.sh builds the pack on a miss (build-basalt-pack.sh defender): GPTQ NVFP4A16 with Dirys' RVN
      # recipe (quantize-nvfp4.py, ~12 min on the GPU) + the stock MTP head + z-lab's DFlash 2 drafter.
      # 19.7 GiB pack: 16.0 GiB on the card, the 2.4 GiB embedding in RAM — the RVN entry's footprint.
      #
      # Flags as qwen38-uncensored-basalt (same architecture). VERIFIED 2026-12-13 on Basalt 0.7.2: a
      # needle at 10% of 250,108 tokens recalled (read in 48 s, 29.7 GB); tools, thinking and vision.
      # SPEED 192 t/s decode, 14.8K t/s prefill, 483 t/s with 4 at once. Basalt's default sampling
      # (temp 1.0, top_p 0.95, top_k 20) is the model card's. Standard
      # benchmark (thinking off): CyberMetric 91.4%, BFCL 73.8%, MMLU-Pro 78.7%, BigCodeBench-Hard
      # 34.5% — no edge over the RVN 27B on security knowledge.
      RUNTIME="basalt"
      BASALT_RECIPE="defender"
      SNAPSHOT_REPO="blackboxai-org/defender-1.0-27b"
      BASALT_FILE="Defender-1.0-27B-NVFP4.basalt"
      MODEL_ARGS=(
        --max-context 262144
        --kv int8
        --vision cpu
        --max-running 64
      )
      ;;
    qwen4-uncensored)
      # Qwen4-35B-A3B (Qwen, 2026-12-03, Apache-2.0), abliterated, as an 8-BIT
      # Basalt pack: KokoAdvice/Qwen4-35B-A3B-Uncensored-MXFP8-Basalt (57.6
      # GB), built with Basalt 0.7.2's converter from benthecarman's
      # abliterated BF16 checkpoint: MXFP8 routed experts (E4M3 + a UE8M0
      # scale per 32 values; ~2.7% weight error vs ~8-9% for NVFP4), Q8_0
      # dense projections, Q8_0 n-gram table, int8 head, vision, the 12-07
      # MTP drafter and DFlash 2. Needs Basalt >= 0.7.2. Published as two
      # parts: run.sh joins them (BASALT_PARTS) and checks the publisher's
      # sha256 of the result. Architecture as in qwen4-uncensored-fast.
      #
      # Standard benchmark (thinking off), 8-bit vs the 4-bit qwen4-uncensored-fast:
      # CyberMetric 93.8 vs 94.6%, BFCL 71.8 vs 72.0%, MMLU-Pro 80.7 vs 80.7%,
      # BigCodeBench-Hard 32.4 vs 35.1% — a tie within the standard error.
      #
      # 1,048,576 ctx, --kv int8, VERIFIED 2026-12-10 (Basalt 0.7.2): the 33
      # GiB of MXFP8 experts do not all fit, so 28.1 GiB load on the card and
      # 5.6 GiB stay in RAM (copied back as the caches leave room); the
      # n-gram table (20.3 GiB at Q8_0) lives in RAM (--ple-io ram; host RAM
      # needed ~26 GiB). Needle at 10% depth of a 1,039,685-token prompt
      # recalled, read in 62 s, 31.3 GB on the card. --max-running 64: 0.7.2
      # made 1 the default, so without it every request after the first
      # queues.
      # SPEED (bench-speed.sh): ~358 t/s decode, 21K t/s prefill (16K), ~700
      # t/s total with 4 at once — ~20% under the 4-bit pack. --temperature
      # 0.6 as on the 4-bit pack (default for requests that set none).
      RUNTIME="basalt"
      SNAPSHOT_REPO="KokoAdvice/Qwen4-35B-A3B-Uncensored-MXFP8-Basalt"
      BASALT_FILE="Qwen4-35B-A3B-Uncensored-MXFP8.basalt"
      BASALT_PARTS=(Qwen4-35B-A3B-Uncensored-MXFP8.part1.bin Qwen4-35B-A3B-Uncensored-MXFP8.part2.bin)
      BASALT_SHA256="ca6e2471a6e933d04aa266591ccc7fd89e2816b6730f001e88ab0db0e32d87e2"
      MIN_RAM_GIB=26
      MODEL_ARGS=(
        --max-context 1048576
        --kv int8
        --ple-io ram
        --vision dynamic
        --temperature 0.6
        --max-running 64
      )
      ;;
    qwen4-uncensored-fast)
      # The 4-bit sibling of qwen4-uncensored: faster, a little less accurate.
      # Qwen4-35B-A3B (Qwen, 2026-12-03, Apache-2.0), abliterated, as one
      # Basalt pack: Shockem/Qwen4-35B-A3B-Abliterated-NVFP4-Basalt (32.0 GiB).
      # Heretic 2 Arbitrary-Rank Ablation of the official BF16 on layers 18-27:
      # 3/100 refusals (stock 91/100) at KL 0.048 — the lowest-KL uncensored
      # Qwen4 with published numbers (Dec 2026). Built like the official
      # jesdga pack: NVFP4 routed experts, int8 dense/head, FP8
      # hyper-connections, IQ4_NL n-gram table, vision, the 12-07 MTP drafter
      # and RadixArk's DFlash 2 drafter. Needs Basalt >= 0.7.0 (qwen4exp).
      # Architecture: 40 layers (30 Gated DeltaNet + 10 QSA sparse attention:
      # only 10 layers keep KV, 2 KV heads), 256 experts top-8 + shared, ~3B
      # active, plus a 20B-param n-gram embedding (PLE) that is a pure lookup:
      # --ple-io ram keeps it (10.7 GiB) in host RAM, off the card (run.sh
      # lifts the memlock limit so it can be locked). Native ctx 1,048,576.
      #
      # 1,048,576 ctx, --kv int8, VERIFIED 2026-12-08 (Basalt 0.7.1): 19.1 GiB
      # of weights on the card (every expert resident), 24 GB idle, 31.3 GB with
      # a 1,039,685-token prompt; needle at 10% depth recalled, read in 59 s
      # (17.7K t/s; inkling2-mini needs 642 s for 1M). Slots come from one
      # elastic KV pool (up to 64, any of them may reach the whole 1M): four
      # concurrent 200K needles all recalled. --vision dynamic (the encoder
      # borrows expert-cache room per image) verified with a PNG.
      # SPEED (bench-speed.sh): 444 t/s decode, 34K t/s prefill (16K), 970 t/s
      # total with 4 at once — the fastest entry here. Tool calls, reasoning
      # effort (off/low/high/xhigh, Qwen's own encoder) and the abliteration
      # verified. Basalt answers ONLY to the key.
      # --temperature 0.6 (default for requests that set none; the checkpoint's
      # is 1.0). Requests that send their own temperature still win.
      RUNTIME="basalt"
      SNAPSHOT_REPO="Shockem/Qwen4-35B-A3B-Abliterated-NVFP4-Basalt"
      BASALT_FILE="Qwen4-35B-A3B-Abliterated-NVFP4.basalt"
      MODEL_ARGS=(
        --max-context 1048576
        --kv int8
        --ple-io ram
        --vision dynamic
        --temperature 0.6
        --max-running 64
      )
      ;;
    muse-uncensored)
      # Muse Glimmer 1.5 30B (Meta, 2026-12-10, Apache-2.0), abliterated: Bzzimmy's edit of 104
      # o_proj/down_proj tensors inside Meta's QAD NVFP4 release (publisher: 4-5/100 refusals vs
      # 89-93 stock), every other tensor Meta's. No pack is published, so run.sh builds it on a miss
      # (build-basalt-pack.sh muse-uncensored, ~1 min, CPU): 17.98 GiB with Meta's NVFP4 DFlash 2
      # drafter, `convert.py --verify` byte-identical to the sources. Dense 29.6B + 1.8B ViT: 52
      # layers, 39 sliding-window (2,048) + 13 global, 2 KV heads, so only the 13 global layers
      # grow with the context (6.9 KiB a position at --kv int8). Needs Basalt >= 0.10.0.
      # 1,048,576 ctx, --kv int8, VERIFIED 2026-12-19 on Basalt 0.10.0: 19.2 GB on the card idle
      # (weights, drafter, a 1M pool), 27.2 GB with a 1,042,104-token prompt; needle at 10% depth
      # recalled, read in 746 s (1.4K t/s: dense attention over 13 global layers). Tool calls,
      # vision (--vision dynamic: the tower streams from pinned RAM per request), reasoning effort
      # (low..xhigh; thinking cannot be turned off, enable_thinking=false = low) and the abliteration
      # verified. Basalt's defaults are Meta's sampling (temp 1.0, top_p 0.95, top_k 64).
      # SPEED (bench-speed.sh): 238 t/s decode, 12.9K t/s prefill (16K), 506 t/s with 4 at once.
      # --no-grammar: 0.10.0's tool grammar for this model admits one call per turn (BFCL parallel
      # categories 0/160; the model writes each parallel call as its own message, and without the
      # grammar both come back). Cost: response_format json_schema needs "strict": true to be enforced.
      # Standard benchmark (thinking off = effort low): CyberMetric 64.4%, BFCL 52.5%, MMLU-Pro 75.3%,
      # BigCodeBench-Hard 31.8%; the first two are artefacts (STANDARD.md): it often writes `ANSWER: $A`
      # (95.2 / 82.3% counting those), and Inspect's strict tools force the one-call grammar (BFCL
      # parallel 0; single-call categories 87.5%, the best here).
      RUNTIME="basalt"
      BASALT_IMAGE="basalt:v0.10.0"
      BASALT_REF="a4cfc94f798402d9895a55a68fdd3fafcc6ec429"
      BASALT_RECIPE="muse-uncensored"
      SNAPSHOT_REPO="Bzzimmy/Muse-Glimmer-1.5-30B-NVFP4-Uncensored"
      BASALT_FILE="Muse-Glimmer-1.5-30B-Uncensored-NVFP4.basalt"
      MODEL_ARGS=(
        --max-context 1048576
        --kv int8
        --vision dynamic
        --max-running 64
        --no-grammar
      )
      ;;
    deepseek-uncensored)
      # DeepSeek-V4.1-Flash-1017 (DeepSeek, MIT), abliterated, as one Basalt
      # pack: klee100/DeepSeek-V4.1-Flash-1017-Uncensored-Basalt, UD-IQ1_M
      # (243 GiB: weights, vision, tokenizer/template, DSpark drafter; KLD
      # 0.31 vs BF16 per the publisher). Abliteration of 54 tensors in
      # layers 10-36; answers what the stock pack refuses. Needs Basalt >=
      # 0.7.2 (deepseek41). Architecture: 40 layers x 384 experts, top-6,
      # an Engram n-gram table read from the file (--ple-io direct, the
      # default), native ctx 1,048,576, fp8 KV ~1 GiB for the whole 1M.
      # The pack is ~8x the card: the experts are placed by routing
      # frequency, card -> RAM -> the file on SSD. On this 120 GiB host
      # ~98 GiB land in RAM and ~18-26 GiB are read from NVMe per step —
      # it needs a 64+ GiB-RAM box and a fast NVMe; it is not a 32 GB-RAM
      # model.
      #
      # Picked 2026-12-11 over four other packs, on speed and stability:
      # IQ2_XXS of the same abliteration (285 GB): 25-28 t/s once made stable;
      # unsloth UD-Q2_K_XL + huihui's abliteration patch (best KLD, 0.15):
      # 19-20 t/s with 79 GiB on SSD; the stock STQ-1.75 pack: censored,
      # 31-35 t/s, crashed under sustained load. Kept 2026-12-17 over the
      # 1214 release (jamessmhong OpenUncensored UD-IQ2_XXS, 289 GB): standard
      # benchmark 95.4/71.8/84.3/31.8% vs this pack's 94.4/76.2/81.0/37.8%
      # (CyberMetric/BFCL/MMLU-Pro/BigCodeBench-Hard) — a split — at 28 t/s,
      # with 52 GiB on SSD that stalled the engine under disk load.
      #
      # 1,048,576 ctx, VERIFIED 2026-12-11 (Basalt 0.7.2): needle at 10%
      # depth of a 1,040,683-token prompt recalled, read in ~5 min, 31 GB
      # on the card.
      # Two flags are what make it hold up under load:
      #   --ram-reserve-mib 8192: the default 2 GiB left the RAM guard
      #     SIGKILLing the engine when anything else on the host grew (it
      #     places experts into whatever RAM is free at start); 4 GiB made the
      #     100 GB RAM-tier load thrash for >15 min.
      #   --expert-cache 960 (24 of 384 experts per layer on the card, a
      #     TOTAL over 40 layers, not per layer): with auto (56/layer idle)
      #     the VRAM tier failed to take its slots back after a long prompt
      #     ("graph instantiate: out of memory", engine restart, one 503);
      #     --vram-reserve-mib 1536/2048 did not stop it. Costs ~15-20% of
      #     decode (auto: 39-47 t/s) for zero restarts.
      # SPEED (bench-speed.sh): 33 t/s decode, 3.5K t/s prefill (16K), 36 t/s
      # total with 4 at once (32-37 decode on code/chat prompts); hours of
      # sustained load with these flags, no restart. Standard benchmark
      # (thinking off): CyberMetric 94.4%, BFCL 76.2%, MMLU-Pro 81.0%,
      # BigCodeBench-Hard 37.8%. Tool
      # calls, --vision dynamic and the abliteration verified. Basalt answers
      # ONLY to the key.
      RUNTIME="basalt"
      SNAPSHOT_REPO="klee100/DeepSeek-V4.1-Flash-1017-Uncensored-Basalt"
      BASALT_FILE="DeepSeek-V4.1-Flash-1017-Uncensored-UD-IQ1_M.basalt"
      MIN_RAM_GIB=64
      MODEL_ARGS=(
        --max-context 1048576
        --vision dynamic
        --ram-reserve-mib 8192
        --expert-cache 960
        --max-running 64
      )
      ;;
    qwen38-flash-next)
      # Qwen3.8-Flash-Next (Qwen, Apache-2.0), the open preview of the Qwen4
      # architecture and the closest thing to the unreleased Qwen4-Flash:
      # 125B MoE (48 layers: 36 Gated DeltaNet + 12 QSA; 512 experts top-10,
      # ~6B active) plus a 51B n-gram table, vision, MTP drafter. The stock
      # (censored) jesdga pack NVFP4-DQ6_K (122.6 GiB): NVIDIA's NVFP4
      # experts (63.3 GiB), Q6_K dense projections; KLD 0.062 vs BF16 per
      # the publisher. Same qwen4exp architecture as qwen4-uncensored at
      # 3.5x its size. Picked over UD-IQ4_XS (91 GiB, KLD 0.082) because it
      # fits: the uncensored NVFP4 build (OrcaRouter) would convert to this
      # format too, if one is wanted later.
      # The pack is ~4x the card: the most-routed experts on the card, ~40
      # GiB in RAM, NOTHING on SSD on this 120 GiB host ("RAM floor 12.6 GiB
      # of 106.8 GiB free, 0.0 GiB experts on SSD"); the n-gram table is read
      # from the file (--ple-io direct, the default) so RAM goes to experts.
      # --ram-reserve-mib 8192 as on deepseek-uncensored. Loads in ~90 s.
      #
      # 1,048,576 ctx, --kv int8, VERIFIED 2026-12-12 (Basalt 0.7.2): needle
      # at 10% depth of a 1,013,553-token prompt recalled, read in 108 s
      # (9.4K t/s), 31.3 GB on the card. Tool calls, reasoning and --vision
      # dynamic (a PNG) verified.
      # SPEED (bench-speed.sh): 180 t/s decode, 7.0K t/s prefill (16K), 205
      # t/s total with 4 at once. It thinks ~20K tokens per hard answer.
      # Standard benchmark (thinking off): CyberMetric 95.4%, BFCL 70.5%,
      # MMLU-Pro 83.0%, BigCodeBench-Hard 37.2%. Basalt answers ONLY to the key.
      RUNTIME="basalt"
      SNAPSHOT_REPO="jesdga/Qwen3.8-Flash-Next-Basalt"
      BASALT_FILE="Qwen3.8-FN-NVFP4-DQ6_K.basalt"
      MIN_RAM_GIB=70
      MODEL_ARGS=(
        --max-context 1048576
        --kv int8
        --vision dynamic
        --ram-reserve-mib 8192
        --max-running 64
      )
      ;;
    inkling2-mini)
      # jesdga/Inkling-2-Mini-Basalt: Thinking Machines' Inkling 2 Mini
      # (Apache-2.0) as one .basalt pack (19.7 GB: weights, vision encoder,
      # tokenizer/template, DSpark drafter). RUNTIME=basalt — the pack format is
      # Basalt's own; vLLM and llama.cpp cannot read it. MoE, 3.4B active: 24
      # layers with a looped core (48 layer visits/token), 128 experts top-8.
      # The routed experts are the release's NVFP4 bit for bit (publisher: KLD
      # 0.003, 97.8% top-1 vs the release). Native context 1,048,576.
      #
      # --max-context 524288, --kv fp8, VERIFIED 2026-12-08 on Basalt 0.7.1:
      # slots come from one elastic KV pool (up to 64, each able to reach the
      # whole 524K; 0.7 dropped --parallel, which split it into 2 x 262K).
      # 15.0 GiB of experts on the card, 2.1 GiB in RAM (copied back while the
      # caches leave room). A needle at 517,950 tokens recalled (104 s, 31.4
      # GB); two concurrent needles at 250K and 252K both recalled. At the full
      # --max-context 1048576 it boots with 12.9 GiB of experts in RAM (on
      # 0.5.5 that meant ~21 t/s decode at 1M depth, 642 s to read 1M), hence
      # 524288 as the default.
      # SPEED (0.7.1, bench-speed.sh): 281 t/s decode, 20K t/s prefill (16K),
      # 537 t/s total with 4 at once (DSpark drafting on, up to 7 tokens a pass). Vision (--vision dynamic,
      # encoded in the engine) and tool calls verified; reasoning effort via the
      # template. --kv fp8 halves the KV cache (16 KiB/position).
      # Basalt answers ONLY to --alias (the key): the UI proxy rewrites other
      # model names via the vllm.served-model label; a direct-port client must
      # send "inkling2-mini".
      RUNTIME="basalt"
      SNAPSHOT_REPO="jesdga/Inkling-2-Mini-Basalt"
      BASALT_FILE="Inkling-2-Mini-NVFP4-DQ8.basalt"
      MODEL_ARGS=(
        --max-context 524288
        --kv fp8
        --vision dynamic
        --max-running 64
      )
      ;;
    gemma4-uncensored)
      # Gemma 4 26B A4B (Google, Apache-2.0) abliterated: llmfan46's "ultra
      # uncensored" Heretic ARA (publisher: 3/100 refusals vs 100/100 stock, KL
      # 0.124), packed by reah74 with jesdga's Gemma 4 recipe (17.2 GiB: NVFP4
      # routed experts, FP8 attention/MLP/head, BF16 vision tower, Google's
      # assistant drafter). MoE: 128 experts top-8, ~4B active; native ctx
      # 262,144 (Basalt caps --max-context there). Picked over coder3101's
      # Heretic (11/100 refusals, KL 0.050; MMLU-Pro 82.0 vs 79.7% on 0.7.2)
      # for fewer refusals, and over the stock AWQ on vLLM it replaced (234 t/s,
      # one slot, censored, no vision, thinking off by a vLLM tokenizer bug).
      #
      # BASALT_IMAGE pinned to main 49ff256 (2026-12-16, after v0.8.0): its
      # #2799 fixes Gemma 4 tool calls with array/quoted arguments, which 0.7.2
      # dropped (empty reply, no tool_calls: 35 of 400 BFCL answers). Only this
      # entry uses it; drop the pin once a release carries the fix.
      # 262,144 ctx, --kv fp8, VERIFIED 2026-12-17 on that build: needle at 10%
      # depth of 258,410 tokens recalled, read in 67 s. SPEED (bench-speed.sh):
      # 395 t/s decode, 24K t/s prefill (16K), 692 t/s with 4 at once.
      # Standard benchmark (thinking off): CyberMetric 95.6%, BFCL 76.8%,
      # MMLU-Pro 80.7%, BigCodeBench-Hard 32.4%. Basalt answers ONLY to the key.
      RUNTIME="basalt"
      BASALT_IMAGE="basalt:49ff256"
      BASALT_REF="49ff2569c191a55d37b43171d8cfa8fb3baf8ede"
      SNAPSHOT_REPO="reah74/Gemma-4-26B-A4B-it-ultra-uncensored-heretic-Basalt"
      BASALT_FILE="Gemma-4-26B-A4B-it-ultra-uncensored-heretic-NVFP4-F8.basalt"
      MODEL_ARGS=(
        --max-context 262144
        --kv fp8
        --vision dynamic
        --max-running 64
      )
      ;;
    gpt-oss)
      # openai/gpt-oss-20b (~13.8 GB safetensors, MXFP4-native MoE weights).
      # OpenAI's open-weight 21B total / 3.6B active MoE. MXFP4 runs natively on
      # Blackwell tensor cores. Reasoning is configurable by prefixing the system
      # prompt with "Reasoning: low|medium|high" — NOT a vLLM flag.
      # Tool parser openai; reasoning parser openai_gptoss extracts the
      # harmony-tagged chain-of-thought into the reasoning field.
      # 131K IS THE CEILING: config has rope_scaling YaRN factor=32 from a 4K
      # base — already at OpenAI's tested envelope. Pushing max-model-len higher
      # crashes the container with a CUDA device-side assert on long prompts.
      # stock openai/gpt-oss-20b IS the optimal checkpoint for sm_120: weights
      # are MXFP4-native; NVFP4 re-quants give nothing over it, BF16/GGUF are for
      # other runtimes. Do NOT set VLLM_USE_FLASHINFER_MOE_MXFP4_MXFP8=1 — that
      # TRT-LLM MXFP4xMXFP8 MoE kernel is B200/sm_100 only and FAILS to boot on
      # the 5090 (sm_120); the default 'auto' MoE backend is correct.
      # SPEED: EAGLE3 speculative decoding is a measured win at batch 1 — but
      # only when tuned: num_speculative_tokens 3 (not 7) + --max-num-batched-
      # tokens 8192 (the default cap of 2048 under spec throttles it). Verified
      # on the 5090: ~293 t/s → ~352 prose / ~415 structured (1.2–1.4x), lossless
      # (same outputs), tool-calling still faithful. num_speculative_tokens 7
      # was SLOWER than no-spec (low accept rate + scheduler cap). The eagle3
      # head (~0.3 GB) auto-downloads via SPECULATOR_REPO. If a vLLM/driver
      # update breaks the drafter, drop --speculative-config to fall back clean.
      SNAPSHOT_REPO="openai/gpt-oss-20b"
      SPECULATOR_REPO="RedHatAI/gpt-oss-20b-speculator.eagle3"
      MODEL_ARGS=(
        --max-model-len 131072
        --kv-cache-dtype auto
        --max-num-batched-tokens 8192
        --speculative-config '{"model":"RedHatAI/gpt-oss-20b-speculator.eagle3","num_speculative_tokens":3,"method":"eagle3"}'
        --enable-auto-tool-choice
        --tool-call-parser openai
        --reasoning-parser openai_gptoss
      )
      ;;
    *)
      echo "Unknown model: $1" >&2
      echo "Run '$0 --help' to see available models (or --list for just keys)." >&2
      exit 1
      ;;
  esac
}

# Resolve a HuggingFace repo to its actual snapshot path inside ./cache. If the
# weights are missing, download them first (one-click). We bind the whole cache
# tree into the container so the snapshot/<rev>/ symlinks into blobs/ resolve.
resolve_snapshot() {
  local repo="$1"
  local dirname="models--${repo//\//--}"
  local cache_root="$SCRIPT_DIR/cache/$dirname/snapshots"
  if [[ ! -d "$cache_root" ]]; then
    echo ">>> weights for $repo not found in cache — downloading now..." >&2
    "$SCRIPT_DIR/download-model.sh" "$repo" >&2
  fi
  if [[ ! -d "$cache_root" ]]; then
    echo "run.sh: snapshot dir still missing after download — $cache_root" >&2
    echo "       Try manually: ./download-model.sh $repo" >&2
    exit 1
  fi
  # Newest revision first. A repo can have several cached once its upstream
  # revision moves; -t picks the current one (plain `ls` sorts by hash, which
  # is arbitrary). But the newest can also be PARTIAL — a later single-file
  # fetch (make download GLOB=…) after the revision moved opens a fresh dir
  # holding only that file — so prefer the newest that has a config.json, the
  # one file every loadable checkpoint carries. Single-file entries use
  # resolve_cached_file instead.
  local snap
  snap=$(ls -1dt "$cache_root"/*/config.json 2>/dev/null | head -1 || true)
  if [[ -n "$snap" ]]; then
    snap="$(basename "$(dirname "$snap")")"
  else
    snap=$(ls -1t "$cache_root" 2>/dev/null | head -1)
  fi
  [[ -n "$snap" ]] || { echo "run.sh: no snapshot inside $cache_root" >&2; exit 1; }
  printf '%s' "$cache_root/$snap"
}

# llama-server speaks a different flag language than vLLM. The web UI's
# override panel (and muscle memory) emit vLLM spellings, so translate the ones
# with a real equivalent and drop the ones that have none, loudly. Anything
# unrecognised passes straight through, so native llama-server flags still work.
translate_vllm_args() {
  local -a out=()
  while (( $# )); do
    case "$1" in
      --max-model-len)            out+=(-c "$2"); shift 2 ;;
      # vLLM's --max-num-seqs leaves --max-model-len per SEQUENCE, from one
      # shared KV pool. A bare -np does not: an explicit slot count turns
      # llama-server's unified KV off and SPLITS -c between slots — VERIFIED,
      # -np 4 at -c 262144 → n_ctx_slot 65536, while the UI and pi still
      # advertise 262K. --kv-unified restores the vLLM meaning (the default
      # auto -np already runs unified: 4 slots, n_ctx_slot 262144).
      --max-num-seqs)             out+=(-np "$2" --kv-unified); shift 2 ;;
      --max-num-batched-tokens)   out+=(-b "$2"); shift 2 ;;
      --kv-cache-dtype)
        case "$2" in
          fp8|fp8_e4m3|fp8_e5m2)  out+=(--cache-type-k q8_0 --cache-type-v q8_0) ;;
          auto)                   ;;
          *) echo "run.sh: --kv-cache-dtype=$2 has no llama.cpp equivalent — ignored" >&2 ;;
        esac
        shift 2 ;;
      --gpu-memory-utilization)
        echo "run.sh: --gpu-memory-utilization is vLLM-only (llama.cpp sizes KV from -c) — ignored" >&2
        shift 2 ;;
      *) out+=("$1"); shift ;;
    esac
  done
  # Guard the empty case: printf on an empty array still emits one blank line,
  # which llama-server rejects with `invalid argument:`.
  if (( ${#out[@]} )); then printf '%s\n' "${out[@]}"; fi
}

# Locate ONE file inside a repo's cache, downloading just that file if absent.
#
# For GGUF entries we fetch file-by-file rather than whole-repo: such a repo
# ships several mutually exclusive quants of the same model (the since-removed
# bonsai2's repo: its F16 alone is 53.8 GB), so resolve_snapshot's whole-repo
# download — right for vLLM, where every shard is needed — would pull ~60 GB
# to use 7.4 GB of it.
#
# The catch is that HuggingFace opens a NEW snapshots/<rev>/ directory whenever
# the repo revision changes, so two files fetched weeks apart legitimately live
# under different revisions and NO single snapshot holds both. Resolve each file
# to wherever it actually is (newest revision first) instead of assuming one
# complete snapshot exists.
resolve_cached_file() {
  local repo="$1" want="$2"
  local root="$SCRIPT_DIR/cache/models--${repo//\//--}/snapshots"
  local hit
  hit=$(ls -1dt "$root"/*/"$want" 2>/dev/null | head -1 || true)
  if [[ -z "$hit" ]]; then
    echo ">>> $want not in cache — downloading it from $repo..." >&2
    "$SCRIPT_DIR/download-model.sh" "$repo" "*$want" >&2
    hit=$(ls -1dt "$root"/*/"$want" 2>/dev/null | head -1 || true)
  fi
  [[ -n "$hit" ]] || {
    echo "run.sh: $want not found in $repo even after downloading" >&2
    echo "  try: make download REPO=$repo GLOB='*$want'" >&2
    exit 1; }
  printf '%s' "$hit"
}

# ─── Dispatch ────────────────────────────────────────────────────────────
case "${1:-}" in
  -h|--help) usage ;;
  --list)    list_only ;;
esac

target=""
case "${1:-}" in
  "")   target="$(pick_model)" ;;
  *)    target="$1"; shift ;;
esac
[ -n "$target" ] || { echo "No model selected." >&2; exit 1; }

EXTRA_ENV=()
EXTRA_VOLS=()
MODEL_ARGS=()
SNAPSHOT_REPO=""
SPECULATOR_REPO=""   # optional EAGLE3/draft repo; downloaded to cache and resolved by id
RUNTIME="vllm"       # "llamacpp" for models vLLM cannot load (see LLAMACPP_IMAGE)
GGUF_FILE=""         # llamacpp: weights file inside the snapshot dir
MMPROJ_FILE=""       # llamacpp: optional vision projector next to it
BASALT_FILE=""       # basalt: the .basalt pack inside the snapshot dir
BASALT_RECIPE=""     # basalt: build BASALT_FILE locally (build-basalt-pack.sh) instead of downloading it
BASALT_PARTS=()      # basalt: the pack is published in pieces — joined in this order into cache/basalt-packs/BASALT_FILE
BASALT_SHA256=""     # basalt: expected sha256 of the joined pack (checked once, after joining)
VLLM_IMAGE=""        # vllm: pin this entry to a release (e.g. vllm/vllm-openai:v0.32.0) when :latest regresses it
select_model "$target"

# Always launch detached. Tolerate a leading `-d` for backward compat.
if [[ "${1:-}" == "-d" ]]; then
  shift
fi

# HF cache snapshot/ entries are symlinks into ../../blobs/<hash>, so we must
# bind-mount the whole cache/ tree (not just the snapshot dir).
cache_path_in_container() { printf '/root/.cache/huggingface/%s' "${1#$SCRIPT_DIR/cache/}"; }

if [[ "$RUNTIME" == "llamacpp" ]]; then
  # Per-file, because these two may sit under different revisions (see
  # resolve_cached_file). Each gets its own container path.
  GGUF_HOST="$(resolve_cached_file "$SNAPSHOT_REPO" "$GGUF_FILE")"
  GGUF_CONTAINER="$(cache_path_in_container "$GGUF_HOST")"
  if [[ -n "$MMPROJ_FILE" ]]; then
    MMPROJ_HOST="$(resolve_cached_file "$SNAPSHOT_REPO" "$MMPROJ_FILE")"
    MMPROJ_CONTAINER="$(cache_path_in_container "$MMPROJ_HOST")"
  fi
  SNAPSHOT_HOST="$(dirname "$GGUF_HOST")"   # display only
elif [[ "$RUNTIME" == "basalt" && -n "$BASALT_RECIPE" ]]; then
  # A pack nobody publishes: converted here from pinned checkpoints, on a miss.
  PACK_HOST="$SCRIPT_DIR/cache/basalt-packs/$BASALT_FILE"
  if [[ ! -f "$PACK_HOST" ]]; then
    echo ">>> $BASALT_FILE missing — building it from its recipe ($BASALT_RECIPE)" >&2
    BASALT_IMAGE="$BASALT_IMAGE" "$SCRIPT_DIR/build-basalt-pack.sh" "$BASALT_RECIPE" >&2 || {
      echo "run.sh: failed to build $BASALT_FILE" >&2; exit 1; }
  fi
  PACK_CONTAINER="$(cache_path_in_container "$PACK_HOST")"
  SNAPSHOT_HOST="$(dirname "$PACK_HOST")"   # display only
elif [[ "$RUNTIME" == "basalt" && ${#BASALT_PARTS[@]} -gt 0 ]]; then
  # A pack published in pieces (HF caps single files; the publisher splits the
  # pack with no container format): fetch each piece, join them in order into
  # cache/basalt-packs/, check the joined file against BASALT_SHA256, then drop
  # the pieces (blob + snapshot link) so the pack is not on disk twice.
  PACK_HOST="$SCRIPT_DIR/cache/basalt-packs/$BASALT_FILE"
  if [[ ! -f "$PACK_HOST" ]]; then
    echo ">>> $BASALT_FILE missing — fetching ${#BASALT_PARTS[@]} parts from $SNAPSHOT_REPO and joining them" >&2
    mkdir -p "$(dirname "$PACK_HOST")"
    part_paths=()
    for part in "${BASALT_PARTS[@]}"; do part_paths+=("$(resolve_cached_file "$SNAPSHOT_REPO" "$part")"); done
    cat "${part_paths[@]}" > "$PACK_HOST.partial" || { echo "run.sh: joining $BASALT_FILE failed" >&2; rm -f "$PACK_HOST.partial"; exit 1; }
    if [[ -n "$BASALT_SHA256" ]]; then
      echo ">>> checking $BASALT_FILE (sha256, ~1 min)" >&2
      got=$(sha256sum "$PACK_HOST.partial" | cut -d' ' -f1)
      [[ "$got" == "$BASALT_SHA256" ]] || {
        echo "run.sh: $BASALT_FILE sha256 $got != expected $BASALT_SHA256 — parts left in cache, nothing joined" >&2
        rm -f "$PACK_HOST.partial"; exit 1; }
    fi
    mv "$PACK_HOST.partial" "$PACK_HOST"
    # The parts are now duplicates of the pack: drop each one's whole link
    # chain (snapshot -> repo blob -> shared blob store, depending on the hf
    # version) and the file at its end.
    for p in "${part_paths[@]}"; do
      while [[ -L "$p" ]]; do
        next="$(readlink "$p")"; [[ "$next" == /* ]] || next="$(dirname "$p")/$next"
        rm -f "$p"; p="$next"
      done
      rm -f "$p"
    done
  fi
  PACK_CONTAINER="$(cache_path_in_container "$PACK_HOST")"
  SNAPSHOT_HOST="$(dirname "$PACK_HOST")"   # display only
elif [[ "$RUNTIME" == "basalt" ]]; then
  # One self-contained file per pack, fetched alone (the repo may carry others).
  PACK_HOST="$(resolve_cached_file "$SNAPSHOT_REPO" "$BASALT_FILE")"
  PACK_CONTAINER="$(cache_path_in_container "$PACK_HOST")"
  SNAPSHOT_HOST="$(dirname "$PACK_HOST")"   # display only
else
  SNAPSHOT_HOST="$(resolve_snapshot "$SNAPSHOT_REPO")"
fi
SNAPSHOT_CONTAINER="$(cache_path_in_container "$SNAPSHOT_HOST")"

# Speculative-decoding draft head (if the model sets one): ensure it's in the
# mounted cache so vLLM resolves it by repo id offline, like the main weights.
[[ -n "$SPECULATOR_REPO" ]] && resolve_snapshot "$SPECULATOR_REPO" >/dev/null

# llamacpp runtime: the fork image has no registry to pull from, so build it
# locally on a miss (same contract as resolve_snapshot for weights).
if [[ "$RUNTIME" == "llamacpp" ]]; then
  if ! docker image inspect "$LLAMACPP_IMAGE" >/dev/null 2>&1; then
    echo ">>> $LLAMACPP_IMAGE missing — building it (one-off, ~20 min)" >&2
    "$SCRIPT_DIR/build-llamacpp.sh" || {
      echo "run.sh: failed to build $LLAMACPP_IMAGE" >&2; exit 1; }
  fi
elif [[ "$RUNTIME" == "basalt" ]]; then
  if ! docker image inspect "$BASALT_IMAGE" >/dev/null 2>&1; then
    echo ">>> $BASALT_IMAGE missing — building it (one-off)" >&2
    BASALT_IMAGE="$BASALT_IMAGE" BASALT_REF="${BASALT_REF:-}" "$SCRIPT_DIR/build-basalt.sh" || {
      echo "run.sh: failed to build $BASALT_IMAGE" >&2; exit 1; }
  fi
fi

# Another stack on this host may already publish the same port (seen: a compose
# project on the same VPN address grabbed it at boot). Docker only reports that
# as "port is already allocated" AFTER the rm -f below — the old model is gone
# and the new container sits in `Created` — so check first and name the owner.
# Overlap = same host port and same address, or either side on the wildcard.
port_owners=$(docker ps --filter "publish=$HOST_PORT" --format '{{.Names}}' 2>/dev/null \
  | while read -r n; do
      [[ "$n" == "$CONTAINER_NAME" ]] && continue
      docker inspect -f '{{range $p, $b := .HostConfig.PortBindings}}{{range $b}}{{.HostIp}} {{.HostPort}}{{"\n"}}{{end}}{{end}}' "$n" 2>/dev/null \
        | while read -r ip port; do
            [[ "$port" == "$HOST_PORT" ]] || continue
            [[ -z "$ip" || "$ip" == "0.0.0.0" || "$HOST_IP" == "0.0.0.0" || "$ip" == "$HOST_IP" ]] \
              && { echo "$n"; break; }
          done
    done)
if [[ -n "$port_owners" ]]; then
  echo "run.sh: ${HOST_IP}:${HOST_PORT} is already published by another container: ${port_owners//$'\n'/, }" >&2
  echo "run.sh: pick a free port (HOST_PORT=… in .env, or the UI's \"Model serving bind\") — nothing was stopped" >&2
  exit 1
fi

# Stop any previous container first; only one binds the port.
docker rm -f "$CONTAINER_NAME" >/dev/null 2>&1 || true

mkdir -p "$SCRIPT_DIR/logs"

RUN_ARGS=(
  --name "$CONTAINER_NAME"
  # Record which lineup key launched this container. vLLM never sees it; the
  # web UI (ui/) reads it via `docker inspect` to know what's running, since
  # /v1/models always reports the full SERVED_ALIASES list.
  --label "vllm.model-key=$target"
  --runtime nvidia
  --gpus all
  --ipc host
  -p "${HOST_IP}:${HOST_PORT}:${CONTAINER_PORT}"
  -v "$SCRIPT_DIR/cache:/root/.cache/huggingface"
  -v "$SCRIPT_DIR/logs:/logs"
  -e "HF_HUB_CACHE=/root/.cache/huggingface"
  --health-cmd "$HEALTHCHECK_CMD"
  --health-interval 30s
  --health-timeout 10s
  --health-retries 3
  --health-start-period 300s
  "${EXTRA_ENV[@]}"
  "${EXTRA_VOLS[@]}"
)

# Optional bearer token gating vLLM's own /v1 endpoints (vLLM reads
# VLLM_API_KEY; equivalent to --api-key but passed as env so the secret never
# shows up in `ps` output or launch logs). The web UI and `make` set this to the
# UI's internal upstream_key, so clients reach the model only through the
# token-gated proxy, wherever it binds; set VLLM_API_KEY in .env to gate manual
# launches too. /health and /metrics stay
# unauthenticated (healthcheck + monitoring depend on that).
# llama-server reads the same secret from LLAMA_API_KEY (its --api-key flag,
# as env so it stays out of `ps`). Unlike vLLM it gates /metrics behind that key
# (only /health stays open), so every /metrics scraper — watchdog-vllm.sh, the
# UI's monitor — sends the key it reads from this container's Env.
if [[ -n "${VLLM_API_KEY:-}" ]]; then
  if [[ "$RUNTIME" == "llamacpp" ]]; then
    RUN_ARGS+=(-e "LLAMA_API_KEY=$VLLM_API_KEY")
  elif [[ "$RUNTIME" == "basalt" ]]; then
    # Basalt takes the key only as --api-key or --api-key-file. The env copy is
    # what the UI proxy and the watchdog read back (docker inspect, as for the
    # others); the launch wrapper below writes it to a 0600 file for the server.
    RUN_ARGS+=(-e "BASALT_API_KEY=$VLLM_API_KEY")
  else
    RUN_ARGS+=(-e "VLLM_API_KEY=$VLLM_API_KEY")
  fi
fi

# Basalt locks tables it keeps in RAM (--ple-io ram: Qwen4's 10.7 GiB n-gram
# table) with mlock; Docker's default 8 MiB memlock limit makes that fail
# ("PLE table lock incomplete") and the pages stay unlocked, i.e. swappable.
[[ "$RUNTIME" == "basalt" ]] && RUN_ARGS+=(--ulimit memlock=-1:-1)
# Basalt >= 0.10 images run as uid 1000, which cannot enter the 0700 /root
# that holds the cache mount; run as root like the older images.
[[ "$RUNTIME" == "basalt" ]] && RUN_ARGS+=(--user 0:0)

# Always detached. Restart policy = resilience (survive crash + reboot); see
# RESTART_POLICY above. Set RESTART_POLICY=no to debug a config that won't boot.
RUN_ARGS+=(-d --restart "$RESTART_POLICY")

display_ip="$HOST_IP"
[[ "$display_ip" == "0.0.0.0" ]] && display_ip="localhost"

echo ">>> model       : $target"
echo ">>> runtime     : $RUNTIME"
echo ">>> snapshot    : $SNAPSHOT_HOST"
echo ">>> endpoint    : http://${display_ip}:${HOST_PORT}/v1"
if [[ "$RUNTIME" == "basalt" ]]; then
  echo ">>> served name : $target (only — the UI proxy rewrites other names)"
else
  echo ">>> served name : default (+ aliases)"
fi

if [[ "$RUNTIME" == "llamacpp" ]]; then
  # llama-server's own infrastructure flags. --alias takes the SAME alias list
  # vLLM gets via --served-model-name (comma-separated here), so any client
  # model ID keeps resolving; --metrics is OFF by default upstream and
  # watchdog-vllm.sh needs the counters to spot a livelock.
  LLAMACPP_ARGS=(
    -m "$GGUF_CONTAINER"
    --host 0.0.0.0
    --port "$CONTAINER_PORT"
    --alias "$(IFS=,; echo "${SERVED_ALIASES[*]}")"
    --metrics
  )
  [[ -n "$MMPROJ_FILE" ]] && LLAMACPP_ARGS+=(--mmproj "$MMPROJ_CONTAINER")
  # Host-RAM prompt cache, sized to this machine (40% of RAM) instead of
  # llama-server's 8 GiB default. With -np 1 a second conversation (an agent's
  # subagent, another user) evicts the slot, and on these hybrid DeltaNet models
  # the only way back is a saved state: one 173K-token conversation is a ~5 GB
  # entry, so 8 GiB holds one and every switch re-prefilled ~170K tokens
  # (~100 s — seen 2026-11-01 as client timeouts). Placed before MODEL_ARGS so
  # a model block or CLI --cache-ram still wins (llama-server is last-wins).
  mem_mib=$(awk '/^MemTotal:/{printf "%d", $2/1024}' /proc/meminfo 2>/dev/null || echo 0)
  (( mem_mib > 0 )) && LLAMACPP_ARGS+=(--cache-ram "$(( mem_mib * 40 / 100 ))")
  # COMMON_ARGS is vLLM-only and deliberately NOT passed here.
  mapfile -t USER_ARGS < <(translate_vllm_args "$@")
  echo ">>> cli args    : ${MODEL_ARGS[*]} ${USER_ARGS[*]}"
  docker run "${RUN_ARGS[@]}" "$LLAMACPP_IMAGE" \
    "${LLAMACPP_ARGS[@]}" \
    "${MODEL_ARGS[@]}" \
    "${USER_ARGS[@]}"
elif [[ "$RUNTIME" == "basalt" ]]; then
  # Basalt answers to ONE model name (its --alias) and 404s the rest, so the
  # SERVED_ALIASES trick does not apply: it serves the run.sh key, and the
  # vllm.served-model label tells the UI proxy to rewrite each request's
  # "model" to it. --image-remote-only: requests reach it forwarded (UI proxy,
  # docker bridge), so none may name local image files or private URLs.
  BASALT_ARGS=(
    "$PACK_CONTAINER"          # `basalt serve PACK` — the pack must come first
    --alias "$target"
    --host 0.0.0.0
    --port "$CONTAINER_PORT"
    --image-remote-only
  )
  RUN_ARGS+=(--label "vllm.served-model=$target")
  # COMMON_ARGS is vLLM-only and deliberately NOT passed here; the UI override
  # panel's vLLM spellings are mapped like translate_vllm_args does for
  # llama-server (Basalt's argparse is last-wins too).
  USER_ARGS=()
  while (( $# )); do
    case "$1" in
      --max-model-len)          USER_ARGS+=(--max-context "$2"); shift 2 ;;
      --max-model-len=*)        USER_ARGS+=(--max-context "${1#*=}"); shift ;;
      --max-num-seqs)           USER_ARGS+=(--max-running "$2"); shift 2 ;;
      --max-num-seqs=*)         USER_ARGS+=(--max-running "${1#*=}"); shift ;;
      --gpu-memory-utilization) echo ">>> note: Basalt sizes memory itself; dropping $1 $2" >&2; shift 2 ;;
      --gpu-memory-utilization=*) echo ">>> note: Basalt sizes memory itself; dropping $1" >&2; shift ;;
      *)                        USER_ARGS+=("$1"); shift ;;
    esac
  done
  echo ">>> cli args    : ${MODEL_ARGS[*]} ${USER_ARGS[*]}"
  # The wrapper turns the env key into --api-key-file (a 0600 file inside the
  # container) so the secret never appears in `ps`; HOME (/data in the image)
  # holds the engine's per-model log folder and must exist.
  docker run "${RUN_ARGS[@]}" --entrypoint /bin/sh "$BASALT_IMAGE" -c '
      mkdir -p "$HOME"
      if [ -n "$BASALT_API_KEY" ]; then
        umask 077; printf "%s\n" "$BASALT_API_KEY" > /tmp/basalt-api-key
        set -- "$@" --api-key-file /tmp/basalt-api-key
      fi
      exec basalt serve "$@"' basalt-serve \
    "${BASALT_ARGS[@]}" \
    "${MODEL_ARGS[@]}" \
    "${USER_ARGS[@]}"
else
  echo ">>> cli args    : ${MODEL_ARGS[*]} ${COMMON_ARGS[*]} $*"
  # Order matters: COMMON_ARGS first (shared defaults), MODEL_ARGS second
  # (per-model overrides), "$@" last (user overrides everything). vLLM's argparse
  # takes the last-wins value for repeated flags.
  # A per-entry pin wins over :latest (pulled by docker run on first use).
  docker run "${RUN_ARGS[@]}" "${VLLM_IMAGE:-$IMAGE}" \
    "$SNAPSHOT_CONTAINER" \
    "${COMMON_ARGS[@]}" \
    "${MODEL_ARGS[@]}" \
    "$@"
fi

echo ">>> restart     : $RESTART_POLICY (survives crash + reboot; healthcheck on /health)"
echo ">>> started detached — tail with ./logs-vllm.sh, stop with ./stop-vllm.sh"
echo ">>> resilience  : for hang recovery, schedule ./watchdog-vllm.sh (see README)"
