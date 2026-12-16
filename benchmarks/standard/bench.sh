#!/usr/bin/env bash
# Standard-benchmark driver: for each model key, boot it via run.sh on 127.0.0.1:8080
# (unauthenticated, no restart policy), run the Inspect tasks with thinking off, render
# the charts. See ../STANDARD.md.
#
#   benchmarks/standard/bench.sh gpt-oss qwen4-uncensored
#   TASKS=cybermetric,bfcl LIMIT=5 benchmarks/standard/bench.sh qwen4-uncensored-fast
#
# Env: TASKS (csv of cybermetric,bfcl,mmlu_pro,bigcodebench), LIMIT (samples per task),
# MAX_CONN (parallel requests, default 4), HOST_PORT.
set -euo pipefail
HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
REPO=$(cd "$HERE/../.." && pwd)
export HOST_IP=127.0.0.1 HOST_PORT="${HOST_PORT:-8080}" RESTART_POLICY=no
export BASE_URL="http://127.0.0.1:$HOST_PORT/v1"
mkdir -p "$HERE/results" "$HERE/charts"
for key in "$@"; do
  docker rm -f vllm >/dev/null 2>&1 || true
  "$REPO/run.sh" "$key" >/dev/null
  for _ in $(seq 1 600); do curl -sf -m3 "$BASE_URL/models" >/dev/null && break; sleep 3; done
  curl -sf -m3 "$BASE_URL/models" >/dev/null || { echo "$key: not up after 30 min" >&2; exit 1; }
  echo "=== $key $(date +%T)"
  (cd "$HERE" && uv run python run.py "$key")
done
docker rm -f vllm >/dev/null 2>&1 || true
docker run --rm --user "$(id -u):$(id -g)" -e HOME=/tmp -e MPLCONFIGDIR=/tmp --network none \
  -v "$HERE:/w" -w /w vllm-pysandbox python3 analyze.py results charts
