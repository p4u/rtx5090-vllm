#!/usr/bin/env bash
# Build a .basalt pack locally from published checkpoints, for RUNTIME=basalt
# entries whose pack nobody publishes (run.sh calls this on a miss, the way it
# calls download-model.sh for weights).
#
# Usage:
#   ./build-basalt-pack.sh <recipe>     # writes cache/basalt-packs/<file>
#   ./build-basalt-pack.sh --list
#
# Each recipe pins its sources by repo + revision; the conversion runs Basalt's
# own tools/convert/convert.py inside the Basalt image (CPU only, no GPU).
set -euo pipefail
SCRIPT_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
cd "$SCRIPT_DIR"
BASALT_IMAGE="${BASALT_IMAGE:-basalt:v0.7.2}"
PACK_DIR="$SCRIPT_DIR/cache/basalt-packs"

# recipe | output file | checkpoint repo@rev | drafter repo@rev | pack name | MTP donor repo@rev (optional) | files to leave out (optional)
RECIPES=(
  # 0bserverx's RVN abliteration of Qwen3.8-27B (served as qwen38-uncensored-basalt),
  # as Dirys' GPTQ-calibrated compressed-tensors NVFP4A16, plus z-lab's DFlash 2
  # block drafter (the revision Basalt's own Qwen3.8-27B pack uses). Dirys
  # rebuilt the checkpoint from RVN's GGUF, which drops Qwen3.8's MTP layer —
  # and Basalt's qwen35 converter requires it — so its 15 mtp.* tensors are
  # grafted from the stock BF16 release: RVN's ablation edited main-model
  # layers only and never touched the draft head (0bserverx's own -mtp GGUFs
  # embed the official head), so the stock one is the one RVN was built with.
  "qwen38-rvn|Qwen3.8-27B-RVN-NVFP4.basalt|Dirys/Qwen3.8-27B-Heretic-RVN-NVFP4A16@7a4cfbd4a9b6505b5b0096d15be508d64dc1d106|z-lab/Qwen3.8-27B-DFlash2@50307d4c|Qwen3.8-27B RVN Heretic NVFP4|Qwen/Qwen3.8-27B@37561816e66b5b9153b1b64c10968c18c1e6f4a0"
  # BLACKBOX AI's Defender-1.0-27B (Qwen3.8-27B SFT+DPO for security agents), published only as FP32
  # (109 GB) with no MTP layer: `gptq:` quantizes it here to NVFP4A16 (quantize-nvfp4.py, ~12 min on
  # the 5090), then the stock MTP head is grafted as for qwen38-rvn (its SFT/DPO never trained one).
  # Bzzimmy's abliteration of Meta's Muse Glimmer 1.5 30B, edited inside Meta's QAD NVFP4 release
  # (104 o_proj/down_proj tensors; the rest byte-identical), plus Meta's own NVFP4 DFlash 2 drafter.
  # The repo also ships the edit's vectors for inspection; the converter rejects a stray safetensors file.
  "muse-uncensored|Muse-Glimmer-1.5-30B-Uncensored-NVFP4.basalt|Bzzimmy/Muse-Glimmer-1.5-30B-NVFP4-Uncensored@68330ef0ef16e86511b56b780a9f02885960f5d3|meta-models/Muse-Glimmer-1.5-30B-NVFP4-assistant@29586efd3008f8df8f0c6fd573ec283e3cd85e43|Muse Glimmer 1.5 30B Uncensored NVFP4||abliteration_edit_nvfp4.safetensors"
  "defender|Defender-1.0-27B-NVFP4.basalt|gptq:blackboxai-org/defender-1.0-27b@81e1ca4dd7e56b66b31098eeb060af249778969d|z-lab/Qwen3.8-27B-DFlash2@50307d4c|Defender-1.0-27B NVFP4|Qwen/Qwen3.8-27B@37561816e66b5b9153b1b64c10968c18c1e6f4a0"
)
LLMC_IMAGE="${LLMC_IMAGE:-llmc:0.15.0}"

