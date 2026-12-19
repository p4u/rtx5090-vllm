# Makefile — one entry point for every repository command.
# All targets are thin wrappers around the scripts (the scripts stay the source
# of truth and remain directly runnable). `make` brings the whole stack up;
# `make help` lists everything.
#
# Variables:
#   MODEL=<key>     model for up/run/test-all/bench  (make up MODEL=qwen4-uncensored)
#   ARGS="..."      extra vllm serve args for run    (make run MODEL=gpt-oss ARGS="--max-model-len 65536")
#   PROMPT="..."    prompt for test-chat
#   REPO=user/repo  HuggingFace repo for download
#   GLOB="*.gguf"   restrict a download to matching files
#   RECIPE=<name>   pack recipe for build-basalt-pack (make build-basalt-pack RECIPE=defender)

.DEFAULT_GOAL := up
.PHONY: help up preflight update run list stop logs test-chat test-all bench \
        download download-all watchdog ui ui-stop ui-logs status validate \
        build-llamacpp build-basalt build-basalt-pack bench-speed bench-standard test-ui \
        node node-stop node-logs

# The repo root, from this Makefile's own path (make -f works from anywhere).
REPO_DIR := $(dir $(abspath $(lastword $(MAKEFILE_LIST))))

help: ## Show this help
	@echo "rtx5090-vllm — available targets:"
	@grep -hE '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) | \
	  awk 'BEGIN {FS = ":.*?## "} {printf "  \033[36m%-14s\033[0m %s\n", $$1, $$2}'
	@echo ""
	@echo "Variables: MODEL=<key>  ARGS=\"...\"  PROMPT=\"...\"  REPO=user/repo  GLOB=\"*.gguf\"  RECIPE=<name>"

# ─── everything at once ─────────────────────────────────────────────────────

up: ## ⭐ Default: bring the whole stack up — UI + a served model (MODEL=<key>)
	./up.sh

preflight: ## Check this host has everything needed (run by `up`; ARGS=--node on a worker)
	./preflight.sh $(ARGS)

# ─── serving ────────────────────────────────────────────────────────────────

update: ## Pull the latest vllm/vllm-openai image
	./update-vllm.sh

build-llamacpp: ## Build the llama.cpp fork image (RUNTIME=llamacpp entries; none in the lineup now)
	./build-llamacpp.sh

build-basalt: ## Build the Basalt engine image (RUNTIME=basalt models, e.g. inkling2-mini)
	./build-basalt.sh

build-basalt-pack: ## Build a .basalt pack locally (RECIPE=<name>; run.sh does it on a miss)
	./build-basalt-pack.sh $(RECIPE)

run: ## Boot a model (MODEL=<key>, else interactive picker; ARGS= extra vllm args)
	./run.sh $(MODEL) $(ARGS)

list: ## List model keys + descriptions
	./run.sh --list

stop: ## Stop and remove the vllm container
	./stop-vllm.sh

logs: ## Tail the vllm container logs
	./logs-vllm.sh

status: ## Show vllm + vllm-ui container status
	@docker ps -a --filter name=vllm --format 'table {{.Names}}\t{{.Status}}\t{{.Ports}}\t{{.Label "vllm.model-key"}}'

watchdog: ## One-shot hang recovery (schedule via cron/systemd, don't loop)
	./watchdog-vllm.sh

# ─── testing ────────────────────────────────────────────────────────────────

test-chat: ## One-shot chat completion against :8080 (PROMPT="...")
	./test-chat.sh $(if $(PROMPT),"$(PROMPT)")

test-all: ## Boot → health → completion → stop for every model (or MODEL=<key>)
	./test-all-models.sh $(MODEL)

bench: ## Context-ceiling sweep → bench-ctx-results.txt (or MODEL=<key>)
	./bench-ctx.sh $(MODEL)

bench-speed: ## Speed sweep: decode / ttft / 16K prefill / 4 at once → bench-speed-results.txt (or MODEL=<key>)
	./bench-speed.sh $(MODEL)

bench-standard: ## Standard Inspect benchmarks, thinking off (KEYS="k1 k2", TASKS=, LIMIT=) → benchmarks/STANDARD.md
	benchmarks/standard/bench.sh $(KEYS)

# A throwaway container: --network none and no docker socket, so no test can
# reach the model or the live UI; VLLM_UI_DATA_DIR keeps it off ui/data.
test-ui: ## UI unit tests in a throwaway vllm-ui container (needs the image: make ui)
	docker run --rm --network none -e UI_PASSWORD=test \
	  -e VLLM_UI_DATA_DIR=/tmp/vllm-ui-test -e PYTHONDONTWRITEBYTECODE=1 \
	  -v "$(REPO_DIR)ui:/ui:ro" -v "$(REPO_DIR)run.sh:/run.sh:ro" -v "$(REPO_DIR)domains.sh:/domains.sh:ro" \
	  -v "$(REPO_DIR)package.json:/package.json:ro" -v "$(REPO_DIR)pi:/pi:ro" -w /ui vllm-ui \
	  python3 -m unittest discover -s tests -v

validate: ## Validate pi.models.json syntax
	python3 -c "import json;json.load(open('pi.models.json'))" && echo "pi.models.json OK"

# ─── weights ────────────────────────────────────────────────────────────────

download: ## Download one model (REPO=user/repo, optional GLOB="*.gguf")
	@test -n "$(REPO)" || { echo "usage: make download REPO=user/repo [GLOB='*.gguf']"; exit 1; }
	./download-model.sh $(REPO) $(if $(GLOB),"$(GLOB)")

download-all: ## Download every model in DEFAULT_REPOS
	./download-model.sh --all

# ─── web UI ─────────────────────────────────────────────────────────────────

ui: ## Build + start the web UI / token-gated proxy (needs UI_PASSWORD in .env)
	./run-ui.sh

ui-stop: ## Stop the vllm-ui container
	./stop-ui.sh

ui-logs: ## Tail the vllm-ui container logs
	./logs-ui.sh

# ─── worker node ────────────────────────────────────────────────────────────

node: ## Start the worker-node agent (needs NODE_MASTER_URL + NODE_CLUSTER_KEY in .env)
	./run-node.sh

node-stop: ## Stop the vllm-node agent (its model keeps running)
	./stop-node.sh

node-logs: ## Tail the vllm-node container logs
	./logs-node.sh
