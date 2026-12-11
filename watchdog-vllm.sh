#!/usr/bin/env bash
# Restart the vLLM container if it hangs (alive but unresponsive).
#
# Docker's --restart policy only fires when the process EXITS. A vLLM server
# that deadlocks (CUDA hang, stuck request) stays "running" forever, so the
# HEALTHCHECK marks it `unhealthy` but nothing acts on it. This watchdog closes
# that gap: run it periodically (cron or a systemd timer) and it restarts the
# container the moment it's been unhealthy long enough.
#
# One-shot by design — schedule it, don't loop it. Examples:
#   crontab:   * * * * * /path/to/rtx5090-vllm/watchdog-vllm.sh >> /path/to/rtx5090-vllm/logs/watchdog.log 2>&1
#   systemd:   a vllm-watchdog.service (Type=oneshot) + vllm-watchdog.timer (OnUnitActiveSec=60s)
#
# It also detects LIVELOCKED inference (seen in the field 2026-09-05 on
# qwen38-fast, a since-removed vLLM entry: /health kept answering 200 while one request held the engine
# for 5+ hours at 99% GPU / 460W producing ~zero tokens — with
# --max-num-seqs 1 that blocks every other request, and the healthcheck
# never trips). Detection: requests are running but the prompt+generation
# token counters in /metrics have advanced less than STALL_MIN_TOKENS since
# a snapshot older than STALL_AFTER_S. Normal decode moves thousands of
# tokens per minute; the deepest legitimate prefill moves the prompt counter
# continuously — a frozen pair with running>0 means a wedged engine.
#
# Env:
#   CONTAINER_NAME    container to watch (default: vllm)
#   FAILS_BEFORE      consecutive unhealthy checks before restarting (default: 2)
#   METRICS_URL       override the /metrics endpoint (default: derived from
#                     the container's published port; https handled). Both
#                     engines are understood: vLLM's vllm:* counters and
#                     llama-server's llamacpp:* ones. The scrape authenticates
#                     with the container's own VLLM_API_KEY/LLAMA_API_KEY,
#                     which llama-server requires for /metrics.
#   STALL_AFTER_S     seconds of near-zero progress with running>0 before
#                     restarting (default: 600)
#   STALL_MIN_TOKENS  progress below this over the window counts as stalled
#                     (default: 60)
set -euo pipefail

SCRIPT_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
NAME="${CONTAINER_NAME:-vllm}"
FAILS_BEFORE="${FAILS_BEFORE:-2}"
STALL_AFTER_S="${STALL_AFTER_S:-600}"
STALL_MIN_TOKENS="${STALL_MIN_TOKENS:-60}"
STATE_FILE="${TMPDIR:-/tmp}/vllm-watchdog.$NAME.fails"
STALL_FILE="${TMPDIR:-/tmp}/vllm-watchdog.$NAME.stall"
ts() { date -Is; }

# Container state: running/exited/missing, plus health if present.
state=$(docker inspect "$NAME" --format '{{.State.Status}}' 2>/dev/null || echo "missing")
health=$(docker inspect "$NAME" --format '{{if .State.Health}}{{.State.Health.Status}}{{else}}none{{end}}' 2>/dev/null || echo "none")

if [[ "$state" == "missing" ]]; then
  # Never launched, or removed on purpose — nothing to heal. Don't recreate;
  # relaunching needs a model choice, which is ./run.sh's job.
  echo "$(ts) [watchdog] container '$NAME' missing — nothing to do"
  rm -f "$STATE_FILE"
  exit 0
fi

# If Docker's restart policy is doing its job (exited→restarting), let it. Only
# a hung *running* container needs us.
if [[ "$state" != "running" ]]; then
  echo "$(ts) [watchdog] '$NAME' state=$state (Docker restart policy handles exits) — leaving it"
  rm -f "$STATE_FILE"
  exit 0
fi

if [[ "$health" == "unhealthy" ]]; then
  fails=$(( $(cat "$STATE_FILE" 2>/dev/null || echo 0) + 1 ))
  echo "$fails" > "$STATE_FILE"
  echo "$(ts) [watchdog] '$NAME' unhealthy ($fails/$FAILS_BEFORE)"
  if (( fails >= FAILS_BEFORE )); then
    echo "$(ts) [watchdog] restarting hung '$NAME'"
    docker restart "$NAME" >/dev/null 2>&1 && echo "$(ts) [watchdog] restarted" || echo "$(ts) [watchdog] restart FAILED"
    rm -f "$STATE_FILE"
  fi
