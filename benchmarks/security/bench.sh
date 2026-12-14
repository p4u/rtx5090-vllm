#!/usr/bin/env bash
# Security-review benchmark driver: for each model key, boot it via run.sh on
# 127.0.0.1:8080 (unauthenticated, no restart policy), run the review and patch
# suites RUNS times, then render the charts. See ../SECURITY.md.
#
#   benchmarks/security/bench.sh gpt-oss defender qwen4-uncensored
#   TIER=hard benchmarks/security/bench.sh ...      # the hard tier → results/hard-<key>-r<N>.jsonl
#
# Patch answers execute in the vllm-pysandbox image (make ui builds it). Results
# append to results/<key>-r<N>.jsonl.
set -euo pipefail
HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
REPO=$(cd "$HERE/../.." && pwd)
RUNS="${RUNS:-2}"
TIER="${TIER:-base}"                       # base | hard
PREFIX=$([ "$TIER" = hard ] && echo hard- || true)
export HOST_IP=127.0.0.1 HOST_PORT="${HOST_PORT:-8080}" RESTART_POLICY=no
mkdir -p "$HERE/results" "$HERE/charts"
(cd "$HERE" && python3 run.py --validate --tier all >/dev/null) || { echo "patch-task validation failed" >&2; exit 1; }
for key in "$@"; do
  docker rm -f vllm >/dev/null 2>&1 || true
  "$REPO/run.sh" "$key" >/dev/null
  for _ in $(seq 1 300); do curl -sf -m3 "http://127.0.0.1:$HOST_PORT/v1/models" >/dev/null && break; sleep 3; done
  for r in $(seq 1 "$RUNS"); do
    echo "=== $key run $r $(date +%T)"
    (cd "$HERE" && python3 run.py --url "http://127.0.0.1:$HOST_PORT" --model "$key" --suite all --tier "$TIER" \
                                  --out "results/$PREFIX$key-r$r.jsonl")
  done
done
docker rm -f vllm >/dev/null 2>&1 || true
docker run --rm --user "$(id -u):$(id -g)" -e HOME=/tmp -e MPLCONFIGDIR=/tmp --network none \
  -v "$HERE:/w" -w /w vllm-pysandbox python3 analyze.py results charts
