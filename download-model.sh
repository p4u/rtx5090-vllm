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
  # The Basalt entries are single pack files that run.sh fetches itself
  # (--all skips them): inkling2-mini fetches
  # Inkling-2-Mini-NVFP4-DQ8.basalt from jesdga/Inkling-2-Mini-Basalt, and
  # qwen4-uncensored-fast Qwen4-35B-A3B-Abliterated-NVFP4.basalt from
  # Shockem/Qwen4-35B-A3B-Abliterated-NVFP4-Basalt. qwen4-uncensored's pack
  # is published in two parts (KokoAdvice/...-MXFP8-Basalt): run.sh fetches
  # both, joins them into cache/basalt-packs/ and checks the sha256.
  # deepseek-uncensored fetches DeepSeek-V4.1-Flash-1214-OpenUncensored-UD-IQ2_XXS.basalt
  # (289 GiB) from jamessmhong/DeepSeek-V4.1-Flash-1214-OpenUncensored-Basalt, and
  # qwen38-flash-next Qwen3.8-FN-NVFP4-DQ6_K.basalt (122.6 GiB) from
  # jesdga/Qwen3.8-Flash-Next-Basalt; gemma4-uncensored
  # Gemma-4-26B-A4B-it-ultra-uncensored-heretic-NVFP4-F8.basalt (17.2 GiB) from
  # reah74/Gemma-4-26B-A4B-it-ultra-uncensored-heretic-Basalt.
  # qwen38-uncensored-basalt has no published pack: run.sh builds it with
  # build-basalt-pack.sh qwen38-rvn (fetches its sources itself); defender likewise
  # with the defender recipe (109 GB FP32 download + a ~12 min GPU quantization),
  # and muse-uncensored with the muse-uncensored recipe (19 GB download, ~1 min).
  "openai/gpt-oss-20b"                                     # gpt-oss
  "RedHatAI/gpt-oss-20b-speculator.eagle3"                 # gpt-oss EAGLE3 draft head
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