if [[ "${1:-}" == "--list" || -z "${1:-}" ]]; then
  printf '%s\n' "${RECIPES[@]}" | cut -d'|' -f1,2
  [[ -n "${1:-}" ]] && exit 0 || { echo "usage: $0 <recipe>" >&2; exit 1; }
fi

line=$(printf '%s\n' "${RECIPES[@]}" | grep "^$1|" || true)
[[ -n "$line" ]] || { echo "build-basalt-pack.sh: unknown recipe '$1' (see --list)" >&2; exit 1; }
IFS='|' read -r _ out ckpt drafter name mtp_donor skip <<<"$line"

# Fetch one repo at a pinned revision into the HF cache; print its snapshot dir.
fetch() {
  local repo="${1%@*}" rev="${1#*@}"
  if command -v hf >/dev/null 2>&1; then
    hf download "$repo" --revision "$rev" --cache-dir "$SCRIPT_DIR/cache" >/dev/null
  else
    ./download-model.sh "$repo" >/dev/null   # docker fallback (latest revision)
  fi
  ls -1dt "$SCRIPT_DIR/cache/models--${repo//\//--}/snapshots/"*/ | head -n1
}

echo ">>> recipe    : $1 → $out"
ckpt_dir=$(fetch "${ckpt#gptq:}"); echo ">>> checkpoint: $ckpt_dir"
# gptq: the source is full precision; quantize it once into cache/quant/<recipe>/ (GPU, llm-compressor).
if [[ "$ckpt" == gptq:* ]]; then
  qdir="$SCRIPT_DIR/cache/quant/$1"
  if [[ ! -f "$qdir/model.safetensors.index.json" ]]; then
    docker image inspect "$LLMC_IMAGE" >/dev/null 2>&1 || printf 'FROM vllm/vllm-openai:latest\nRUN pip install --no-cache-dir llmcompressor==%s\n' \
      "${LLMC_IMAGE##*:}" | docker build -t "$LLMC_IMAGE" -
    rm -rf "$qdir"; mkdir -p "$SCRIPT_DIR/cache/hf-datasets"
    echo ">>> quantize  : NVFP4A16 GPTQ → $qdir"
    docker run --rm --gpus all --ipc host --user "$(id -u):$(id -g)" -e HOME=/tmp -e HF_HOME=/cache/hf-datasets \
      -v "$SCRIPT_DIR/cache:/cache" -v "$SCRIPT_DIR/quantize-nvfp4.py:/quantize-nvfp4.py:ro" \
      --entrypoint python3 "$LLMC_IMAGE" /quantize-nvfp4.py "/cache/${ckpt_dir#$SCRIPT_DIR/cache/}" "/cache/quant/$1"
  fi
  ckpt_dir="$qdir/"
fi
draft_dir=$(fetch "$drafter"); echo ">>> drafter   : $draft_dir"
mkdir -p "$PACK_DIR"

# MTP graft: range-read only the donor's mtp.* tensors (safetensors headers
# give each tensor's byte range — no 55 GB download), write them as one extra
# shard (named like one: the converter only reads model-NNNNN-of-NNNNN files
# as language-model shards), and convert from an overlay dir of symlinks + that shard + a merged
# index, so the cached checkpoint itself is never modified.
# Leave out: convert from an overlay of symlinks without those files (the cache stays untouched).
if [[ -n "${skip:-}" ]]; then
  overlay="$SCRIPT_DIR/cache/basalt-src/$1"
  rm -rf "$overlay"; mkdir -p "$overlay"
  for f in "$ckpt_dir"*; do
    [[ " $skip " == *" $(basename "$f") "* ]] || ln -s "../../${f#$SCRIPT_DIR/cache/}" "$overlay/$(basename "$f")"
  done
  ckpt_dir="$overlay/"
fi