else
  # healthy / starting / none → reset the counter
  rm -f "$STATE_FILE" 2>/dev/null || true

  # ── livelock check (healthy but not making progress) ──
  if [[ -z "${METRICS_URL:-}" ]]; then
    hostport=$(docker inspect "$NAME" --format \
      '{{with index .HostConfig.PortBindings "8000/tcp"}}{{(index . 0).HostIp}}:{{(index . 0).HostPort}}{{end}}' 2>/dev/null || true)
    hostport="${hostport/0.0.0.0/127.0.0.1}"
    METRICS_URL="http://${hostport:-127.0.0.1:8080}/metrics"
  fi
  # vLLM leaves /metrics unauthenticated, but llama-server puts it behind the
  # same --api-key as /v1 — without this header the scrape 401s and every
  # livelock looks like an idle server (running=0 → "ok"), which is exactly the
  # blind spot this check exists to close. Read the key from the container's
  # own Env, like the UI proxy does, so token renewal can't desync it.
  api_key=$(docker inspect "$NAME" --format \
    '{{range .Config.Env}}{{println .}}{{end}}' 2>/dev/null \
    | sed -n 's/^\(VLLM_API_KEY\|LLAMA_API_KEY\|BASALT_API_KEY\)=//p' | head -n1)
  # The header goes in on stdin (`-H @-`), never argv: run.sh passes this key to
  # the container as env precisely to keep it out of `ps`, and a curl command
  # line is world-readable there for as long as the scrape runs.
  scrape() {
    if [[ -n "$api_key" ]]; then
      printf 'Authorization: Bearer %s\n' "$api_key" | curl -sfk --max-time 5 -H @- "$1"
    else
      curl -sfk --max-time 5 "$1"
    fi
  }
  metrics=$(scrape "$METRICS_URL" 2>/dev/null \
            || scrape "${METRICS_URL/http:/https:}" 2>/dev/null || true)
  # Two metric namespaces, one meaning: vLLM exports vllm:*, llama-server
  # (RUNTIME=llamacpp models) exports llamacpp:* with different spellings for
  # the same three counters.
  running=$(printf '%s' "$metrics" | awk \
    '/^vllm:num_requests_running|^llamacpp:requests_processing/{s+=$2} END{printf "%d", s}')
  # llamacpp:n_decode_total is in the sum because llama-server's prompt counter
  # only moves when a prompt read FINISHES: a 430K-token read takes ~11 min,
  # and without a counter that climbs during it (one decode call per batch,
  # ~1/s) the watchdog restarted a healthy server mid-read (seen 2026-11-23).
  tokens=$(printf '%s' "$metrics" | awk \
    '/^vllm:prompt_tokens_total|^vllm:generation_tokens_total|^llamacpp:prompt_tokens_total|^llamacpp:tokens_predicted_total|^llamacpp:n_decode_total/{s+=$2} END{printf "%d", s}')
  # Basalt (RUNTIME=basalt) answers /metrics with JSON, not Prometheus text.
  # Its totals only move when a request ends and a prompt read exposes no
  # progress counter (a 1M-token read takes ~11 min, past STALL_AFTER_S), so a
  # read reports running=0 — the stall snapshot resets and no read is ever
  # killed — and a stall is caught while generating, where live.generated must
  # keep climbing. (Adding a clock term instead made progress jump negative when
  # a read turned into generation; it restarted a healthy server, 2026-11-23.)
  if [[ "$metrics" == "{"* ]]; then
    read -r running tokens < <(printf '%s' "$metrics" | python3 -c '
import json, sys
try:
    m = json.load(sys.stdin)
except ValueError:
    print(0, 0); sys.exit()
live, tot = m.get("live") or {}, m.get("totals") or {}
state = live.get("state")
n = int(tot.get("prompt") or 0) + int(tot.get("written") or 0) + int(live.get("generated") or 0)
print(1 if state == "generating" else 0, n)' 2>/dev/null || echo "0 0")
  fi
  if [[ -z "$metrics" || "$running" -eq 0 ]]; then
    rm -f "$STALL_FILE"
    echo "$(ts) [watchdog] '$NAME' health=$health running=${running:-?} — ok"
    exit 0
  fi
  now=$(date +%s)
  # The snapshot is only comparable within one container lifetime: counters
  # restart from zero on every (re)start, so a snapshot left by an earlier
  # container made progress negative and a healthy server got "LIVELOCKED"
  # (seen 2026-11-23). Tag it with StartedAt and start over when it differs or
  # the counters went backwards.
  started=$(docker inspect "$NAME" --format '{{.State.StartedAt}}' 2>/dev/null || echo "?")
  snap_started=""
  [[ -f "$STALL_FILE" ]] && read -r _ _ snap_started < "$STALL_FILE" 2>/dev/null || true
  if [[ -f "$STALL_FILE" && "$snap_started" != "$started" ]]; then rm -f "$STALL_FILE"; fi
  if [[ -f "$STALL_FILE" ]]; then
    read -r snap_time snap_tokens _ < "$STALL_FILE" || { snap_time=$now; snap_tokens=$tokens; }
    progress=$(( tokens - snap_tokens ))
    age=$(( now - snap_time ))
    if (( progress < 0 )); then
      echo "$now $tokens $started" > "$STALL_FILE"
      echo "$(ts) [watchdog] '$NAME' counters went backwards — new snapshot"
    elif (( progress >= STALL_MIN_TOKENS )); then
      echo "$now $tokens $started" > "$STALL_FILE"   # progressing — new snapshot
      echo "$(ts) [watchdog] '$NAME' ok (running=$running, +$progress tokens in ${age}s)"
    elif (( age >= STALL_AFTER_S )); then
      echo "$(ts) [watchdog] '$NAME' LIVELOCKED: running=$running but only +$progress tokens in ${age}s — restarting"
      docker restart "$NAME" >/dev/null 2>&1 && echo "$(ts) [watchdog] restarted" || echo "$(ts) [watchdog] restart FAILED"
      rm -f "$STALL_FILE"
    else
      echo "$(ts) [watchdog] '$NAME' low progress (+$progress tokens in ${age}s/${STALL_AFTER_S}s) — watching"
    fi
  else
    echo "$now $tokens $started" > "$STALL_FILE"
    echo "$(ts) [watchdog] '$NAME' running=$running — snapshot taken"
  fi
fi
exit 0
