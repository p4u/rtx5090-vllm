#!/usr/bin/env bash
# Coding benchmark driver: for each model key, boot it via run.sh on
# 127.0.0.1:8080 (unauthenticated, no restart policy), run the base, hard and
# expert suites RUNS times each, then render the charts. See ../BENCHMARK.md.
#
#   benchmarks/coding/bench.sh qwen38-uncensored-basalt inkling2-mini qwen4-uncensored
#
# Answers execute in the vllm-pysandbox image (make ui builds it): no network,
# read-only rootfs, 1 GB / 2 CPUs. Results append to results/*.jsonl.
set -euo pipefail
HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
REPO=$(cd "$HERE/../.." && pwd)
RUNS="${RUNS:-2}"
export HOST_IP=127.0.0.1 HOST_PORT="${HOST_PORT:-8080}" RESTART_POLICY=no
mkdir -p "$HERE/results" "$HERE/charts"
(cd "$HERE" && python3 run.py --validate --suite all >/dev/null) || { echo "task validation failed" >&2; exit 1; }
for key in "$@"; do
  docker rm -f vllm >/dev/null 2>&1 || true
  "$REPO/run.sh" "$key" >/dev/null
  for _ in $(seq 1 300); do curl -sf -m3 "http://127.0.0.1:$HOST_PORT/v1/models" >/dev/null && break; sleep 3; done
  for suite in base hard expert; do
    for r in $(seq 1 "$RUNS"); do
      prefix=$([[ $suite == base ]] && echo "" || echo "$suite-")
      echo "=== $key $suite run $r $(date +%T)"
      (cd "$HERE" && python3 run.py --url "http://127.0.0.1:$HOST_PORT" --model "$key" --suite "$suite" \
                                    --out "results/$prefix$key-r$r.jsonl")
    done
  done
done
docker rm -f vllm >/dev/null 2>&1 || true
docker run --rm --user "$(id -u):$(id -g)" -e HOME=/tmp -e MPLCONFIGDIR=/tmp --network none \
  -v "$HERE:/w" -w /w vllm-pysandbox python3 analyze.py results charts
