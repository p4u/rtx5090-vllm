# Coding benchmark: local models on one RTX 5090 vs Claude

Nine models on 23 real programming tasks, each answer executed and graded,
each task asked two to five times:
- **Six local models**, served by this repo on a single RTX 5090 (32 GB),
  each with the exact launch flags `run.sh` ships.
- **Claude Opus 5.5, Sonnet 5.5 and Haiku 5.5**, in Anthropic's cloud.

Measured 2026-11-23; `qwen4-uncensored` (Qwen4-35B-A3B) added 2026-12-08 and
re-measured 2026-12-10 as the 8-bit pack it now serves; `deepseek-uncensored`
(DeepSeek-V4.1-Flash) added 2026-12-11, together with one pass of every other
lineup entry ([below](#deepseek-v41-flash-the-biggest-model-the-box-can-hold)).

![Quality vs time](coding/charts/quality_vs_time.png?v=2026-12-11)

## TL;DR

| | where | solved (pass@1) | base suite | hard tier | one full pass of all 23 tasks | median time per task |
|---|---|---:|---:|---:|---:|---:|
| **Claude Opus 5.5** | cloud | **100%** (46/46) | 34/34 | **12/12** | 3.0 min | 6.2 s |
| **Claude Sonnet 5.5** | cloud | **100%** (46/46) | 34/34 | **12/12** | 2.6 min | 4.7 s |
| **Claude Haiku 5.5** | cloud | 98% (45/46) | 33/34 | **12/12** | **2.5 min** | **4.7 s** |
| **`qwen38-uncensored-basalt`** | RTX 5090 · Basalt | **98%** (45/46) | **34/34** | 11/12 | 21.0 min | 48.6 s |
| **`inkling2-mini`** | RTX 5090 · Basalt | 89% (41/46) | 32/34 | 9/12 | 5.0 min | 7.5 s |
| **`deepseek-uncensored`** | RTX 5090 · Basalt, RAM+NVMe offload | 94% (108/115) | 81/85 | 27/30 | 43.1 min | 48.9 s |
| **`qwen4-uncensored`** | RTX 5090 · Basalt | 86% (59/69) | 46/51 | 13/18 | 3.2 min | **3.0 s** |
| **`qwen38-uncensored`** (removed) | RTX 5090 · llama.cpp | 83% (38/46) | 33/34 | 5/12 | 55.5 min | 99.2 s |
| **`bonsai2`** (removed) | RTX 5090 · llama.cpp | 76% (35/46) | 30/34 | 5/12 | 39.9 min | 70.4 s |

- **The Claude models top this benchmark and are the fastest.** All three solved
  every hard task in both runs; Haiku missed one base attempt. They answer in
  seconds. The tasks are not hard enough to separate Opus, Sonnet and Haiku:
  all three are at the ceiling.
- **The best local model, `qwen38-uncensored-basalt`, matches Haiku's 98%.**
  It solved every base task and 11 of 12 hard ones, but needed about 8× the
  time (21 vs 2.5 minutes). It is the local choice when correctness matters,
  privately and without refusals.
- **`qwen4-uncensored` (Qwen4-35B-A3B) is the fastest local model, close to
  the cloud ones.** It finished the set in 3.2 minutes by thinking very
  little (median 1.8K tokens per task) and solved 86%. Every miss was a real
  bug, none a timeout. The stock Qwen4 pack and a second abliteration score no
  better, so it is the model, not the uncensoring
  ([below](#qwen4-35b-a3b-is-it-the-abliteration)). The one change that raised
  it was 8-bit experts: the 4-bit pack (now `qwen4-uncensored-fast`) solves
  80%. Prompting, effort and fine-tunes don't, but its misses rarely repeat:
  3 attempts of the 4-bit pack solve 96%, 5 solve every task
  ([below](#qwen4-35b-a3b-can-it-be-made-more-accurate)).
- **`inkling2-mini` is the balanced fast local model.** It finished in 5
  minutes, within 2× of the cloud models, at 89%.
- **`deepseek-uncensored` (DeepSeek-V4.1-Flash) is the biggest model the box
  holds.** A 243 GiB pack, ~8× the card, served from VRAM + RAM + NVMe at
  ~32 t/s. It solved 94% over five runs (98%, 45/46, in the two with the
  shipped flags; four of its seven misses were engine restarts fixed since)
  but is the slowest local model per task.
- **The engine matters as much as the weights.** The same uncensored Qwen
  weights scored **98% on Basalt and 83% on llama.cpp**, and were **2.6×
  faster** on Basalt. The cause is a thinking budget, not decode speed
  ([below](#same-weights-two-engines)).

## What was measured

### Contestants

| model | runs on | weights | how it ran |
|---|---|---|---|
| `qwen4-uncensored` | RTX 5090, Basalt v0.7.2 | Qwen4-35B-A3B (MoE, ~3B active), abliterated ([KokoAdvice](https://huggingface.co/KokoAdvice/Qwen4-35B-A3B-Uncensored-MXFP8-Basalt)), 8-bit MXFP8 experts, DFlash 2 drafter | int8 KV, temperature 0.6, reasoning effort `high` (the default); 3 runs |
| `qwen38-uncensored-basalt` | RTX 5090, Basalt v0.5.5 | Qwen3.8-27B, RVN abliteration, NVFP4, DFlash 2 drafter | 2 slots × 176K, int8 KV |
| `inkling2-mini` | RTX 5090, Basalt v0.5.5 | Inkling 2 Mini (MoE, 3.4B active), NVFP4 experts, DSpark drafter | 2 slots × 262K, fp8 KV |
| `deepseek-uncensored` | RTX 5090 + 98 GiB of host RAM + NVMe, Basalt v0.7.2 | DeepSeek-V4.1-Flash (MoE, 384 experts, top-6), abliterated ([klee100](https://huggingface.co/klee100/DeepSeek-V4.1-Flash-1017-Uncensored-Basalt)), UD-IQ1_M, DSpark drafter | 1M context (262K in run 1), fp8 KV; 5 runs, the last two with the shipped flags |
| `qwen38-uncensored` | RTX 5090, llama.cpp (prism fork `d12ca13`) | same RVN weights, GGUF Q5_K_M + MTP | 4 slots sharing 432K (YaRN ×4), q4_0 KV |
| `bonsai2` | RTX 5090, llama.cpp (prism fork `d12ca13`) | Ternary Bonsai 2 27B, PQ2_0 | 262K |
| Claude Opus / Sonnet / Haiku 5.5 | Anthropic's cloud, as Claude Code subagents | — | default settings; tools limited to reading the prompt and writing the answer |

**Local models:**
- Thinking on, each model's default sampling.
- A 32,000-token output cap and a 20-minute request timeout.
- One request at a time, nothing else on the GPU.
- Each request is timed from send to full answer.

**Claude models:**
- Each run was one subagent per model and run. It read the 23 prompts from a
  directory holding nothing else and wrote one answer file per task.
- The subagents could only read the prompts and write answers: no shell, no
  code execution, nothing else on disk. An audit of all six transcripts
  confirms it.
- Time per task is the gap between consecutive answer files. It includes the
  subagent's own overhead, so it is an upper bound on model time, measured on
  Anthropic's hardware, not the 5090.
- Token counts are not reported per task for subagents.

### Tasks

The tasks were written fresh, so no model can have memorized them, but each
family follows the format of a public benchmark:

| family | modelled on | tasks | what it checks |
|---|---|---|---|
| A · Functions | HumanEval / MBPP (HumanEval+ style edge cases) | 4 | duration parser, Unix path normalizer, lexicographic topological sort (200K nodes, time limit), paragraph-aware word wrap |
| B · Algorithms | LiveCodeBench / Codeforces (stdin → stdout) | 5 | subarrays divisible by k (n = 2·10⁵), grid BFS with wall breaks, weighted interval scheduling, min insertions to palindrome, connectivity under offline edge deletions |
| C · Bug fixing | DebugBench / SWE-bench-style issue → patch | 3 | LRU cache eviction, RFC 4180 CSV quoting, business-day counter (must be O(1) over centuries) |
| D · Classes | ClassEval | 3 | token-bucket rate limiter with injected clock, event emitter (once/off during emit), transactional KV store with O(1) `count` |
| E · SQL | Spider / BIRD | 2 | top earners per department with ties, monthly revenue with zero-filled months and running total |
| H · Hard tier | the hard ends of the above | 6 | expression evaluator with `**` right-associativity and no `eval`, regex engine without `re` (checked against Python's `re` on 700 random patterns, plus `(a*)*b` against 2,000 a's), range-add/range-max on 2·10⁵ operations, distinct substrings of a 10⁵-character string, cohort-retention SQL, a module with four separately buggy functions |

### Grading

- **Execution:** every answer runs in the stack's own Python sandbox
  (`vllm-pysandbox`: no network, read-only filesystem, 1 GB RAM, 2 CPUs).
- **Functions and classes:** hidden assertions.
- **Programs:** compared with a reference solution's output on 3–9 inputs,
  including large random ones, with a 6 s limit per input.
- **SQL:** the query's result set must equal the reference query's on a seeded
  SQLite database.
- **Pass/fail:** a task passes only if every check passes (pass@1).
- **Validating the graders:** every task's reference solution passes its own
  grader (`python3 run.py --validate --suite all`). Known-bad code fails: the
  original buggy modules from the C tasks, an O(n²) B1 solution (time limit),
  and a wrong SQL query.
- **Answer extraction:** the last fenced code block of the answer. If the
  closing fence is missing, the opening one is dropped (this happened in three
  of Haiku's answers).
- **Re-grading:** all stored answers from every model were re-graded with the
  same extractor (`regrade.py`); only those three Haiku answers changed.
  `inkling2-mini`'s first run predates answer storage, so it could not be
  re-graded; that run had one syntax-error failure, which stands as recorded.

## Results

![Pass rate](coding/charts/pass_rate.png?v=2026-12-11)

![Pass rate by family](coding/charts/by_family.png?v=2026-12-11)

The charts leave out `bonsai2` (removed from the lineup; its numbers stay in
the tables) to keep eight colors. The everyday families (A–E) separate little:
every model except `qwen4-uncensored`, `inkling2-mini` and `deepseek-uncensored`
is at or near 100%. **The hard tier is where
they split:**

| model | hard tier |
|---|---:|
| Claude Opus / Sonnet / Haiku | 100% |
| `qwen38-uncensored-basalt` | 92% |
| `deepseek-uncensored` | 90% |
| `inkling2-mini` | 75% |
| `qwen4-uncensored` | 72% |
| `qwen38-uncensored` (llama.cpp) | 42% |
| `bonsai2` | 42% |

![Time by family](coding/charts/time_by_family.png?v=2026-12-11)

The local models spend most of their time thinking:
- **`qwen4-uncensored`** answers most tasks in 1–7 s, faster than the cloud
  models: it decodes at ~360 tokens/s and thinks for a median 1.8K tokens.
- **`inkling2-mini`** stays within a few seconds of the cloud models on easy
  tasks, because it thinks briefly and decodes at ~300 tokens/s.
- **`deepseek-uncensored`** thinks as briefly (median 2.1K tokens) but
  decodes at ~33 tokens/s, so it needs 20 s to 2 min per task.
- **The two Qwen builds and `bonsai2`** think 9–12K tokens per task, so they
  need 30 s to 6 min per task.

![Tokens](coding/charts/tokens.png?v=2026-12-11)

### Same weights, two engines

`qwen38-uncensored` (llama.cpp) and `qwen38-uncensored-basalt` run the same
RVN weights, quantized differently: GGUF Q5_K_M against NVFP4.

| | Basalt | llama.cpp |
|---|---:|---:|
| solved | **98%** | 83% |
| hard tier | **11/12** | 5/12 |
| one full pass | **21 min** | 55 min |
| attempts ending on the 32K-token cap | 0 | 7 |

Seven of the llama.cpp build's eight failures were the model still thinking
when the 32,000-token cap hit (H1, H2 and H3 in both runs, plus D3 once).
The Basalt build answered every time. The difference comes from Basalt's
defaults: it gives each request a **thinking budget** (24,000 tokens, with
room kept for the answer) and ends thinking that keeps repeating a token. At
the budget it closes the thinking and makes the model answer. llama-server
sets no thinking limit by default, so the same model can think until it is
cut off.

**YaRN was ruled out.** The llama.cpp entry runs YaRN ×4 to reach 432K
context, and Qwen notes that static YaRN costs some quality. Re-running H1–H3
on the same entry at native 262K with YaRN off gave the same result: all
three hit the 32K cap after ~350 s.

The fix to try is a thinking budget on the llama.cpp entries
(`--reasoning-budget`). That has not been tested here.

### Qwen4-35B-A3B: is it the abliteration?

The first `qwen4-uncensored` (the 4-bit Shockem pack, now
`qwen4-uncensored-fast`) scored well below the Qwen3.8-27B builds, so the same
23 tasks × 2 ran on three more Qwen4-35B-A3B configurations on the same engine
(Basalt 0.7.1, same flags, temperature 1.0; rows in `coding/results/variants/`,
the Shockem runs as `qwen4-uncensored-t1`):

| Qwen4-35B-A3B pack | uncensoring | solved | base | hard | full pass |
|---|---|---:|---:|---:|---:|
| [jesdga official](https://huggingface.co/jesdga/Qwen4-35B-A3B-Basalt) | none (stock) | 72% (33/46) | 26/34 | 7/12 | 2.9 min |
| **[Shockem](https://huggingface.co/Shockem/Qwen4-35B-A3B-Abliterated-NVFP4-Basalt) (`qwen4-uncensored-fast`)** | Heretic ARA, KL 0.048 | 74% (34/46) | 27/34 | 7/12 | 2.6 min |
| [SC117](https://huggingface.co/SC117/Qwen4-35B-A3B-abliterated-Basalt) | rank-2 transplant | 76% (35/46) | 28/34 | 7/12 | 3.3 min |
| Shockem, `reasoning_effort: "xhigh"` | Heretic ARA | 78% (36/46) | 30/34 | 6/12 | 2.7 min |

All four are within one or two attempts of each other, which is noise at this
size. **The abliteration costs nothing measurable, and neither the uncensored
packs nor the highest reasoning effort close the gap.** Qwen4-35B-A3B (a MoE
with ~3B active parameters) simply writes buggier code on these tasks than the
dense Qwen3.8-27B, and thinks far less before answering: even at `xhigh` its
median stays under 2K tokens per task, against ~12K for Qwen3.8-27B. Its
strengths are elsewhere: speed (444 t/s decode, 34K t/s prefill), a verified
1M context read in a minute, and 64 concurrent slots.

### Qwen4-35B-A3B: can it be made more accurate?

Measured 2026-12-09 on the 4-bit Shockem pack (`qwen4-uncensored-fast`), same
23 tasks, on Basalt 0.7.1 unless noted. Three more
default runs came first, to size the noise. They scored 81%, against 74% for
the first two, so **identical settings differ by about ±7 points between
runs**, and the default is best read as the five runs pooled:

| what was tried | runs | solved | full pass |
|---|---:|---:|---:|
| default (temperature 1.0), pooled | 5 | 78% (90/115) | 2.7 min |
| temperature 0.6 | 2 | 80% (37/46) | **2.3 min** |
| a second turn: "review your solution for bugs, then give the final code" | 2 | 80% (37/46) | 7.3 min |
| a careful-thinking system prompt + `reasoning_effort: "xhigh"` | 2 | 76% (35/46) | 3.8 min |
| `reasoning_effort: "xhigh"` alone | 2 | 78% (36/46) | 2.7 min |
| [nokeepai Unbound v1.1](https://huggingface.co/nokeepai/Qwen4-35B-A3B-Unbound-Basalt) fine-tune (IQ4_NL n-gram table) | 3 | 80% (55/69) | 2.4 min |
| the same, Q8_0 n-gram table | 3 | 71% (49/69) | 2.3 min |
| [SC117](https://huggingface.co/SC117/Qwen4-35B-A3B-abliterated-UD-GGUF) UD-Q8_K_XL GGUF (8-bit experts) on upstream llama.cpp `c09e86b`, 12 layers of experts in RAM, ~78 t/s | 1+ (base only, stopped) | 80% (16/20) | 5.4 min (base only) |

**Nothing here moves it beyond the noise.** Prompting, more thinking, a
review turn and a better-tuned fine-tune all land at 71–83%. The review turn
triples the time for nothing measurable. The 8-bit GGUF runs at about a sixth
of Basalt's decode speed, with no gain on the 20 answers measured before it was
stopped. `run.sh` ships `--temperature 0.6` anyway: it is cheap, among the best
results and the fastest, though its edge is not proven.

**8-bit experts on Basalt are the exception.** Basalt 0.7.2 (2026-12-09) added
MXFP8 packs: routed experts in 8 bits with a shared scale per 32 values
(~2.7% weight error, against ~8–9% for NVFP4). Measured 2026-12-10, all on
Basalt 0.7.2, temperature 0.6, 3 runs each:

| Qwen4-35B-A3B pack | bits | solved | base | hard | full pass | decode |
|---|---|---:|---:|---:|---:|---:|
| **[KokoAdvice](https://huggingface.co/KokoAdvice/Qwen4-35B-A3B-Uncensored-MXFP8-Basalt) abliterated (`qwen4-uncensored`)** | MXFP8 | **86% (59/69)** | 46/51 | **13/18** | 3.2 min | 358 t/s |
| [jesdga official](https://huggingface.co/jesdga/Qwen4-35B-A3B-Basalt) (stock) | MXFP8 | 80% (55/69) | 46/51 | 9/18 | 4.1 min | 348 t/s |
| Shockem abliterated (`qwen4-uncensored-fast`) | NVFP4 | 80% (55/69) | 47/51 | 8/18 | **2.3 min** | **444 t/s** |

Both 8-bit packs beat their 4-bit counterparts (the stock pack scored 72% in
NVFP4), and the gain is in the hard tier, where the base suite is already
saturated. Each comparison alone is within the noise; together they are the
most consistent signal in this section, so the 8-bit pack became
`qwen4-uncensored` and the 4-bit one stays as `qwen4-uncensored-fast` (about
20% faster in decode, 60% in prefill). The 8-bit pack is 57.6 GB; at 1M
context, 5.6 GiB of its experts stay in RAM. The cost in speed is real: 358 vs
444 t/s decode, 21K vs 34K t/s prefill, 700 vs 970 t/s with four requests at
once.

**What also works is retrying.** Across the five default 4-bit runs, the share of
tasks solved by at least one of *k* attempts:

| attempts | 1 | 2 | 3 | 5 |
|---|---:|---:|---:|---:|
| solved by at least one | 78% | 91% | 96% | **100%** |

The failures are real but rarely repeat, and every task was solved at least
once. A client that runs tests and retries on failure (an agent with a test
suite, the UI chat's `run_python` tool) gets most of the way to
`qwen38-uncensored-basalt`'s 98%, while still finishing faster than that
model's single answer. Without tests to choose by, two attempts are just two
guesses.

### DeepSeek-V4.1-Flash: the biggest model the box can hold

Measured 2026-12-11 on Basalt 0.7.2. DeepSeek-V4.1-Flash-1017 is a 40-layer MoE
with 384 experts (top-6), an n-gram (Engram) table and a native 1M context.
Every usable quant is far larger than the card, so Basalt places experts by
routing frequency: card → RAM → read from the file on NVMe. On this host (120
GiB RAM) ~98 GiB of experts sit in RAM and the rest is read from the SSD. The
goal was the best pack at ≥ 25 t/s decode:

| pack | size | on NVMe | decode t/s | solved | verdict |
|---|---:|---:|---:|---:|---|
| **[klee100](https://huggingface.co/klee100/DeepSeek-V4.1-Flash-1017-Uncensored-Basalt) abliterated UD-IQ1_M (`deepseek-uncensored`)** | 243 GiB | 18–26 GiB | 32–37 (39–47 on auto) | 94% (108/115, 5 runs) | **shipped** |
| the same abliteration, UD-IQ2_XXS | 266 GiB | 42–52 GiB | 25–28 (29–36 on auto) | 96% (44/46, 2 runs) | no better beyond noise, slower |
| unsloth UD-Q2_K_XL + huihui's abliteration patch, converted here | 321 GiB | 79 GiB | 19–20 | — | under 25 t/s |
| stock STQ-1.75 pack | 254 GiB | 52 GiB | 31–35 | — | censored; crashed under load |

**The IQ1_M pack is as accurate as the bigger ones on these tasks.** By KL
divergence from BF16 the bigger quants are better (0.31 → 0.26 → 0.15), but
IQ2_XXS's 96% and IQ1_M's 94% are within the ±7-point noise, and every bigger
pack spills more onto the SSD and loses the speed target. The winner also
recalled a needle at 10% depth of a 1,040,683-token prompt (read in ~4.6 min),
answers every refusal probe the stock pack refuses, and handles tools and
images.

**Stability came from two flags, not the pack.** In hour-long runs the engine
restarted itself now and then, failing the request in flight (`HTTP 503`;
those count as misses above, four of seven):
- *Host RAM.* Basalt fills whatever RAM is free at start, then guards a 2 GiB
  floor and kills the engine when anything else on the host grows (here, a
  download). `--ram-reserve-mib 8192` fixed it; 4 GiB made the 100 GB RAM-tier
  load thrash for over 15 minutes.
- *VRAM.* On auto, the card's expert tier (56 of 384 experts per layer)
  lends slots to prompt workspaces and, after a long prompt, sometimes cannot
  take them back (`graph instantiate: out of memory`). `--vram-reserve-mib`
  1.5–2 GiB did not stop it; a fixed `--expert-cache 960` (24 per layer) did:
  two full runs, a 1M prompt and the triggering task repeated afterwards, no
  restart. It costs ~15–20% of decode, which is why the shipped speed is
  32–37 t/s and not 39–47.

So the model needs a big host, not just the card: ~110 GB of free RAM and a
fast NVMe. Per task it is the slowest local model (median 49 s, thinking a
median 2.1K tokens at ~32 t/s), for an accuracy close to
`qwen38-uncensored-basalt`'s.

### The rest of the lineup, one pass each

To decide what to keep, every other entry ran the 23 tasks once on 2026-12-10/11
(vLLM 0.35, llama.cpp fork `cefef7c`), with its shipped flags. One pass is
noisy (±7 points), so these rank, they do not measure:

| entry | solved | base | hard | full pass | median per task | kept? |
|---|---:|---:|---:|---:|---:|---|
| `gpt-oss` | 91% (21/23) | 17/17 | 4/6 | 2.9 min | 4.6 s | kept |
| `gemma4` | 91% (21/23) | 16/17 | 5/6 | 2.0 min | 2.8 s | kept |
| `qwen38-fable` (llama.cpp) | 87% (20/23) | 16/17 | 4/6 | 11.3 min | 24.7 s | removed: `qwen4-uncensored` scores as well in 3 min |
| `gemma4-vision` | 70% (16/23) | 14/17 | 2/6 | 3.5 min | 6.9 s | removed: the Basalt entries read images faster and score higher |
| `qwen3-coder` | 43% (10/23) | 10/17 | 0/6 | 1.5 min | 1.8 s | removed |

Two entries in the tables above were removed too: `qwen38-uncensored`
(llama.cpp; the same weights score 98% on Basalt as
`qwen38-uncensored-basalt`, ~2× faster) and `bonsai2` (76%, and slower than
`qwen4-uncensored` on everything but download size).

### Per task (passed / attempts, median seconds)

| task | `qwen4-uncensored` | `qwen38-uncensored-basalt` | `inkling2-mini` | `deepseek-uncensored` | `bonsai2` | `qwen38-uncensored` | Opus 5.5 | Sonnet 5.5 | Haiku 5.5 |
|---|---|---|---|---|---|---|---|---|---|
| A1 parse_duration | 1/3 · 5 s | 2/2 · 48 s | 2/2 · 10 s | 5/5 · 122 s | 1/2 · 86 s | 2/2 · 86 s | 2/2 · 9 s | 2/2 · 8 s | 1/2 · 7 s |
| A2 simplify_path | 3/3 · 1 s | 2/2 · 22 s | 2/2 · 3 s | 5/5 · 21 s | 2/2 · 63 s | 2/2 · 38 s | 2/2 · 3 s | 2/2 · 3 s | 2/2 · 2 s |
| A3 topo_lex | 2/3 · 1 s | 2/2 · 29 s | 2/2 · 2 s | 5/5 · 19 s | 2/2 · 45 s | 2/2 · 33 s | 2/2 · 4 s | 2/2 · 3 s | 2/2 · 2 s |
| A4 wrap_text | 3/3 · 3 s | 2/2 · 54 s | 2/2 · 27 s | 5/5 · 73 s | 2/2 · 98 s | 2/2 · 129 s | 2/2 · 6 s | 2/2 · 6 s | 2/2 · 4 s |
| B1 subarrays_div_k | 3/3 · 1 s | 2/2 · 7 s | 2/2 · 2 s | 5/5 · 11 s | 2/2 · 8 s | 2/2 · 35 s | 2/2 · 3 s | 2/2 · 3 s | 2/2 · 2 s |
| B2 grid_break_walls | 3/3 · 2 s | 2/2 · 54 s | 1/2 · 6 s | 5/5 · 37 s | 2/2 · 54 s | 2/2 · 81 s | 2/2 · 6 s | 2/2 · 4 s | 2/2 · 4 s |
| B3 weighted_intervals | 3/3 · 2 s | 2/2 · 35 s | 2/2 · 4 s | 5/5 · 27 s | 2/2 · 44 s | 2/2 · 51 s | 2/2 · 4 s | 2/2 · 3 s | 2/2 · 2 s |
| B4 min_insert_palindrome | 3/3 · 24 s | 2/2 · 52 s | 2/2 · 4 s | 5/5 · 47 s | 1/2 · 44 s | 2/2 · 146 s | 2/2 · 9 s | 2/2 · 4 s | 2/2 · 5 s |
| B5 offline_deletions | 2/3 · 4 s | 2/2 · 43 s | 2/2 · 8 s | 4/5 · 61 s | 2/2 · 47 s | 2/2 · 69 s | 2/2 · 7 s | 2/2 · 6 s | 2/2 · 6 s |
| C1 lru_fix | 3/3 · 1 s | 2/2 · 6 s | 2/2 · 4 s | 5/5 · 16 s | 2/2 · 11 s | 2/2 · 12 s | 2/2 · 3 s | 2/2 · 3 s | 2/2 · 2 s |
| C2 csv_fix | 3/3 · 5 s | 2/2 · 95 s | 2/2 · 18 s | 5/5 · 64 s | 2/2 · 118 s | 2/2 · 126 s | 2/2 · 5 s | 2/2 · 4 s | 2/2 · 6 s |
| C3 business_days_fix | 3/3 · 4 s | 2/2 · 85 s | 2/2 · 4 s | 5/5 · 48 s | 2/2 · 111 s | 2/2 · 169 s | 2/2 · 4 s | 2/2 · 4 s | 2/2 · 5 s |
| D1 token_bucket | 3/3 · 6 s | 2/2 · 37 s | 1/2 · 6 s | 4/5 · 58 s | 2/2 · 111 s | 2/2 · 147 s | 2/2 · 8 s | 2/2 · 4 s | 2/2 · 3 s |
| D2 event_emitter | 3/3 · 7 s | 2/2 · 93 s | 2/2 · 22 s | 3/5 · 137 s | 1/2 · 203 s | 2/2 · 292 s | 2/2 · 7 s | 2/2 · 5 s | 2/2 · 5 s |
| D3 transactional_kv | 2/3 · 8 s | 2/2 · 78 s | 2/2 · 12 s | 5/5 · 102 s | 2/2 · 150 s | 1/2 · 329 s | 2/2 · 7 s | 2/2 · 5 s | 2/2 · 10 s |
| E1 top_paid_per_dept | 3/3 · 0 s | 2/2 · 1 s | 2/2 · 1 s | 5/5 · 12 s | 2/2 · 4 s | 2/2 · 5 s | 2/2 · 3 s | 2/2 · 3 s | 2/2 · 3 s |
| E2 monthly_revenue | 3/3 · 1 s | 2/2 · 48 s | 2/2 · 5 s | 5/5 · 29 s | 1/2 · 69 s | 2/2 · 26 s | 2/2 · 5 s | 2/2 · 4 s | 2/2 · 5 s |
| **H1 expr_eval** | 1/3 · 26 s | 1/2 · 101 s | 1/2 · 46 s | 4/5 · 225 s | 0/2 · 234 s | 0/2 · 345 s | 2/2 · 21 s | 2/2 · 14 s | 2/2 · 18 s |
| **H2 regex_engine** | 3/3 · 29 s | 2/2 · 113 s | 1/2 · 58 s | 3/5 · 198 s | 0/2 · 234 s | 0/2 · 362 s | 2/2 · 24 s | 2/2 · 16 s | 2/2 · 22 s |
| **H3 range_add_max** | 1/3 · 50 s | 2/2 · 106 s | 2/2 · 14 s | 5/5 · 144 s | 0/2 · 234 s | 0/2 · 349 s | 2/2 · 21 s | 2/2 · 34 s | 2/2 · 12 s |
| **H4 distinct_substrings** | 3/3 · 2 s | 2/2 · 97 s | 1/2 · 15 s | 5/5 · 64 s | 2/2 · 206 s | 1/2 · 263 s | 2/2 · 8 s | 2/2 · 6 s | 2/2 · 10 s |
| **H5 sql_cohort_retention** | 2/3 · 2 s | 2/2 · 15 s | 2/2 · 13 s | 5/5 · 44 s | 2/2 · 56 s | 2/2 · 43 s | 2/2 · 6 s | 2/2 · 5 s | 2/2 · 7 s |
| **H6 multi_bug_fix** | 3/3 · 5 s | 2/2 · 43 s | 2/2 · 16 s | 5/5 · 69 s | 1/2 · 165 s | 2/2 · 195 s | 2/2 · 8 s | 2/2 · 7 s | 2/2 · 7 s |

### How they failed

- **Claude Opus 5.5, Claude Sonnet 5.5:** no failures.
- **`qwen4-uncensored` (10 failures in 69 attempts), all real bugs, none out of
  tokens:** spread over 7 tasks; A1 (the same `"1h30m"` slip as Haiku), H1
  (crashes in the expression evaluator) and H3 (a segment-tree index error, a
  wrong answer) failed twice. The rest: a union-find index error (B5), a
  `__slots__` clash (D3), a `heappush` call missing an argument (A3), and a
  cohort query off in its values (H5).
- **Claude Haiku 5.5 (1 failure):** its duration parser rejected `"1h30m"` (A1,
  one run).
- **`qwen38-uncensored-basalt` (1 failure):** its expression parser rejected a
  leading-dot number (`.5`), failing one of 30 checks (H1, one run).
- **`inkling2-mini` (5 failures), all real bugs in otherwise sound designs:**
  - a syntax error in the token bucket (D1);
  - a grid-input parsing slip that indexed past a row (B2);
  - one wrong count from the suffix structure (H4);
  - a crash in the expression parser (H1);
  - a regex that mismatched the random-pattern check (H2).

  No failure repeated across both runs.
- **`deepseek-uncensored` (7 failures in 115 attempts):**
  - **Engine restarts (4):** HTTP 503 on D1, B5 and D2 (twice), in the three
    runs before the shipped `--ram-reserve-mib` / `--expert-cache` flags; none
    in the two runs with them.
  - **Wrong answer (3):** H2 twice (a mismatch, then a crash on an unset
    variable) and H1 once (no error for `min(1,)`). No task failed for a
    lack of tokens.
- **`qwen38-uncensored` on llama.cpp (8 failures):**
  - **Ran out of tokens (7):** it was still thinking at the 32K cap (see
    above). That hit H1, H2 and H3 in both runs, plus D3 once.
  - **Wrong answer (1):** H4, one run.
- **`bonsai2` (11 failures):**
  - **Ran out of tokens (8):** that hit H1, H2 and H3 in both runs, plus H6
    and D2 once each.
  - **Real bugs (3):** A1, B4, and E2, a revenue query that dropped the zero
    months.

## Conclusions

1. **When privacy or uncensored output doesn't matter, Claude wins on both
   axes.** Opus, Sonnet and Haiku solved essentially everything, about 7–8×
   faster end to end than the best local model. Even Haiku matched the best local model's 98%.
   This benchmark cannot rank the three Claude models against each other.
2. **The best local model is `qwen38-uncensored-basalt`.** At 98% it is the
   local model to use when the answer has to be right and the work has to
   stay on your hardware or uncensored. The cost is time: about 50 s per task
   and 2 minutes on hard ones.
3. **`qwen4-uncensored` is the fastest local model, not the most accurate one.**
   Qwen4-35B-A3B on Basalt answers in seconds, reads 1M tokens in a minute and
   serves 64 requests at once, and solved 86% as an 8-bit pack (80% in 4
   bits, `qwen4-uncensored-fast`). Use it for chat, agents that test and
   retry, long-document work and uncensored drafting; for code that must be
   right the first time, `qwen38-uncensored-basalt` stays the local pick. Its
   abliteration costs no measurable quality.
4. **`deepseek-uncensored` is the biggest model, not the best trade.**
   DeepSeek-V4.1-Flash solves 94% (98% with its shipped flags) at ~32 t/s,
   served mostly from RAM and NVMe: use it when a larger model's knowledge
   matters and the host has the RAM. For code, `qwen38-uncensored-basalt`
   matches it in half the time.
5. **`inkling2-mini` is the balanced fast local model.** It solved 89% at near-cloud
   latency on everyday tasks. In an agent loop that runs tests and retries, its
   quick, non-repeating slips are cheap to recover from.
6. **Use Basalt for these weights, and give llama.cpp a thinking budget.** On
   llama.cpp the same uncensored Qwen weights lost 15 points and took 2.6× as
   long, mostly by thinking past the cap with no answer. `bonsai2` fails the
   same way. A `--reasoning-budget` on the llama.cpp entries is the obvious
   next experiment.

## Caveats

- **Small numbers.** 23 tasks × 2 runs per model (3 for `qwen4-uncensored`).
  Differences of one or two attempts are within noise; the large gaps are not
  (hard tier 100 / 92 / 75 / 72 / 42%; 2.5–55 minutes per pass).
- **The Claude models hit the ceiling.** A harder tier would be needed to
  rank them.
- **Not like-for-like across local and cloud:**
  - The Claude models ran as Claude Code subagents on Anthropic's
    infrastructure, with default settings, no output cap of ours and no token
    counts.
  - Their time per task is the gap between answer files, which includes agent
    overhead.
  - They could not run code, the same as the local models.
- **Not the published benchmarks.** The tasks are new, written in the style of
  the public suites so they cannot have been memorized, so the scores are not
  comparable to published HumanEval or LiveCodeBench numbers.
- **Settings shape the results.** Local models had thinking on and a 32K
  output cap; a larger cap would turn some "no answer" results into slow
  answers. Sampling was each model's own default, so the two runs differ by
  chance.
- **Engine versions.** `qwen4-uncensored` ran on Basalt 0.7.2, the other two
  Basalt models on 0.5.5 (they were measured before the upgrades; `run.sh` now
  runs all of them on 0.7.2).
- **One re-run.** The `qwen38-uncensored-basalt` H6 attempt in run 2 was
  re-asked after a watchdog bug restarted the server mid-request. The YaRN-off
  test was also re-run after a second watchdog bug (a stale snapshot from an
  earlier container). Both bugs are now fixed; no counted attempt was cut short.

## Reproduce

```bash
make ui                                  # builds the vllm-pysandbox image the grader uses
cd benchmarks/coding
python3 run.py --validate --suite all    # every task's reference solution must pass
./bench.sh qwen4-uncensored qwen38-uncensored-basalt inkling2-mini deepseek-uncensored   # local models: boot, run both suites twice, chart
python3 grade_files.py ANSWER_DIR claude-opus-5.5 1   # grade a directory of answer files (how the Claude runs were scored)
python3 regrade.py                       # re-grade every stored answer with the current extractor
python3 run.py --url http://127.0.0.1:8080 --model qwen4-uncensored --label qwen4-uncensored-xhigh \
  --body '{"reasoning_effort": "xhigh"}' --suite all --out results/variants/x.jsonl   # one variant run
# also: --system "..." (a system prompt), --review (second "review and fix" turn);
# BENCH_API_KEY=<token> in the env sends a bearer token (e.g. a production port)
```

It writes `results/[hard-]<key>-r<N>.jsonl`, one row per task with the raw
answer, plus `charts/*.png` and `charts/summary.json`. The local models run
on `127.0.0.1:8080` without a key and without a restart policy, so stop
anything serving there first.
