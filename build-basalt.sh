#!/usr/bin/env bash
# Build the Basalt image used by RUNTIME=basalt models (see run.sh).
#
# Why this exists: Basalt (github.com/jesdga95/basalt, MIT) is a Blackwell-only
# (sm_120) engine that runs .basalt packs — single files holding the weights,
# vision encoder, tokenizer, chat template and drafter. Some packs keep a
# release's NVFP4 experts bit for bit and spill cold experts to RAM for long
# contexts, which neither vLLM nor llama.cpp do. Upstream publishes release
# archives and a Dockerfile but no image, so we build one from that Dockerfile.
#
# Usage:
#   ./build-basalt.sh                     # the pinned release
#   BASALT_IMAGE=foo:bar ./build-basalt.sh
#   BASALT_REF=main ./build-basalt.sh     # track the branch tip instead (UNVERIFIED)
#
# The build needs no GPU (the engine compiles for sm_120 with no device present).
set -euo pipefail
SCRIPT_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)

IMAGE="${BASALT_IMAGE:-basalt:v0.7.2}"
BASALT_URL="${BASALT_URL:-https://github.com/jesdga95/basalt}"
# Pinned to the release the Basalt entries in run.sh were verified on (tag
# v0.7.2, 2026-12-09 — adds MXFP8 packs (qwen4-uncensored); 0.7.0 replaced
# --parallel with KV-pool slots capped by --max-running, and 0.7.2 made that
# cap default to 1, so every entry sets it). Moving it
# means rebuilding, re-running those entries' checks and updating the SHA and
# the image tag (run.sh's BASALT_IMAGE default follows the tag).
BASALT_REF="${BASALT_REF:-c696074aa19b348df8efcdf2ce5da31f3a61293e}"
WORK_DIR="${WORK_DIR:-$SCRIPT_DIR/.build/basalt}"

echo ">>> image     : $IMAGE"
echo ">>> source    : $BASALT_URL ($BASALT_REF)"

mkdir -p "$(dirname "$WORK_DIR")"
# init + fetch rather than `git clone --branch`, which rejects a commit SHA.
if [[ ! -d "$WORK_DIR/.git" ]]; then
  rm -rf "$WORK_DIR"
  git init -q "$WORK_DIR"
fi
git -C "$WORK_DIR" remote remove origin 2>/dev/null || true
git -C "$WORK_DIR" remote add origin "$BASALT_URL"
git -C "$WORK_DIR" fetch -q --depth 1 origin "$BASALT_REF"
git -C "$WORK_DIR" checkout -q FETCH_HEAD
echo ">>> commit    : $(git -C "$WORK_DIR" log -1 --format='%h %ad %s' --date=short)"

# Upstream's own Dockerfile: CUDA 13 devel stage builds bin/ + the server venv,
# the runtime stage carries them. Its ENTRYPOINT expects a config file under
# /data; run.sh overrides the entrypoint and passes flags instead.
docker build -t "$IMAGE" -f "$WORK_DIR/Dockerfile" "$WORK_DIR"

echo ">>> built $IMAGE"
docker images "$IMAGE" --format '>>> size      : {{.Size}}'
