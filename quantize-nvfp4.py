# GPTQ NVFP4A16 (compressed-tensors) of a Qwen3.8-27B-family checkpoint: the layout Basalt's qwen35
# converter reads, with the recipe of Dirys' RVN checkpoint. Run by build-basalt-pack.sh for `gptq:` recipes,
# inside its llm-compressor image. usage: quantize-nvfp4.py SRC_DIR OUT_DIR [N_SAMPLES] [SEQ_LEN]
import json, shutil, sys, pathlib
import torch
from datasets import load_dataset, concatenate_datasets
from transformers import AutoModelForImageTextToText, AutoTokenizer
from llmcompressor import oneshot
from llmcompressor.modifiers.quantization import GPTQModifier

src, out = sys.argv[1], sys.argv[2]
n = int(sys.argv[3]) if len(sys.argv) > 3 else 256
seq = int(sys.argv[4]) if len(sys.argv) > 4 else 2048

tok = AutoTokenizer.from_pretrained(src)
model = AutoModelForImageTextToText.from_pretrained(src, dtype=torch.bfloat16)

# Half chat, half code: the model is a coding/security agent.
chat = load_dataset("HuggingFaceH4/ultrachat_200k", split=f"train_sft[:{n // 2}]")
chat = chat.map(lambda r: {"text": tok.apply_chat_template(r["messages"], tokenize=False)},
                remove_columns=chat.column_names)
code = load_dataset("ise-uiuc/Magicoder-OSS-Instruct-75K", split=f"train[:{n - n // 2}]")
code = code.map(lambda r: {"text": tok.apply_chat_template(
    [{"role": "user", "content": r["problem"]}, {"role": "assistant", "content": r["solution"]}], tokenize=False)},
    remove_columns=code.column_names)
ds = concatenate_datasets([chat, code]).shuffle(seed=0)
ds = ds.map(lambda r: tok(r["text"], max_length=seq, truncation=True, add_special_tokens=False),
            remove_columns=["text"])

recipe = GPTQModifier(targets="Linear", scheme="NVFP4A16", actorder="static", dampening_frac=0.01, block_size=128,
                      ignore=["lm_head", "re:.*lm_head.*", "re:.*visual.*", "re:.*embed.*", "re:^mtp.*"])
oneshot(model=model, dataset=ds, recipe=recipe, max_seq_length=seq, num_calibration_samples=n)

# Basalt reads only model-NNNNN-of-NNNNN shards + index, never a lone model.safetensors.
model.save_pretrained(out, save_compressed=True, max_shard_size="5GB")
tok.save_pretrained(out)
for f in ("chat_template.jinja", "generation_config.json", "processor_config.json", "preprocessor_config.json",
          "video_preprocessor_config.json", "README.md"):
    p = pathlib.Path(src, f)
    if p.exists():
        shutil.copy(p, pathlib.Path(out, f))
# Basalt's vision step reads preprocessor_config.json; newer exports keep it inside processor_config.json.
pre, proc = pathlib.Path(out, "preprocessor_config.json"), pathlib.Path(out, "processor_config.json")
if not pre.exists() and proc.exists():
    pc = json.loads(proc.read_text())
    pre.write_text(json.dumps({**pc["image_processor"], "processor_class": pc.get("processor_class")}, indent=2))
print("done:", out)
