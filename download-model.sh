#!/usr/bin/env bash
# Download a HuggingFace repo into the vLLM cache directory so the container
# can load it offline.
#
# Usage:
#   ./download-model.sh <user/repo>              # all files
#   ./download-model.sh <user/repo> <glob>       # matching files only
#   ./download-model.sh --all                    # download every model in run.sh
#
# Tips:
#   - The `hf` CLI is preferred (pip install huggingface_hub[hf_xet]); a
#     Docker fallback is used if it isn't on PATH.
#   - Export HF_TOKEN=hf_... to avoid unauthenticated rate limits.

set -euo pipefail
SCRIPT_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
CACHE_DIR="$SCRIPT_DIR/cache"
mkdir -p "$CACHE_DIR"

# Every repo referenced by run.sh, keyed by its run.sh model name.
# Keep this list in sync with the SNAPSHOT_REPO values in run.sh.
DEFAULT_REPOS=(
  # bonsai2 runs on the llama.cpp fork, not vLLM, and its repo holds several
  # mutually exclusive quants (F16 is 53.8 GB) — pull only the two files run.sh
  # uses. --all therefore skips it; see the bonsai2 block in run.sh.
  # "prism-ml/Ternary-Bonsai-2-27B-gguf"                   # bonsai2 — see note above:
  #   ./download-model.sh prism-ml/Ternary-Bonsai-2-27B-gguf "*PQ2_0.gguf"
  #   ./download-model.sh prism-ml/Ternary-Bonsai-2-27B-gguf "*mmproj-Q8_0.gguf"
  # qwen38-uncensored likewise (that repo holds ~1.6 TB of quants) — run.sh
  # fetches just RVN-Q5_K_M-multilingual-mtp.gguf + mmproj-Qwen3.8-27B-Q8_0.gguf.
  # Same for qwen38-fable (DavidAU repo): one Q4_K_M MTP GGUF + mmproj-F16.gguf.
  # inkling2-mini (RUNTIME=basalt) is one file too: run.sh fetches
  # Inkling-2-Mini-NVFP4-DQ8.basalt from jesdga/Inkling-2-Mini-Basalt, and
  # qwen4-uncensored-fast Qwen4-35B-A3B-Abliterated-NVFP4.basalt from
  # Shockem/Qwen4-35B-A3B-Abliterated-NVFP4-Basalt. qwen4-uncensored's pack
  # is published in two parts (KokoAdvice/...-MXFP8-Basalt): run.sh fetches
  # both, joins them into cache/basalt-packs/ and checks the sha256.
  # qwen38-uncensored-basalt has no published pack: run.sh builds it with
  # build-basalt-pack.sh qwen38-rvn (fetches its sources itself).
  "unsloth/Qwen3.8-27B-NVFP4"                              # qwen38-27b (quality flavor)
  "sakamakismile/Qwen3.8-27B-MTP-NVFP4"                    # qwen38-fast (speed flavor)
  "Inferact/Qwen3.8-27B-NVFP4"                             # qwen38-vision (vision flavor)
  "cyankiwi/Qwen3.6-27B-AWQ-INT4"                          # qwen36-27b-awq  (preferred 27B)
  "sakamakismile/Qwen3.6-27B-NVFP4"                        # qwen36-27b-nvfp4
  "unsloth/Qwen3.6-27B-NVFP4"                              # qwen36-27b-unsloth
  "unsloth/Qwen3.6-35B-A3B-NVFP4-Fast"                     # qwen36-fast
  "chankhavu/Nemotron-Cascade-2-30B-A3B-NVFP4"             # cascade2
  "RedHatAI/Qwen3.6-35B-A3B-NVFP4"                         # qwen36
  "cyankiwi/Qwen3-Coder-30B-A3B-Instruct-AWQ-4bit"        # qwen3-coder
  "cyankiwi/gemma-4-26B-A4B-it-AWQ-4bit"                  # gemma4
  "necroyancer/gemma-4-31B-it-NVFP4-turbo-vision"          # gemma4-vision
  "openai/gpt-oss-20b"                                     # gpt-oss
  "RedHatAI/gpt-oss-20b-speculator.eagle3"                 # gpt-oss EAGLE3 draft head
  "nvidia/Nemotron-3-Nano-Omni-30B-A3B-Reasoning-NVFP4"   # nemotron3
)

download_one() {
    local repo="$1"
    local pattern="${2:-}"
    echo ">>> downloading $repo${pattern:+ (glob: $pattern)}"

    if command -v hf &>/dev/null; then
        if [[ -n "$pattern" ]]; then
            hf download "$repo" --include "$pattern" --cache-dir "$CACHE_DIR"
        elif [[ "$repo" == "openai/gpt-oss-20b" ]]; then
            # Skip the metal/ and original/ duplicates (~27 GB extra).
            hf download "$repo" --exclude "metal/*" --exclude "original/*" --cache-dir "$CACHE_DIR"
        else
            hf download "$repo" --cache-dir "$CACHE_DIR"
        fi
    else
        echo ">>> hf CLI not found, using docker method..."
        # repo/pattern go in as env, not spliced into the script: an unquoted
        # glob like "*PQ2_0.gguf" would otherwise be expanded by the inner shell.
        # The container runs as root, so hand the files back to the caller —
        # root-owned blobs would break a later hf-CLI download into the same repo.
        docker run --rm -v "$CACHE_DIR:/cache" \
            -e "HF_HOME=/cache" \
            -e "REPO=$repo" -e "PATTERN=$pattern" -e "OWNER=$(id -u):$(id -g)" \
            ${HF_TOKEN:+-e "HF_TOKEN=$HF_TOKEN"} \
            python:3.12-slim bash -c '
                pip install -q "huggingface-hub[hf_xet]" &&
                hf download "$REPO" ${PATTERN:+--include "$PATTERN"} --cache-dir /cache
                rc=$?
                find /cache -user 0 -exec chown -h "$OWNER" {} + 2>/dev/null
                exit $rc
            '
    fi
}

if [[ "${1:-}" == "--all" ]]; then
    for repo in "${DEFAULT_REPOS[@]}"; do
        download_one "$repo"
    done
    echo ">>> all downloads complete"
    exit 0
fi

if [[ -z "${1:-}" ]]; then
    echo "usage: $0 <user/repo> [include-glob]" >&2
    echo "       $0 --all    # download every model configured in run.sh" >&2
    exit 1
fi

download_one "$1" "${2:-}"
