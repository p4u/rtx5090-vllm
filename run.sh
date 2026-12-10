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
# Image is vllm/vllm-openai:latest (currently 0.32.0 — every key passed
# boot+completion on it 2026-10-29; the ctx ceilings were verified on 0.28.0;
# qwen38-27b REQUIRES >= 0.28 — the Qwen3.8 arch is missing before it). The two unsloth qwen36
# entries REQUIRE vLLM >= 0.24 (quantized lm_head). NOTE: the LilaRest text-only
# Gemma 4 (gemma4-coder) was REMOVED — its quantized lm_head breaks the gemma4.py
# tie_weights() path on vLLM >= 0.24; gemma4-vision (unquantized lm_head) replaces
# it. Other entries were first verified on 0.22.1 — re-check a model if its
# numbers look off after an image pull.
#
# Most entries run on that vLLM image. bonsai2 is the exception: RUNTIME=llamacpp
# launches it on a locally-built prism-ml llama.cpp fork (./build-llamacpp.sh),
# the only engine that can execute its ternary tensors — see its case block.
# qwen38-uncensored and qwen38-fable ride the same fork image (plain GGUF +
# embedded MTP head: llama.cpp's draft-mtp beats every vLLM build on this card).
# inkling2-mini, qwen4-uncensored(-fast) and qwen38-uncensored-basalt run on a third
# engine, Basalt (RUNTIME=basalt, ./build-basalt.sh): its .basalt pack format
# is readable by nothing else.
#
#   model              params         quant         ctx     tool-parser   notes
#   ─────────────────  ─────────────  ────────────  ──────  ────────────  ─────────────────
#   bonsai2            27B dense+vis  ternary PQ2_0 262K    jinja         ⭐ FASTEST: ~157 t/s, 6.8 GB weights [llama.cpp fork, NOT vLLM]
#   qwen38-uncensored  27B dense+vis  Q5_K_M+MTP    432K    jinja         Qwen3.8 abliterated (RVN), ~100 t/s, 4 slots, YaRN x4 + q4_0 KV [llama.cpp fork]
#   qwen38-fable       27B dense+vis  Q4_K_M+MTP    512K    jinja         DavidAU TURBO Fable fine-tune, uncensored, short thinking, ~109 t/s [llama.cpp fork]
#   qwen4-uncensored   MoE 3B act+vis MXFP8+DFlash2 1M     engine        ⭐ Qwen4-35B-A3B abliterated, 8-bit, ~360 t/s, 21K t/s prefill, 64 slots [Basalt]
#   qwen4-uncensored-fast MoE 3B act  NVFP4+DFlash2 1M     engine        Same model family 4-bit (Heretic ARA): ~440 t/s, 34K t/s prefill [Basalt]
#   qwen38-uncensored-basalt 27B+vis NVFP4+DFlash2 262K  engine      ⭐ RVN uncensored on Basalt, ~200-325 t/s, 14.7K t/s prefill, KV-pool slots [Basalt]
#   inkling2-mini      MoE 3.4B act   NVFP4 experts 524K    engine        ⭐ Inkling 2 Mini, ~280 t/s, vision, KV-pool slots, 1M boots [Basalt]
#   qwen38-27b         27B dense      NVFP4-dyn     262K    qwen3_xml     ⭐ Qwen3.8 QUALITY flavor (mm off) [needs vLLM>=0.28]
#   qwen38-fast        27B dense      NVFP4+MTP     262K    qwen3_xml     Qwen3.8 SPEED flavor, ~44.7 t/s spec decode (mm off) [>=0.28]
#   qwen38-vision      27B dense+vis  NVFP4         131K    qwen3_xml     Qwen3.8 VISION flavor, image input [>=0.28]
#   qwen36-27b-awq     27B dense      AWQ 4-bit     262K    qwen3_xml     ⭐ PREFERRED 27B, 2x decode vs nvfp4
#   qwen36-27b-nvfp4   27B dense      NVFP4         262K    qwen3_xml     Blackwell-native FP4
#   qwen36-27b-unsloth 27B dense      NVFP4-dyn     262K    qwen3_xml     unsloth dynamic NVFP4, higher-q (mm off) [needs vLLM>=0.24]
#   qwen36-fast        35B/3B  MoE    NVFP4-dyn     262K    qwen3_coder   unsloth 35B-A3B, thinks heavily (mm off) [needs vLLM>=0.24]
#   cascade2           30B/3B  MoE    NVFP4         131K    qwen3_coder   ⭐ Mamba2+attn, perfect tool, LiveCB 87.2%
#   qwen36             35B/3B  MoE    NVFP4         196K    qwen3_coder   vision + reasoning, fastest decode
#   qwen3-coder        30B/3B  MoE    AWQ 4-bit     221K    qwen3_coder   non-thinking coder specialist
#   gemma4             26B/4B  MoE    AWQ 4-bit     262K    gemma4        text+tool, 86.4% τ²-bench (mm disabled)
#   gemma4-vision      31B dense+vis  NVFP4         128K    gemma4        vision+reasoning Gemma 4, ~69 t/s (verified 0.25.1)
#   gpt-oss            21B/3.6B MoE   MXFP4         131K    openai        fastest; Reasoning: low|medium|high
#   nemotron3          31B/3B  MoE    NVFP4         224K    qwen3_coder   NVIDIA Omni, reasoning (mm disabled)
#
#   ctx = verified boot+completion ceiling on a single 32 GB 5090.
#
# ─── Picking one at a glance ────────────────────────────────────────────────
#   Newest Qwen, uncensored, fast, 1M?      → qwen4-uncensored (Qwen4-35B-A3B abliterated, 8-bit, Basalt)
#   ...and even faster, 4-bit?              → qwen4-uncensored-fast
#   Fast + vision + agentic, 524K?          → inkling2-mini  (~280 t/s MoE, Basalt; 1M boots)
#   Fastest decode, and vision too?         → bonsai2        (~157 t/s ternary 27B, llama.cpp)
#   Uncensored, fast, several agents?       → qwen38-uncensored-basalt (same weights, 3x faster, Basalt)
#   Uncensored, multi-agent, 432K?          → qwen38-uncensored (abliterated Qwen3.8, 4 slots, MTP, llama.cpp)
#   Uncensored coder, short thinking, 512K? → qwen38-fable   (DavidAU fine-tune, MTP, llama.cpp)
#   Best overall quality (newest Qwen)?     → qwen38-27b     (Qwen3.8 dense, dynamic NVFP4)
#   Newest Qwen but faster (some quality)?  → qwen38-fast    (MTP spec decode, ~1.6x)
#   Newest Qwen with vision?                → qwen38-vision  (image input, 131K)
#   Best coding quality per token?          → qwen36-27b-awq (dense, 2x decode)
#   Fastest capable daily driver + vision?  → qwen36         (3B active MoE)
#   Coder tool-loop, predictable latency?   → qwen3-coder    (no thinking blocks)
#   Strong reasoning + perfect tool-use?    → cascade2       (Mamba2+attn MoE)
#   Gemma 4 text+tool+reasoning?            → gemma4         (MoE AWQ, mm disabled)
#   Gemma 4 dense + vision?                 → gemma4-vision  (dense NVFP4, 0.24+)
#   OpenAI weights w/ reasoning dial?       → gpt-oss        ("Reasoning: high")
#   NVIDIA Omni reasoning MoE?              → nemotron3      (NVFP4, 224K)
#
# ─── Overrides ──────────────────────────────────────────────────────────────
#   Push context above the default:
#     ./run.sh qwen3-coder --max-model-len 262144
#   Free more VRAM for KV (turn memory util up):
#     ./run.sh qwen36 --gpu-memory-utilization 0.97
#   Bind a different host IP/port (default 0.0.0.0:8080):
#     HOST_IP=127.0.0.1 HOST_PORT=9090 ./run.sh gemma4
#   Listen only on one network (binds to this host's address in that subnet):
#     BIND_CIDR=10.200.0.0/24 ./run.sh gpt-oss
#   Persist any of these in a .env file (auto-sourced); see .env.example:
#     cp .env.example .env && $EDITOR .env
#   Extra vllm args:
#     ./run.sh qwen3-coder --max-num-seqs 64 --enable-chunked-prefill
#
# ─── Gotchas ────────────────────────────────────────────────────────────────
#   • Only one container at a time binds the port. Stop the previous one first.
#   • vLLM serves one model per container. To switch: ./stop-vllm.sh, then
#     ./run.sh <other>. Loading takes 30–120s depending on model size.
#   • Weights are bind-mounted from ./cache. Missing weights are downloaded
#     automatically; or fetch ahead of time with ./download-model.sh <repo>.
#   • The DeltaNet hybrids (qwen36 family) require prefix caching OFF and
#     --max-num-batched-tokens >= 4096 — both already set per-model below.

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
# Second runtime (RUNTIME=llamacpp models only; everything else uses IMAGE).
# Bonsai's ternary weights are unloadable by vLLM AND by stock llama.cpp: 402 of
# its 851 tensors use ggml type id 142, which exists only in prism-ml's fork,
# and the checkpoint carries prism.hadamard.* metadata for a Walsh-Hadamard
# activation transform applied at runtime. A loader that ignores that metadata
# returns fluent-looking garbage instead of an error, so there is no safe "just
# try it on the stock engine" path. No image is published — ./build-llamacpp.sh
# builds it, and run.sh auto-builds on a miss, like download-model.sh for weights.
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
  bonsai2 qwen4-uncensored qwen4-uncensored-fast qwen38-uncensored qwen38-uncensored-basalt qwen38-fable inkling2-mini qwen38-27b qwen38-fast qwen38-vision qwen36 qwen36-fast qwen36-27b-nvfp4 qwen36-27b-awq qwen36-27b-unsloth qwen3-coder cascade2 gemma4 gemma4-vision gpt-oss nemotron3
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
  "bonsai2|27B dense ternary PQ2_0 (prism-ml), 262K, vision — ⭐ FASTEST 27B: ~157 t/s, 6.8 GB weights [llama.cpp fork, not vLLM]"
  "qwen38-fable|27B dense Q4_K_M+MTP DavidAU TURBO Fable Cold Fusion (heretic fine-tune), 512K, vision — uncensored coder, short thinking, ~109 t/s [llama.cpp fork]"
  "qwen38-uncensored-basalt|27B dense NVFP4 RVN abliterated, 262K (shared KV pool), vision (CPU) — uncensored Qwen3.8, ~200-325 t/s [Basalt]"
  "qwen4-uncensored|Qwen4-35B-A3B abliterated, MoE 3B active, 8-bit MXFP8 experts, 1M, vision — newest Qwen, uncensored, ~360 t/s [Basalt]"
  "qwen4-uncensored-fast|Qwen4-35B-A3B abliterated (Heretic ARA), MoE 3B active NVFP4, 1M, vision — 4-bit, ~440 t/s, a bit less accurate [Basalt]"
  "inkling2-mini|MoE 3.4B active NVFP4 (Thinking Machines Inkling 2 Mini), 524K (shared KV pool), vision — ~280 t/s, DSpark drafting [Basalt]"
  "qwen38-uncensored|27B dense Q5_K_M+MTP abliterated (0bserverx RVN), 432K, 4 parallel slots, vision — uncensored Qwen3.8, ~100 t/s [llama.cpp fork]"
  "qwen38-27b|27B dense NVFP4-dynamic (unsloth), 262K — ⭐ NEWEST: Qwen3.8 QUALITY flavor, mm off (needs vLLM>=0.28)"
  "qwen38-fast|27B dense NVFP4+MTP (sakamakismile), 262K — Qwen3.8 SPEED flavor: MTP spec decode, mm off (needs vLLM>=0.28)"
  "qwen38-vision|27B dense NVFP4 (Inferact), 131K — Qwen3.8 VISION flavor: image input (needs vLLM>=0.28)"
  "qwen36-27b-awq|27B dense AWQ-INT4 (cyankiwi), 262K — ⭐ PREFERRED 27B: best quality/token, 2x faster decode"
  "qwen36-27b-nvfp4|27B dense NVFP4 (sakamakismile), 262K — Blackwell-native FP4, 27B dense"
  "qwen36-27b-unsloth|27B dense NVFP4-dynamic (unsloth), 262K — higher-quality NVFP4, mm off (needs vLLM>=0.24)"
  "qwen36-fast|35B/3B MoE NVFP4-dynamic (unsloth), 262K — 35B-A3B, thinks heavily, mm off (needs vLLM>=0.24)"
  "cascade2|30B/3B MoE NVFP4 (chankhavu), 131K — ⭐ Mamba2+attn, perfect tool-use, LiveCodeBench 87.2%"
  "qwen36|35B/3B MoE NVFP4 (RedHatAI), 196K, vision — newest Qwen flagship MoE, fastest capable decode"
  "qwen3-coder|30B/3B MoE AWQ (cyankiwi), 221K — non-thinking coder specialist, ~277 t/s"
  "gemma4|26B/4B MoE AWQ (cyankiwi), 262K — text+tool, mm disabled (86.4% τ²-bench)"
  "gemma4-vision|31B dense+vision NVFP4 (necroyancer), 128K — vision+reasoning Gemma4, ~69 t/s (verified 0.25.1)"
  "gpt-oss|21B/3.6B MoE MXFP4 (openai), 131K — ⭐ OpenAI small, Reasoning: low/med/high"
  "nemotron3|31B/3B MoE NVFP4 (NVIDIA Omni), 224K — reasoning, mm disabled, text-only"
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
    qwen36)
      # RedHatAI/Qwen3.6-35B-A3B-NVFP4 (~25 GB weights). Alibaba's newest Qwen
      # flagship MoE: hybrid Gated DeltaNet + Gated Attention, 35B total / 3B
      # active, native vision. NVFP4 via NVIDIA Model Optimizer runs natively on
      # the 5090's FP4 tensor cores (no dequant step).
      #
      # 25 GB weights is TIGHT on 32 GB — ~6 GB headroom for KV. DeltaNet hybrid
      # needs --max-num-batched-tokens >= block_size (vLLM default 2048 trips an
      # AssertionError). --no-enable-prefix-caching: DeltaNet layers carry a
      # recurrent state not reflected in KV blocks, so caching KV produces wrong
      # outputs. --max-num-seqs 1: KV headroom can't support concurrent seqs.
      # ctx 196K: 16 full-attention layers × fp8 KV ≈ 6.3 GB; 262K would need
      # ~8.4 GB which exceeds headroom.
      SNAPSHOT_REPO="RedHatAI/Qwen3.6-35B-A3B-NVFP4"
      MODEL_ARGS=(
        --max-model-len 196608
        --max-num-batched-tokens 4096
        --max-num-seqs 1
        --gpu-memory-utilization 0.95
        --kv-cache-dtype fp8
        --enforce-eager
        --no-enable-prefix-caching
        --enable-auto-tool-choice
        --tool-call-parser qwen3_coder
        --reasoning-parser qwen3
      )
      ;;
    qwen3-coder)
      # PINNED to vLLM 0.32.0: 0.34.0 reserves more memory for itself and leaves the KV
      # cache short by 0.09 GiB (10.03 of 10.12 at 221184) — the verified ctx would not start (2026-11-23).
      VLLM_IMAGE="vllm/vllm-openai:v0.32.0"
      # cyankiwi/Qwen3-Coder-30B-A3B-Instruct-AWQ-4bit (~18 GB weights).
      # 30B / 3B active MoE, 262K native ctx. AWQ INT4 (group_size=32, better
      # quality than typical 128). Tool parser qwen3_coder (canonical for this
      # family). No reasoning parser (Instruct = no thinking blocks).
      # NOTE: packed as compressed-tensors (not awq_marlin) — let vLLM
      # auto-detect by omitting --quantization.
      # ctx 221K: 262144 OOMs on KV allocation (needs 12 GiB KV, only ~11 GiB
      # available after weights). 221184 is the confirmed ceiling.
      SNAPSHOT_REPO="cyankiwi/Qwen3-Coder-30B-A3B-Instruct-AWQ-4bit"
      MODEL_ARGS=(
        --max-model-len 221184
        --kv-cache-dtype fp8
        --enable-auto-tool-choice
        --tool-call-parser qwen3_coder
      )
      ;;
    qwen36-27b-nvfp4)
      # PINNED to vLLM 0.32.0: 0.34.0 reserves more memory for itself and leaves the KV
      # cache short by 0.34 GiB (7.81 of 8.15 at 262144) — the verified ctx would not start (2026-11-23).
      VLLM_IMAGE="vllm/vllm-openai:v0.32.0"
      # sakamakismile/Qwen3.6-27B-NVFP4 (~19.7 GB weights). NVFP4 via NVIDIA
      # Model Optimizer with Blackwell sm_120 GEMM kernels, vision tower in BF16.
      # Tool parser: qwen3_xml works better than qwen3_coder for the 27B dense
      # variant (qwen3_coder was tuned for the Coder model).
      # ctx 262K: native ceiling. KV grows only on 16 full-attention layers
      # (DeltaNet layers have fixed recurrent state, no KV).
      SNAPSHOT_REPO="sakamakismile/Qwen3.6-27B-NVFP4"
      MODEL_ARGS=(
        --max-model-len 262144
        --max-num-batched-tokens 4096
        --max-num-seqs 1
        --gpu-memory-utilization 0.95
        --kv-cache-dtype fp8
        --enforce-eager
        --no-enable-prefix-caching
        --enable-chunked-prefill
        --enable-auto-tool-choice
        --tool-call-parser qwen3_xml
        --reasoning-parser qwen3
      )
      ;;
    qwen36-27b-awq)
      # PINNED to vLLM 0.32.0: 0.34.0 reserves more memory for itself and leaves the KV
      # cache short by 0.39 GiB (7.76 of 8.15 at 262144) — the verified ctx would not start (2026-11-23).
      VLLM_IMAGE="vllm/vllm-openai:v0.32.0"
      # cyankiwi/Qwen3.6-27B-AWQ-INT4 (~20.4 GB). Same Qwen3.6-27B base as the
      # NVFP4 variant but calibrated AWQ-INT4 (group_size=32). Essentially the
      # same quality as NVFP4 but ~2x faster decode → PREFERRED 27B option.
      # ctx 262K: native ceiling; KV only on 16 full-attention layers.
      SNAPSHOT_REPO="cyankiwi/Qwen3.6-27B-AWQ-INT4"
      MODEL_ARGS=(
        --max-model-len 262144
        --max-num-batched-tokens 4096
        --max-num-seqs 1
        --gpu-memory-utilization 0.95
        --kv-cache-dtype fp8
        --enforce-eager
        --no-enable-prefix-caching
        --enable-auto-tool-choice
        --tool-call-parser qwen3_xml
        --reasoning-parser qwen3
      )
      EXTRA_ENV+=(-e "PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True")
      ;;
    bonsai2)
      # prism-ml/Ternary-Bonsai-2-27B-gguf, PQ2_0 (6.8 GB) + mmproj Q8_0
      # (601 MB). RUNTIME=llamacpp — this is the ONE model here that vLLM
      # cannot serve, at any version. Qwen3.8-27B retrained so its language
      # weights carry a ternary (-1/0/+1) representation packed at 2.13
      # bits/weight into ggml type 142, a type private to prism-ml's fork;
      # inference also applies a Walsh-Hadamard transform to activations
      # (prism.hadamard.* in the GGUF header) and an inverse transform on the
      # embedding lookup. Stock llama.cpp REFUSES PQ2_0/PTQ1_0 outright but
      # loads a legacy Q2_0 silently and emits gibberish — never "just try it".
      #
      # Same Gated DeltaNet hybrid backbone as qwen38-27b (64 layers, full
      # attention every 4th, ~75% linear) so KV stays cheap at depth. At 3x
      # smaller weights than the NVFP4 27Bs, the whole 262K context fits with
      # room to spare: VERIFIED 25,408 MiB of 32,607 at -c 262144 WITH the
      # vision projector resident (7.2 GB headroom). No --gpu-memory-utilization
      # knob exists here: llama.cpp allocates the KV cache from -c, it does not
      # carve a fraction of the card.
      #
      # ctx 262K (full native), VERIFIED: needle test recalled two codes planted
      # at 25%/75% depth in a 249,736-token prompt (also at 131,013).
      # SPEED (measured, batch 1, streaming): decode 142.1 t/s on short prompts
      # — 5x qwen38-27b (28.5) and 3.2x qwen38-fast (44.7). Decode DOES decay
      # with depth, unlike the vLLM dense entries which stay flat: 134 t/s @8K,
      # 115 @40K, 81 @131K, 58.8 @250K (still 2x qwen38-27b at full context).
      # Prefill is the trade — roughly half of vLLM's: 3,765 t/s @8K, 3,287
      # @40K, 1,896 @131K, 1,202 @250K (vLLM does ~2,100 at 259K). Deep prompts
      # cost real wall-clock: a 250K prefill is ~3.5 min. Short-to-mid context
      # chat is where this model wins outright.
      # Fork pin c96baf4 (2026-10-25, fused PQ2_0 Hadamard/q8_1 kernels): short-
      # prompt decode 156.8 t/s (server timings, vs 142.9 on the old pin at the
      # same measure); needle recalled at 257,699 tokens, prefill 1,168 t/s
      # there; vision + tool calls re-checked.
      #
      # --jinja is REQUIRED for OpenAI tool calling (verified: emits proper
      # tool_calls). Thinking is always on (reasoning_content streams); cap it
      # per request with --reasoning-budget N. Vision verified through the
      # projector. The loader suggests --image-min-tokens 1024 for Qwen-VL
      # grounding accuracy; left unset here (untested, costs prefill).
      # Sampling defaults are the publisher's for Bonsai 2 (temp 1.0).
      RUNTIME="llamacpp"
      SNAPSHOT_REPO="prism-ml/Ternary-Bonsai-2-27B-gguf"
      GGUF_FILE="Ternary-Bonsai-2-27B-PQ2_0.gguf"
      MMPROJ_FILE="Ternary-Bonsai-2-27B-mmproj-Q8_0.gguf"
      MODEL_ARGS=(
        -c 262144
        -ngl 99
        -fa on
        --jinja
        --temp 1.0
        --top-p 0.95
        --top-k 20
      )
      ;;
    qwen38-uncensored)
      # 0bserverx/Qwen3.8-27B-Heretic-Abliterated-Uncensored-GGUF, "RVN":
      # Qwen3.8-27B with refusals removed by ARA (Heretic's arbitrary-rank
      # ablation) plus two refinement passes. Publisher's numbers: refusals
      # 0-1/100 harmful prompts, KL 0.0085 vs base — the lowest-damage, fewest-
      # refusal Qwen3.8 abliteration found (2026-10-29 survey; JonathanColetti
      # 12/100 KL 0.119, llmfan46 3/100 KL 0.024, the NVFP4/AWQ vLLM builds
      # publish worse or no numbers). GGUF-only, so it runs on the llama.cpp
      # fork image (standard quants; qwen35 arch + draft-mtp both supported).
      #
      # Q5_K_M "-multilingual-mtp" (19.7 GB): main weights + the official MTP
      # head (abliteration never touched it, so drafts stay output-equivalent).
      # Q6_K-mtp (22.5 GB) was tested and does NOT leave room for long context:
      # Q5_K_M at 262K/q8_0 KV already sits at 30.2 of 32.6 GB.
      #
      # ctx 432K shared by 4 slots (was 480K with -np 1 — see SLOTS below).
      # Context history, VERIFIED 2026-10-30 at -np 1: beyond the native
      # 262,144 via Qwen's official YaRN recipe (factor 4 over 262144, rated to
      # ~1M). llama-server caps each slot at the GGUF's n_ctx_train, so
      # context_length is overridden to 1048576 (without it, -c 393216 silently
      # serves 262144). KV is q4_0 to fit: 31.5 GB of 32.6 at -c 491520 with
      # the projector loaded; -c 524288 OOMs on the compute buffer. Needle
      # recalled at 481,173 tokens (prefill 878 t/s, ~9 min), 378,765 and
      # 257,699. Trade-offs: q4_0 KV and static YaRN cost a little quality at
      # every length (Qwen's caveat); for native-262K behaviour drop the YaRN
      # flags and use -c 262144 -ctk q8_0 -ctv q8_0 (verified: needle at
      # 257,699, 30.2 GB).
      # SPEED: decode ~99-106 t/s short prompts (MTP depth 2 on CUDA,
      # acceptance ~0.69-0.75), vs 28.5 qwen38-27b / 44.7 qwen38-fast on vLLM.
      # SLOTS: -np 4 --kv-unified (changed 2026-11-22). At -np 1 a multi-agent
      # workload (several agents/subagents at once) queued behind whichever
      # request was producing a 10K+ token answer: 9 requests deferred, 244 of
      # 302 cancelled in 6 h, 193 of the 194 that waited 60 s+ never got a
      # token. Four slots share ONE pool, so a request alone can still use all
      # of it, but concurrent long contexts can exhaust it ("context exceeded").
      # The extra slots' DeltaNet + MTP-draft states cost VRAM: -c 491520 OOMs
      # (MTP draft context, +600 MiB); -c 442368 = 31.7 GB, 31.8 after vision.
      # Measured with live traffic: aggregate ~98 t/s over 4 requests, 43-62
      # t/s each (MTP acceptance 0.51-0.64 under parallel load). A long prefill
      # in one slot slows decode in the others — llama.cpp does not prioritise
      # decode over prefill: after a restart (RAM cache empty) 3-4 agents re-
      # prefilling 25-136K at once ran at 92-600 t/s each, decode fell to <1
      # t/s, and the pool overflowed ("Context size has been exceeded"): 13
      # failed requests in 10 min. Warm, it then ran 32 completed / 0 failed
      # over the next hour. -np 2 is the fallback if cold bursts recur.
      # Needle at 99,386 tokens with
      # parallel slots. --n-predict 32768 caps any single answer (pi's maxTokens)
      # so a runaway generation cannot hold a slot for minutes.
      # Vision + tool calls (--jinja) verified with MTP on. Sampling = Qwen3.8
      # thinking-mode defaults (temp 1.0, top-p 0.95, top-k 20).
      RUNTIME="llamacpp"
      SNAPSHOT_REPO="0bserverx/Qwen3.8-27B-Heretic-Abliterated-Uncensored-GGUF"
      GGUF_FILE="RVN-Q5_K_M-multilingual-mtp.gguf"
      MMPROJ_FILE="mmproj-Qwen3.8-27B-Q8_0.gguf"
      MODEL_ARGS=(
        -c 442368
        -ngl 99
        -fa on
        -np 4
        --kv-unified
        --n-predict 32768
        -ctk q4_0
        -ctv q4_0
        --rope-scaling yarn
        --rope-scale 4
        --yarn-orig-ctx 262144
        --override-kv qwen35.context_length=int:1048576
        --spec-type draft-mtp
        --jinja
        --temp 1.0
        --top-p 0.95
        --top-k 20
      )
      ;;
    qwen38-fable)
      # DavidAU/Qwen3.8-27B-TURBO-Fable-Cold-Fusion-735-882-Heretic-Uncensored-
      # NEO-CODER-MAX-MTP-GGUF: a FINE-TUNE, not a plain abliteration. Qwen3.8-
      # 27B merged/tuned with DavidAU's "Cold Fusion" + Fable Fusion 711 recipes
      # (Fable/Opus/GPT-5 reasoning traces), Heretic-ARA'd at both ends.
      # Publisher's numbers: refusals 11/100 (stage-2 KL 0.0025), ARC-C 0.735 /
      # ARC-E 0.882 (mxfp8), and "TURBO" = thinking blocks 1/2 to 1/10 the size
      # of stock Qwen3.8. Compare qwen38-uncensored (RVN: 0-1/100, KL 0.0085, no
      # tuning) — this one trades some uncensoring for the tune.
      #
      # Q4_K_M "NEO-CODER-MAX" MTP (18.5 GB; NEO dual imatrix, output/embed kept
      # higher, MTP head Q8_0) + mmproj-F16 (0.93 GB). The publisher's floor is
      # Q4_K_M; Q5_K_M-MTP (21.2 GB) was tested too but tops out ~400K
      # (30.9 GB at -c 393216), so context priority picked Q4_K_M.
      #
      # ctx 512K, VERIFIED 2026-11-01: YaRN x4 over the native 262144 + q4_0
      # KV + the n_ctx_train override (see qwen38-uncensored for why each is
      # needed). -c 524288 = 31.7 GB of 32.6 with the projector loaded — the
      # ceiling (+32K ≈ +0.75 GB would not fit). Needle
      # recalled at 512,219 tokens (prefill 842 t/s, ~10 min).
      # SPEED: decode ~109 t/s short prompts, MTP acceptance 0.88-0.95 (the tune
      # writes predictable text). Vision + tool calls (--jinja) verified with
      # MTP on. temp 0.6: the publisher's setting for this coder build and
      # for MTP (higher temps cut acceptance); rep-pen stays off. Its embedded
      # template also takes chat_template_kwargs reasoning_effort
      # (xhigh default | medium | low).
      RUNTIME="llamacpp"
      SNAPSHOT_REPO="DavidAU/Qwen3.8-27B-TURBO-Fable-Cold-Fusion-735-882-Heretic-Uncensored-NEO-CODER-MAX-MTP-GGUF"
      GGUF_FILE="Qwen3.8-27B-TurboFCFusion-735-882-Here-Uncen-NEO-CODER-MAX-MTP-Q4_K_M.gguf"
      MMPROJ_FILE="mmproj-F16.gguf"
      MODEL_ARGS=(
        -c 524288
        -ngl 99
        -fa on
        -np 1
        -ctk q4_0
        -ctv q4_0
        --rope-scaling yarn
        --rope-scale 4
        --yarn-orig-ctx 262144
        --override-kv qwen35.context_length=int:1048576
        --spec-type draft-mtp
        --jinja
        --temp 0.6
        --top-p 0.95
        --top-k 20
      )
      ;;
    qwen38-uncensored-basalt)
      # The qwen38-uncensored weights (0bserverx's RVN abliteration of
      # Qwen3.8-27B) on Basalt instead of llama.cpp: 3x the decode, ~5x the
      # prefill. No published pack, so run.sh builds one on a miss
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
      # Why 8-bit (coding benchmark, Basalt 0.7.2, 3 runs each): 86% (hard
      # tier 13/18) vs 80% (8/18) for the 4-bit qwen4-uncensored-fast at the
      # same settings, and 80% vs 72% for the stock pack in 8 vs 4 bits —
      # consistent, though near the +-7-point run-to-run noise.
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
      # is 1.0): on the coding benchmark 80% vs 78% over 5 runs at 1.0 —
      # within noise (+-7 points between identical runs) but among the best of
      # every setting tried, and the fastest (2.3 min per pass). Requests that
      # send their own temperature still win.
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
    qwen38-27b)
      # PINNED to vLLM 0.32.0: 0.34.0 reserves more memory for itself and leaves the KV
      # cache short by 0.58 GiB (7.57 of 8.15 at 262144) — the verified ctx would not start (2026-11-23).
      VLLM_IMAGE="vllm/vllm-openai:v0.32.0"
      # unsloth/Qwen3.8-27B-NVFP4 (~22 GB). Unsloth Dynamic v3.0 NVFP4 of
      # Qwen3.8-27B — the direct successor of the Qwen3.6 27B dense VL line
      # (released 2026-08-13, Apache 2.0). Same Gated DeltaNet hybrid layout:
      # 64 layers, full attention every 4th → only 16 layers grow KV
      # (4 KV heads x 256 head_dim → ~32 KB/token at fp8). Mixed-precision
      # dynamic quant (lm_head kept FP8) = quality-first; ~1.4 GB LIGHTER than
      # the 3.6 unsloth so full-native ctx has more headroom.
      # Vision disabled via --limit-mm-per-prompt: text-only focus, skips
      # encoder profiling, frees memory for KV (context priority).
      # compressed-tensors → auto-detected (omit --quantization).
      # REQUIRES vLLM >= 0.28: Qwen3_5ForConditionalGeneration + FP8 lm_head
      # (verified on 0.28.0; the 0.25.1 image predates the arch).
      # MTP head ships in the weights — enable speculative decoding with
      #   --speculative-config '{"method":"mtp","num_speculative_tokens":2}'
      # only if you can spare the VRAM; it shrinks the KV pool below full ctx.
      # ctx 262K (full native), VERIFIED on 0.28.0: KV 8.45 GiB → pool 269,809
      # tokens (1.03x). Needle test at 259K prompt tokens: exact recall of two
      # planted codes, 122s wall. --enforce-eager is mandatory at full ctx:
      # CUDA graphs need ~2.5 GiB and only ~0.45 GiB is spare after KV.
      # SPEED (measured, batch 1, streaming, TTFT excluded): decode ~28.5 t/s
      # FLAT across thinking / /no_think / JSON output (bandwidth-bound dense
      # decode — mode changes nothing). Prefill scales with depth: ~6.3K t/s
      # @38K ctx, ~3.4K @139K, ~2.1K @259K (eager, quadratic attn). TTFT
      # ~0.09s on short prompts.
      SNAPSHOT_REPO="unsloth/Qwen3.8-27B-NVFP4"
      MODEL_ARGS=(
        --max-model-len 262144
        --max-num-batched-tokens 4096
        --max-num-seqs 1
        --gpu-memory-utilization 0.95
        --kv-cache-dtype fp8
        --enforce-eager
        --no-enable-prefix-caching
        --limit-mm-per-prompt '{"image":0,"video":0}'
        --enable-auto-tool-choice
        --tool-call-parser qwen3_xml
        --reasoning-parser qwen3
      )
      EXTRA_ENV+=(-e "PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True")
      ;;
    qwen38-fast)
      # PINNED to vLLM 0.32.0: 0.34.0 reserves more memory for itself and leaves too
      # little KV cache for 262144 (it crash-looped at KV planning) — the verified ctx
      # would not start (2026-11-23).
      VLLM_IMAGE="vllm/vllm-openai:v0.32.0"
      # sakamakismile/Qwen3.8-27B-MTP-NVFP4 (~20 GB). SPEED flavor of the
      # Qwen3.8 trio (see qwen38-27b for quality, qwen38-vision for vision).
      # llm-compressor NVFP4 with the model's native MTP draft head kept in
      # BF16 (it's in quantization_config.ignore — REQUIRED: if the head gets
      # treated as NVFP4 the draft silently degrades to 0% acceptance) →
      # vLLM speculative decoding via method "mtp". Standard W4A4 quant =
      # some quality loss vs the unsloth dynamic quant; that's the trade.
      # Same DeltaNet hybrid constraints as the family. Vision disabled.
      # compressed-tensors → auto-detected. REQUIRES vLLM >= 0.28.
      # ctx 262K (full native), VERIFIED on 0.28.0: KV pool 277,296 tokens
      # (1.06x) — the MTP head shares embed/lm_head with the target, so spec
      # decoding costs almost no VRAM and full ctx survives.
      # SPEED (measured): ~44.7 t/s decode with num_speculative_tokens 3
      # (accept ~45%; k=2 gave 41, plain decode on this family is ~28.5) —
      # 1.57x the quality flavor. Tool calls verified faithful under spec.
      # MEMORY BOUNDARIES (verified crashes 2026-08-31, then fixed):
      #   --max-num-batched-tokens MUST stay 4096 — 8192 (copied from
      #   gpt-oss's spec tuning) OOMed AFTER boot on the first ~8K prefill.
      #   util MUST stay 0.93 — 0.95 booted fine but OOMed on a ~95K-token
      #   prefill (MTP activation footprint grows with depth).
      # At 4096/0.93: KV pool 275,549 tokens (1.05x); prefills VERIFIED OK at
      # 6K, 95K and 200K prompt tokens with spec decode active, engine stable.
      # KNOWN ISSUE (observed 2026-09-05, vLLM 0.28.0): a request can LIVELOCK
      # the engine — /health stays 200 while the GPU burns 99%/460W for hours
      # at ~0 tokens/s, and with --max-num-seqs 1 everything queues behind it.
      # Suspected MTP spec-decode edge case. watchdog-vllm.sh detects this
      # (frozen /metrics token counters with running>0) and restarts.
      SNAPSHOT_REPO="sakamakismile/Qwen3.8-27B-MTP-NVFP4"
      MODEL_ARGS=(
        --max-model-len 262144
        --max-num-batched-tokens 4096
        --max-num-seqs 1
        --gpu-memory-utilization 0.93
        --kv-cache-dtype fp8
        --enforce-eager
        --no-enable-prefix-caching
        --limit-mm-per-prompt '{"image":0,"video":0}'
        --speculative-config '{"method":"mtp","num_speculative_tokens":3}'
        --enable-auto-tool-choice
        --tool-call-parser qwen3_xml
        --reasoning-parser qwen3
      )
      EXTRA_ENV+=(-e "PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True")
      ;;
    qwen38-vision)
      # PINNED to vLLM 0.32.0: 0.34.0 reserves more memory for itself and leaves the KV
      # cache short by 1.46 GiB (2.69 of 4.15 at 131072) — the verified ctx would not start (2026-11-23).
      VLLM_IMAGE="vllm/vllm-openai:v0.32.0"
      # Inferact/Qwen3.8-27B-NVFP4 (~25 GB — BF16 vision tower + MTP tensors
      # make it the heaviest Qwen3.8 quant). VISION flavor: native image +
      # video understanding left ON. ModelOpt NVFP4 → --quantization modelopt.
      # Image cap 2 / video off bounds the encoder profiling memory while
      # keeping two-image prompts usable. REQUIRES vLLM >= 0.28.
      # ctx 131072 IS THE VERIFIED CEILING (0.28.0): 25 GB weights + encoder
      # leave 3.64 GiB KV at util 0.95 (est. max 112,896); 0.96 → 123,872;
      # util 0.97 (the allocator's limit — do not exceed) just fits 131,072
      # with pool 134,085 tokens (1.02x). VERIFIED: two-color image described
      # exactly (colors + positions), coherent text, tool parser active.
      SNAPSHOT_REPO="Inferact/Qwen3.8-27B-NVFP4"
      MODEL_ARGS=(
        --quantization modelopt
        --max-model-len 131072
        --max-num-batched-tokens 4096
        --max-num-seqs 1
        --gpu-memory-utilization 0.97
        --kv-cache-dtype fp8
        --enforce-eager
        --no-enable-prefix-caching
        --limit-mm-per-prompt '{"image":2,"video":0}'
        --enable-auto-tool-choice
        --tool-call-parser qwen3_xml
        --reasoning-parser qwen3
      )
      EXTRA_ENV+=(-e "PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True")
      ;;
    qwen36-27b-unsloth)
      # PINNED to vLLM 0.32.0: 0.34.0 reserves more memory for itself and leaves the KV
      # cache short by 0.58 GiB (7.57 of 8.15 at 262144) — the verified ctx would not start (2026-11-23).
      VLLM_IMAGE="vllm/vllm-openai:v0.32.0"
      # unsloth/Qwen3.6-27B-NVFP4 (~23.4 GB). Unsloth "dynamic" NVFP4 of the
      # Qwen3.6-27B dense VL model — mixed-precision (keeps sensitive layers
      # above 4-bit for quality), so ~3.7 GB heavier than the sakamakismile
      # NVFP4. DeltaNet hybrid (only the full-attention layers grow KV).
      # Vision disabled via --limit-mm-per-prompt: text-only focus, skips the
      # encoder profiling, and frees memory for KV given the heavy weights.
      # compressed-tensors → auto-detected (omit --quantization).
      # REQUIRES vLLM >= 0.24: unsloth quantizes the lm_head (ships
      # lm_head.weight_scale); vLLM 0.22.1's Qwen3_5 loader rejects that
      # ("no parameter named lm_head.weight_scale"). Verified on 0.24.0.
      # ctx 262K (full native): KV pool ~274K at 1.05x. Decode ~25 t/s — NVFP4
      # dense trades speed for quality; the AWQ 27B is ~2x faster.
      SNAPSHOT_REPO="unsloth/Qwen3.6-27B-NVFP4"
      MODEL_ARGS=(
        --max-model-len 262144
        --max-num-batched-tokens 4096
        --max-num-seqs 1
        --gpu-memory-utilization 0.95
        --kv-cache-dtype fp8
        --enforce-eager
        --no-enable-prefix-caching
        --limit-mm-per-prompt '{"image":0,"video":0}'
        --enable-auto-tool-choice
        --tool-call-parser qwen3_xml
        --reasoning-parser qwen3
      )
      EXTRA_ENV+=(-e "PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True")
      ;;
    qwen36-fast)
      # unsloth/Qwen3.6-35B-A3B-NVFP4-Fast (~23.6 GB). Unsloth speed-tuned NVFP4
      # of the Qwen3.6-35B-A3B MoE (256 experts / 8 active) VL model, mixed-
      # precision. Same family as `qwen36` (RedHatAI) but ~1.4 GB lighter.
      # DeltaNet hybrid MoE. Vision disabled for text-only + memory.
      # compressed-tensors → auto-detected.
      # REQUIRES vLLM >= 0.24 (same quantized-lm_head reason as the 27B).
      # ctx 262K (full native): KV pool ~955K at 3.64x — DeltaNet MoE stores
      # almost no KV, so context is free. Decode ~27 t/s (mixed-precision
      # NVFP4). NOTE: thinks heavily — give tool loops a large max_tokens or the
      # reasoning eats the budget before the tool call is emitted.
      SNAPSHOT_REPO="unsloth/Qwen3.6-35B-A3B-NVFP4-Fast"
      MODEL_ARGS=(
        --max-model-len 262144
        --max-num-batched-tokens 4096
        --max-num-seqs 1
        --gpu-memory-utilization 0.95
        --kv-cache-dtype fp8
        --enforce-eager
        --no-enable-prefix-caching
        --limit-mm-per-prompt '{"image":0,"video":0}'
        --enable-auto-tool-choice
        --tool-call-parser qwen3_coder
        --reasoning-parser qwen3
      )
      EXTRA_ENV+=(-e "PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True")
      ;;
    nemotron3)
      # nvidia/Nemotron-3-Nano-Omni-30B-A3B-Reasoning-NVFP4 (~20.9 GB weights).
      # 31B / ~3B active hybrid Mamba2 + attention MoE, NVFP4 with FP8 block
      # scale. "Omni" adds multimodal input; "Reasoning" adds chain-of-thought
      # via the nemotron_v3 parser. Multimodal is disabled here for a text-only
      # focus (avoids encoder profiling OOM).
      # ctx 229K: 262K OOMs even with mm disabled (vLLM 0.22.1 overhead).
      # util 0.95 (not 0.97): the FlashInfer fp8_gemm AutoTuner needs ~132 MiB
      # temp buffers during init; at 0.97 only 89 MiB free → OOM.
      SNAPSHOT_REPO="nvidia/Nemotron-3-Nano-Omni-30B-A3B-Reasoning-NVFP4"
      MODEL_ARGS=(
        --quantization modelopt_fp4
        --max-model-len 229376
        --max-num-seqs 1
        --gpu-memory-utilization 0.95
        --kv-cache-dtype fp8
        --enforce-eager
        --no-enable-prefix-caching
        --limit-mm-per-prompt '{"image":0,"video":0,"audio":0}'
        --enable-auto-tool-choice
        --tool-call-parser qwen3_coder
        --reasoning-parser nemotron_v3
      )
      EXTRA_ENV+=(-e "PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True")
      ;;
    cascade2)
      # chankhavu/Nemotron-Cascade-2-30B-A3B-NVFP4 (~19 GB on disk). NVIDIA's
      # hybrid Mamba2 + attention MoE, 30B / 3B active. Strong reasoning +
      # perfect tool-use. Base benchmarks (BF16): LiveCodeBench v6 87.2,
      # SWE-V 50.2, GPQA-Diamond 76.1, AIME25 92.4.
      # Quant must be specified explicitly (modelopt_fp4, not auto-detected).
      # ctx 131K: Mamba state is fixed-size (no KV growth); only attention
      # layers grow KV. ~19 GB weights + 0.94 util leaves ~11 GB KV headroom.
      SNAPSHOT_REPO="chankhavu/Nemotron-Cascade-2-30B-A3B-NVFP4"
      MODEL_ARGS=(
        --quantization modelopt_fp4
        --max-model-len 131072
        --max-num-seqs 1
        --gpu-memory-utilization 0.94
        --kv-cache-dtype fp8
        --enforce-eager
        --no-enable-prefix-caching
        --enable-auto-tool-choice
        --tool-call-parser qwen3_coder
        --reasoning-parser nemotron_v3
      )
      EXTRA_ENV+=(-e "PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True")
      ;;
    gemma4)
      # cyankiwi/gemma-4-26B-A4B-it-AWQ-4bit (~15 GB weights). AWQ INT4 of
      # Gemma 4 26B/4B MoE. Multimodal disabled via image=1,audio=0 to suppress
      # the encoder profiling that OOMs the NVFP4 variant.
      # Chat template mounted from ./templates/gemma4-tool-template.jinja
      # (required for correct Gemma 4 pythonic tool-call formatting).
      # util 0.94: vLLM's CUDA-graph profiling + AWQ Marlin MoE kernel need
      # ~44 MiB intermediate buffers; 0.97 OOMs.
      SNAPSHOT_REPO="cyankiwi/gemma-4-26B-A4B-it-AWQ-4bit"
      MODEL_ARGS=(
        --max-model-len 262144
        --max-num-batched-tokens 4096
        --max-num-seqs 1
        --gpu-memory-utilization 0.94
        --kv-cache-dtype fp8
        --limit-mm-per-prompt '{"image":1,"audio":0}'
        --enable-auto-tool-choice
        --tool-call-parser gemma4
        # --reasoning-parser gemma4 DISABLED: vLLM bug — Gemma4's SentencePiece
        # tokenizer fails to unpickle during EngineCore IPC init. Re-enable when
        # fixed upstream.
        --chat-template /gemma4-tool-template.jinja
      )
      EXTRA_VOLS+=(-v "$SCRIPT_DIR/templates/gemma4-tool-template.jinja:/gemma4-tool-template.jinja")
      EXTRA_ENV+=(-e "PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True")
      ;;
    gemma4-vision)
      # PINNED to vLLM 0.32.0: 0.34.0 reserves more memory for itself and leaves the KV
      # cache short by 0.14 GiB (7.18 of 7.32 at 131072) — the verified ctx would not start (2026-11-23).
      VLLM_IMAGE="vllm/vllm-openai:v0.32.0"
      # necroyancer/gemma-4-31B-it-NVFP4-turbo-vision (~20.4 GB). NVFP4 (modelopt)
      # of Gemma 4 31B dense WITH the vision tower (Gemma4ForConditionalGeneration).
      # WHY THIS EXISTS: the earlier LilaRest text-only NVFP4 build (removed)
      # BROKE on vLLM >= 0.24 — its quantized lm_head hits gemma4.py's
      # tie_weights() which the modelopt quant method leaves NotImplemented.
      # necroyancer keeps the lm_head UNQUANTIZED (it's in the quant `ignore`
      # list), so tie_weights works → this is the 0.24+-compatible Gemma 4.
      # Reasoning parser is ENABLED and WORKS on 0.25.1 (the SentencePiece
      # unpickle bug that forced us to disable it on 0.22.1 is fixed). Vision is
      # left ON (no --limit-mm-per-prompt) — the encoder does NOT OOM here.
      # VERIFIED on the 5090 (vLLM 0.25.1): boots, coherent, faithful tool-calling,
      # ~69 t/s decode (thinking off). ctx 128K: KV pool ~179K tokens at 131072
      # (1.36x) — could push toward native 262144 with more util, vision keeps it
      # a bit tighter. SPEED is capped ~69 t/s (dense 31B): CUDA graphs are on;
      # FlashInfer attn is force-fallback'd to TRITON_ATTN (gemma4 sliding-window
      # + fp8 KV); and EAGLE3 spec decoding is IMPRACTICAL here — the RedHatAI
      # gemma-4-31B eagle3 draft is ~4.5 GB, which crushes KV to ~10K ctx on 32 GB
      # (vs gpt-oss's 0.3 GB head). No spec draft that fits leaves room for ctx.
      SNAPSHOT_REPO="necroyancer/gemma-4-31B-it-NVFP4-turbo-vision"
      MODEL_ARGS=(
        --quantization modelopt
        --max-model-len 131072
        --kv-cache-dtype fp8
        --enable-auto-tool-choice
        --tool-call-parser gemma4
        --reasoning-parser gemma4
        # prefix-caching, chunked-prefill, trust-remote-code come from COMMON_ARGS
      )
      EXTRA_ENV+=(-e "PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True")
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
# ships several mutually exclusive quants of the same model (Bonsai's F16 is
# 53.8 GB on its own), so resolve_snapshot's whole-repo download — right for
# vLLM, where every shard is needed — would pull ~60 GB to use 7.4 GB of it.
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
    BASALT_IMAGE="$BASALT_IMAGE" "$SCRIPT_DIR/build-basalt.sh" || {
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
# shows up in `ps` output or launch logs). The web UI always sets this to its
# API token so the model port is never open tokenless, wherever it binds; set
# VLLM_API_KEY in .env to gate manual launches too. /health and /metrics stay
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
