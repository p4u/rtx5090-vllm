#!/usr/bin/env bash
# Speed benchmark: boot each model, measure it, stop. One row per model in
# bench-speed-results.txt (and the table on stdout) — the numbers behind the
# README's speed column.
#
# Usage:
#   ./bench-speed.sh                 # every model in test-all-models.sh's list
#   ./bench-speed.sh <key> ...       # just these
#
# What is measured (single 32 GB card, whatever engine run.sh picks per key):
#   decode   tokens/s of one streamed answer (~1K tokens of prose, thinking off
#            where the template allows), counted from the first token, so the
#            prompt read is excluded; drafting/MTP on as each model ships
#   ttft     seconds to the first token of that answer (short prompt)
#   prefill  prompt tokens/s reading a fresh ~16K-token prompt (max_tokens 1;
#            random words, so no prefix cache can help)
#   agg4     total tokens/s with 4 such answers at once — what several agents
#            sharing the server see together (a 1-slot model serves them in turn)
#
# Env: TIMEOUT (boot wait, default 900), HOST_IP/HOST_PORT (default
# 127.0.0.1:8080, unauthenticated like test-all-models.sh), OUT (results file).
set -euo pipefail
SCRIPT_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
cd "$SCRIPT_DIR"

export HOST_IP="${HOST_IP:-127.0.0.1}"
export HOST_PORT="${HOST_PORT:-8080}"
ENDPOINT="http://${HOST_IP}:${HOST_PORT}/v1"
TIMEOUT="${TIMEOUT:-900}"
OUT="${OUT:-$SCRIPT_DIR/bench-speed-results.txt}"

# Same lineup as test-all-models.sh (one list to maintain).
mapfile -t ALL_MODELS < <(sed -n '/^ALL_MODELS=(/,/^)/p' test-all-models.sh | sed '1d;$d' | awk '{print $1}' | grep -v '^#' | grep .)
MODELS=("${@:-${ALL_MODELS[@]}}")

wait_ready() {
  local deadline=$(( $(date +%s) + TIMEOUT ))
  until curl -sf --max-time 5 "$ENDPOINT/models" >/dev/null 2>&1; do
    (( $(date +%s) > deadline )) && return 1
    if [[ "$(docker inspect -f '{{.State.Status}}' vllm 2>/dev/null)" != "running" ]]; then return 1; fi
    sleep 3
  done
}

stop_server() { bash ./stop-vllm.sh >/dev/null 2>&1 || true; sleep 3; }

measure() {   # $1 = model key → prints "decode ttft prefill agg4"
  python3 - "$ENDPOINT" "$1" <<'PY'
import json, random, sys, time, urllib.request, concurrent.futures as cf
URL, MODEL = sys.argv[1], sys.argv[2]
NOTHINK = {"enable_thinking": False}

def stream(prompt, max_tokens):
    body = {"model": MODEL, "messages": [{"role": "user", "content": prompt}], "max_tokens": max_tokens,
            "temperature": 0.7, "stream": True, "stream_options": {"include_usage": True},
            "chat_template_kwargs": NOTHINK}
    req = urllib.request.Request(URL + "/chat/completions", json.dumps(body).encode(),
                                 {"Content-Type": "application/json"})
    t0 = time.time(); first = None; chunks = 0; usage = None
    with urllib.request.urlopen(req, timeout=1800) as r:
        for raw in r:
            line = raw.decode("utf-8", "replace").strip()
            if not line.startswith("data:") or line == "data: [DONE]":
                continue
            d = json.loads(line[5:])
            if d.get("usage"):
                usage = d["usage"]
            for c in d.get("choices", []):
                delta = c.get("delta", {})
                if delta.get("content") or delta.get("reasoning_content") or delta.get("reasoning"):
                    chunks += 1
                    if first is None:
                        first = time.time()
    end = time.time()
    n = (usage or {}).get("completion_tokens") or chunks
    return t0, first or end, end, n, (usage or {}).get("prompt_tokens")

topics = ["the history of the bicycle", "how volcanoes form", "the life of honeybees", "the printing press"]
def answer(i):
    return stream(f"Write about 700 words on {topics[i % 4]}.", 1024)

stream("Say hi.", 8)                              # warm-up (graphs, caches)
t0, first, end, n, _ = answer(0)
decode = (n - 1) / max(end - first, 1e-6); ttft = first - t0

random.seed(time.time())
words = "river stone cloud lamp garden window paper silver orange forest table bridge".split()
prompt = " ".join(random.choice(words) for _ in range(12500)) + "\nSay ok."
t0, first, end, n, ptok = stream(prompt, 1)
prefill = (ptok or 16000) / max(first - t0, 1e-6)

t0 = time.time()
with cf.ThreadPoolExecutor(4) as ex:
    res = list(ex.map(answer, range(4)))
agg4 = sum(r[3] for r in res) / (time.time() - t0)
print(f"{decode:.0f} {ttft:.2f} {prefill:.0f} {agg4:.0f}")
PY
}

{
  echo "# bench-speed $(date '+%Y-%m-%d %H:%M')  vllm=$(docker run --rm --entrypoint python3 vllm/vllm-openai:latest -c 'import vllm;print(vllm.__version__)' 2>/dev/null || echo ?)"
  printf '%-20s %8s %7s %9s %7s\n' key decode ttft prefill16k agg4
} | tee "$OUT"

for model in "${MODELS[@]}"; do
  echo "── $model" >&2
  if ! bash ./run.sh "$model" >/dev/null 2>&1 || ! wait_ready; then
    printf '%-20s %s\n' "$model" "FAILED TO START" | tee -a "$OUT"
    docker logs --tail 15 vllm 2>&1 | sed 's/^/    /' >&2 || true
    stop_server; continue
  fi
  if row=$(measure "$model" 2>/tmp/bench-speed.err); then
    read -r decode ttft prefill agg4 <<<"$row"
    printf '%-20s %8s %7s %9s %7s\n' "$model" "$decode" "$ttft" "$prefill" "$agg4" | tee -a "$OUT"
  else
    printf '%-20s %s\n' "$model" "BENCH ERROR: $(tail -1 /tmp/bench-speed.err | cut -c1-100)" | tee -a "$OUT"
  fi
  stop_server
done
