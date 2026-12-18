#!/usr/bin/env bash
# Stop and remove the vllm-node agent (a model it started keeps running).
set -euo pipefail
if docker ps -a --format '{{.Names}}' | grep -qx vllm-node; then
  docker rm -f vllm-node >/dev/null
  echo "vllm-node stopped"
else
  echo "vllm-node is not running"
fi
