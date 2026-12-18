#!/usr/bin/env bash
# Launch the vllm-node container: the worker-node agent that dials a master
# UI's /api/node/ws (outbound websocket, no published ports) and lets that UI
# start/stop/proxy models on THIS host. Same image and mounts as vllm-ui
# (docker socket + repo at its identical path, host uid + docker group), plus
# --gpus all so the agent can run nvidia-smi for the hello/status hardware data.
#
# Config (via .env or environment):
#   NODE_MASTER_URL    REQUIRED — the master UI, e.g. https://vllm.example.com
#   NODE_CLUSTER_KEY   REQUIRED — must equal CLUSTER_KEY in the master's .env
#   NODE_NAME          this node's name (default: short hostname, lowercased)
#
# Provision the host first (make preflight, make build-basalt): the agent's
# image has no git, so run.sh cannot build an engine image from inside it.
# Re-run after a git pull: the agent sends its model list only in `hello`.
set -euo pipefail
SCRIPT_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
cd "$SCRIPT_DIR"

# Same .env loader as run.sh: KEY=value lines, real environment wins.
if [[ -f "$SCRIPT_DIR/.env" ]]; then
  while IFS= read -r _line || [[ -n "$_line" ]]; do
    _line="${_line%$'\r'}"
    [[ "$_line" =~ ^[[:space:]]*(#|$) ]] && continue
    _line="${_line#export }"
    [[ "$_line" == *=* ]] || continue
    _key="${_line%%=*}"; _key="${_key//[[:space:]]/}"
    [[ "$_key" =~ ^[A-Za-z_][A-Za-z0-9_]*$ ]] || continue
    [[ -n "${!_key+x}" ]] && continue
    _val="${_line#*=}"
    _val="${_val%\"}"; _val="${_val#\"}"
    _val="${_val%\'}"; _val="${_val#\'}"
    export "$_key=$_val"
  done < "$SCRIPT_DIR/.env"
  unset _line _key _val
fi

for _v in NODE_MASTER_URL NODE_CLUSTER_KEY; do
  if [[ -z "${!_v:-}" ]]; then
    echo "run-node.sh: $_v is not set — refusing to start." >&2
    echo "  Set it in .env (see README 'Worker nodes') or: $_v=... ./run-node.sh" >&2
    exit 1
  fi
done
if [[ "$NODE_MASTER_URL" == http://* ]]; then
  echo "run-node.sh: WARNING: NODE_MASTER_URL is plain http:// — the cluster key and every" >&2
  echo "  prompt travel UNENCRYPTED. Use https:// unless this is a trusted VPN." >&2
fi
export NODE_NAME="${NODE_NAME:-$(hostname -s | tr '[:upper:]' '[:lower:]')}"

./preflight.sh --node

if [[ ! -S /var/run/docker.sock ]]; then
  echo "run-node.sh: /var/run/docker.sock not found — is Docker running?" >&2
  exit 1
fi
DOCKER_GID="$(stat -c %g /var/run/docker.sock)"

# ui/data holds the node's upstream key (state.json); create it as you, not root.
mkdir -p "$SCRIPT_DIR/ui/data"

echo ">>> building vllm-ui image..."
docker build -q -t vllm-ui "$SCRIPT_DIR/ui" >/dev/null

docker rm -f vllm-node >/dev/null 2>&1 || true

docker run -d \
  --name vllm-node \
  --network host \
  --restart unless-stopped \
  --gpus all \
  -e NVIDIA_DRIVER_CAPABILITIES=utility \
  --user "$(id -u):$(id -g)" \
  --group-add "$DOCKER_GID" \
  -v /var/run/docker.sock:/var/run/docker.sock \
  -v "$SCRIPT_DIR:$SCRIPT_DIR" \
  -w "$SCRIPT_DIR" \
  -e NODE_MASTER_URL \
  -e NODE_CLUSTER_KEY \
  -e NODE_NAME \
  vllm-ui python ui/node_agent.py >/dev/null

echo ">>> vllm-node started as '$NODE_NAME' -> $NODE_MASTER_URL"
echo ">>> logs / stop : ./logs-node.sh | ./stop-node.sh"
