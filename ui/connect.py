"""Connect section: pi models.json, agent prompt and the public node installer.
Pure builders; app.py supplies the served keys, token secret and origin."""

import json
import re
import shlex
from pathlib import Path

NODE_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,31}$")
KEY_PLACEHOLDER = "<paste an API token from the UI's Tokens tab>"


def origin_of(api_base: str) -> str:
    return api_base[: -len("/v1")] if api_base.endswith("/v1") else api_base


def served_models(pi_models: dict, keys: list[str]) -> list[dict]:
    """pi.models.json entries (its order) whose id is in keys."""
    want = set(keys)
    return [m for k, m in pi_models.items() if k in want]


def enrich_models(listing: dict, pi_models: dict, provider: dict) -> dict:
    """/v1/models with each known key's limits, in the field names clients read (vLLM's
    max_model_len, OpenRouter's context_length), and its pi model object for the pi extension."""
    for e in listing.get("data", []):
        m = pi_models.get(e.get("id")) if isinstance(e, dict) else None
        if m:
            ctx = m.get("contextWindow")
            e.update(name=m.get("name", m["id"]), context_window=ctx, context_length=ctx,
                     max_model_len=ctx, max_tokens=m.get("maxTokens"),
                     input_modalities=m.get("input", ["text"]), reasoning=bool(m.get("reasoning")),
                     pi=m)
    prov = {k: provider[k] for k in ("api", "compat") if k in provider}
    if prov:
        listing["pi_provider"] = prov
    return listing


def pi_document(provider: dict, models: list[dict], base: str, secret: str | None) -> dict:
    prov = {k: v for k, v in provider.items() if k != "models"}
    prov.update(baseUrl=base, models=models)
    if secret:
        prov["apiKey"] = secret
    return {"providers": {"vllm": prov}}


def agent_prompt(models: list[dict], base: str, secret: str | None) -> str:
    lines = [
        "Add this OpenAI-compatible LLM service to the harness or client you run in.",
        "",
        f"Base URL: {base}",
        f"API key: {secret or KEY_PLACEHOLDER}",
        "API: OpenAI Chat Completions with streaming and tool calls; reasoning and",
        "image input depend on the model (listed below).",
        "",
        "Models (the `model` field of every request must be exactly one of these ids;",
        "the engine rejects any other):",
    ]
    for m in models:
        lines.append(
            f"- {m['id']}: {m.get('name', m['id'])} | context {m.get('contextWindow')} tokens"
            f" | max output {m.get('maxTokens')} tokens"
            f" | reasoning: {'yes' if m.get('reasoning') else 'no'}"
            f" | image input: {'yes' if 'image' in m.get('input', []) else 'no'}")
    if not models:
        lines.append("- (no model is being served right now: ask the user to start one)")
    lines += [
        "",
        "Steps:",
        "1. Find where this harness keeps its provider and model configuration.",
        "2. Add a custom OpenAI-compatible provider with the base URL above.",
        "3. Register every model listed, with its context window and max output limits.",
        "4. Store the API key the way the harness stores secrets (env var, keychain or",
        "   its auth file). Never commit it or write it into a tracked file.",
        f'5. Verify: curl {base}/models -H "Authorization: Bearer <key>"',
        "   then send one short chat completion per model:",
        f"   curl {base}/chat/completions -H \"Authorization: Bearer <key>\" \\",
        "     -H 'Content-Type: application/json' \\",
        "     -d '{\"model\":\"<id>\",\"messages\":[{\"role\":\"user\",\"content\":\"hi\"}],\"max_tokens\":16}'",
        "6. Report back exactly what you changed (files, settings) and the verification results.",
    ]
    return "\n".join(lines) + "\n"


def origin_remote(repo_dir: Path) -> str | None:
    """https URL of the checkout's `origin` (read from .git/config: the UI image has no git)."""
    try:
        cfg = (repo_dir / ".git" / "config").read_text()
    except OSError:
        return None
    m = re.search(r'\[remote "origin"\][^\[]*?^\s*url\s*=\s*(\S+)', cfg, re.M | re.S)
    if not m:
        return None
    url = m.group(1)
    ssh = re.match(r"^(?:ssh://)?git@([^:/]+)[:/](.+)$", url)
    return f"https://{ssh.group(1)}/{ssh.group(2)}" if ssh else url


PI_CONFIG = "~/.pi/agent/rtx5090-vllm.json"


def pi_extension_command(repo_url: str, base: str, secret: str | None) -> str:
    """One paste: install the repo's pi package (pi/rtx5090-vllm.ts) and write its 0600 config."""
    cfg = json.dumps({"url": origin_of(base), "apiKey": secret or "PASTE-AN-API-TOKEN-FROM-THE-TOKENS-TAB"})
    return (f"pi install {shlex.quote(repo_url)} && mkdir -p ~/.pi/agent && "
            f"(umask 077; printf '%s\\n' {shlex.quote(cfg)} > {PI_CONFIG})")


def install_script(master: str, repo_url: str) -> str:
    # Quoted: the master URL can come from the request Host header.
    return _INSTALL.replace("@MASTER@", shlex.quote(master)).replace("@REPO@", shlex.quote(repo_url))


def node_command(origin: str, key: str, name: str | None) -> str:
    return (f"curl -fsSL {origin}/node/install.sh | NODE_CLUSTER_KEY={key} bash -s --"
            + (f" {name}" if name else ""))


_INSTALL = r'''#!/usr/bin/env bash
# Joins this GPU host to the master as a worker node.
# Usage: curl -fsSL @MASTER@/node/install.sh | NODE_CLUSTER_KEY=... bash -s -- [name]
set -euo pipefail

MASTER=@MASTER@
REPO=@REPO@
DIR="${NODE_DIR:-$HOME/rtx5090-vllm}"
NAME="${1:-$(hostname -s | tr '[:upper:]' '[:lower:]')}"

die() { echo "install: $*" >&2; exit 1; }

[[ -n "${NODE_CLUSTER_KEY:-}" ]] || die "NODE_CLUSTER_KEY is not set (copy the command from the master UI)"
[[ "$NAME" =~ ^[a-z0-9][a-z0-9-]{0,31}$ && "$NAME" != local ]] \
  || die "invalid node name '$NAME' (lowercase letters, digits, '-'; max 32; not 'local')"
for c in git curl make; do command -v "$c" >/dev/null || die "$c is not installed"; done
command -v nvidia-smi >/dev/null || die "nvidia-smi not found: install the NVIDIA driver first"
docker info >/dev/null 2>&1 || die "docker is not reachable as $USER (install it, or: sudo usermod -aG docker $USER and log in again)"

if [[ -d "$DIR/.git" ]]; then
  git -C "$DIR" pull --ff-only
else
  git clone "$REPO" "$DIR"
fi
cd "$DIR"

touch .env && chmod 600 .env
sed -i -E '/^(NODE_MASTER_URL|NODE_CLUSTER_KEY|NODE_NAME)=/d' .env
{
  echo "NODE_MASTER_URL=$MASTER"
  echo "NODE_CLUSTER_KEY=$NODE_CLUSTER_KEY"
  echo "NODE_NAME=$NAME"
} >> .env

if [[ -z "$(docker images -q "$(grep -oP '^BASALT_IMAGE="\$\{BASALT_IMAGE:-\K[^}]+' run.sh)")" ]]; then
  echo ">>> building the Basalt engine image (takes several minutes)"
  make build-basalt
fi

make node
echo ">>> node '$NAME' started. Check it with: make node-logs (in $DIR)"
echo ">>> it should appear in the master UI at $MASTER"
'''