if [[ -n "${mtp_donor:-}" ]]; then
  overlay="$SCRIPT_DIR/cache/basalt-src/$1"
  if [[ ! -f "$overlay/model-00006-of-00006.safetensors" ]]; then
    echo ">>> mtp graft : ${mtp_donor%@*} @ ${mtp_donor#*@}"
    rm -rf "$overlay"; mkdir -p "$overlay"
    # relative links: the cache is mounted at another path inside the converter
    for f in "$ckpt_dir"*; do ln -s "../../${f#$SCRIPT_DIR/cache/}" "$overlay/$(basename "$f")"; done
    rm "$overlay/model.safetensors.index.json"
    python3 - "${mtp_donor%@*}" "${mtp_donor#*@}" "$ckpt_dir" "$overlay" <<'PY'
import json, struct, sys, urllib.request
repo, rev, src, out = sys.argv[1:5]
base = f"https://huggingface.co/{repo}/resolve/{rev}/"
def get(url, rng=None):
    req = urllib.request.Request(url, headers={"Range": f"bytes={rng[0]}-{rng[1]}"} if rng else {})
    with urllib.request.urlopen(req, timeout=120) as r:
        if rng and r.status != 206:
            sys.exit(f"mtp graft: {url} ignored the Range request (HTTP {r.status})")
        return r.read()
wmap = json.loads(get(base + "model.safetensors.index.json"))["weight_map"]
names = sorted(k for k in wmap if k.startswith("mtp."))
if not names:
    sys.exit("mtp graft: the donor has no mtp.* tensors")
tensors = {}
for shard in sorted({wmap[n] for n in names}):
    hlen = struct.unpack("<Q", get(base + shard, (0, 7)))[0]
    head = json.loads(get(base + shard, (8, 8 + hlen - 1)))
    for n in names:
        if wmap[n] != shard:
            continue
        a, b = head[n]["data_offsets"]
        data = get(base + shard, (8 + hlen + a, 8 + hlen + b - 1))
        assert len(data) == b - a, n
        tensors[n] = (head[n]["dtype"], head[n]["shape"], data)
header, off = {}, 0
for n, (dt, shape, data) in tensors.items():
    header[n] = {"dtype": dt, "shape": shape, "data_offsets": [off, off + len(data)]}
    off += len(data)
hb = json.dumps(header, separators=(",", ":")).encode()
hb += b" " * (-len(hb) % 8)
with open(f"{out}/model-00006-of-00006.safetensors", "wb") as f:
    f.write(struct.pack("<Q", len(hb))); f.write(hb)
    for _, _, data in tensors.values():
        f.write(data)
idx = json.load(open(f"{src}/model.safetensors.index.json"))
idx["weight_map"].update({n: "model-00006-of-00006.safetensors" for n in tensors})
json.dump(idx, open(f"{out}/model.safetensors.index.json", "w"), indent=2)
print(f">>> grafted   : {len(tensors)} mtp tensors, {off / 2**20:.0f} MiB")
PY
  fi
  ckpt_dir="$overlay/"
fi

docker image inspect "$BASALT_IMAGE" >/dev/null 2>&1 || BASALT_IMAGE="$BASALT_IMAGE" ./build-basalt.sh

# The cache is mounted whole (snapshots symlink into blobs/). Written as the
# caller, so the pack is not root-owned.
in_ctr() { printf '/cache/%s' "${1#$SCRIPT_DIR/cache/}"; }
docker run --rm --user "$(id -u):$(id -g)" -e HOME=/tmp \
  -v "$SCRIPT_DIR/cache:/cache" \
  --entrypoint /opt/basalt/.venv/bin/python "$BASALT_IMAGE" \
  /opt/basalt/tools/convert/convert.py \
    --checkpoint "$(in_ctr "$ckpt_dir")" \
    --drafter "$(in_ctr "$draft_dir")" \
    --out "/cache/basalt-packs/$out.partial" --force \
    --name "$name" --workers "$(nproc)"
mv "$PACK_DIR/$out.partial" "$PACK_DIR/$out"
echo ">>> built     : $PACK_DIR/$out ($(du -h "$PACK_DIR/$out" | cut -f1))"
