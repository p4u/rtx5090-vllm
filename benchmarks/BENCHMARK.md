# Coding benchmark: local models on one RTX 5090 vs Claude

Nine models served by this repo on a single RTX 5090 (32 GB), each with the
exact launch flags `run.sh` ships, against Claude Sonnet 5.5 and Haiku 5.5 in
Anthropic's cloud. Every model got the same 35 programming tasks twice. Every
answer was executed and graded on hidden tests, so a task counts only if the
code works.

Measured 2026-12-11; `qwen38-flash-next` added 2026-12-12, `defender` 2026-12-13. This replaces the earlier 23-task benchmark, where models
had uneven run counts and all three Claude models sat at the ceiling. The new
**expert tier** (12 tasks) was added to separate strong models. Opus 5.5 is
dropped (it scored 100% on the old set), and so are the entries removed from
the lineup.

For vulnerability review and patching, see the separate
[security benchmark](SECURITY.md). Published, cross-model
comparable scores (thinking off) are in the [standard benchmarks](STANDARD.md).

![Quality vs time](coding/charts/quality_vs_time.png?v=2026-12-13)

## TL;DR

| | where | solved (pass@1) | base | hard | expert | one full pass | median per task | median tokens |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| **Claude Haiku 5.5** | cloud | 99% (69/70) | 33/34 | 12/12 | 24/24 | 6.6 min | 6.7 s | — |
| **Claude Sonnet 5.5** | cloud | 96% (67/70) | 34/34 | 12/12 | 21/24 | 4.9 min | 4.9 s | — |
| **`deepseek-uncensored`** | RTX 5090 · Basalt | 93% (65/70) | 34/34 | 12/12 | 19/24 | 99 min | 94 s | 3,180 |
| **`qwen38-flash-next`** | RTX 5090 · Basalt | 86% (60/70) | 33/34 | 11/12 | 16/24 | 60 min | 129 s | 19,516 |
| **`gpt-oss`** | RTX 5090 · vLLM | 77% (54/70) | 33/34 | 6/12 | 15/24 | 10 min | 7.1 s | 2,460 |
| **`qwen38-uncensored-basalt`** | RTX 5090 · Basalt | 76% (53/70) | 33/34 | 9/12 | 11/24 | 40 min | 76 s | 18,468 |
| **`gemma4`** | RTX 5090 · vLLM | 73% (51/70) | 33/34 | 8/12 | 10/24 | 13 min | 4.7 s | 1,076 |
| **`inkling2-mini`** | RTX 5090 · Basalt | 73% (51/70) | 32/34 | 11/12 | 8/24 | 14 min | 12 s | 4,598 |
| **`qwen4-uncensored`** | RTX 5090 · Basalt | 71% (50/70) | 33/34 | 7/12 | 10/24 | 10 min | 5.3 s | 2,938 |
| **`defender`** | RTX 5090 · Basalt | 69% (48/70) | 32/34 | 8/12 | 8/24 | 40 min | 82 s | 24,422 |
| **`qwen4-uncensored-fast`** | RTX 5090 · Basalt | 66% (46/70) | 29/34 | 7/12 | 10/24 | 6.5 min | 3.8 s | 2,530 |

- **Claude leads, and Haiku is not behind Sonnet.** Haiku 5.5 solved 69 of 70
  attempts, including all 24 expert ones. Sonnet 5.5 solved 67. It failed the
  DEFLATE decoder (X2) twice with the same uninitialized-variable bug and a
  SegWit vector (X4) once. Writing a hard algorithm or spec in one shot, with
  no tools, does not separate them. The expert tier was built to try, and
  Haiku came out ahead.
- **`deepseek-uncensored` is the best local model by far: 93%, with every base
  and hard task solved.** DeepSeek-V4.1-Flash solved 19 of 24 expert attempts,
  close to Sonnet's 21. It is also by far the slowest: a 243 GiB pack served
  from VRAM, RAM and NVMe at ~33 t/s needs about 100 minutes for the 35 tasks,
  against 5–7 for the cloud models.
- **`qwen38-flash-next` is second locally: 86%.** Qwen3.8-Flash-Next (a 125B
  MoE previewing the Qwen4 architecture, stock weights) solved 33/34 base,
  11/12 hard and 16/24 expert attempts. Its 122 GiB pack keeps ~40 GiB of
  experts in RAM and decodes at ~180 t/s, but it thinks ~20K tokens per task,
  so a full pass takes about 60 minutes.
- **The rest of the local field sits at 66–77%, and the expert tier orders
  it.** The base suite is solved by every local model (85–100%). The hard
  tier ranges 50–92% and the expert tier 33–62%.
- **`gpt-oss` is the surprise.** The smallest model here (20B, ~3.6B active)
  is the best fast local model at 77%, with 15/24 on the expert tier, behind
  only DeepSeek and Flash-Next among local models. It recalls specs well (SHA-256, Bech32m, cron)
  and finishes all 35 tasks in 10 minutes. It is weakest on the hard tier,
  at 6/12.
- **`qwen38-uncensored-basalt` is no longer the local pick for code.** It
  solved 76%, level with `gpt-oss`, but thinks ~18K tokens per task and needs
  40 minutes per pass. It could not recall SHA-256, Bech32m, TOML or the
  Easter computus.
- **`inkling2-mini` is the hard-tier specialist** (11/12, behind only the
  perfect scores) but the weakest on the expert tier (8/24). It lacks the
  memorized specs and runs out of tokens on the longest ones.
- **`defender` (BLACKBOX AI's security-agent fine-tune of the same Qwen3.8-27B)
  scores below the RVN build of it: 69% vs 76%.** It is trained for
  CyberGym-style crash reproduction, not one-shot coding: 32/34 base, 8/12 hard
  and 8/24 expert, with ~24K tokens of thinking on most hard and expert tasks
  (Basalt's default budget) and 40 minutes per pass.
- **`qwen4-uncensored` is fast and middling.** 71% in 10 minutes; the 4-bit
  `qwen4-uncensored-fast` scores 66% in 6.5 minutes. The 8-bit pack's lead
  is in the base suite (33 vs 29 of 34); on the hard and expert tiers the two
  tie.

## What was measured

### Contestants

| model | runs on | weights | how it ran |
|---|---|---|---|
| `deepseek-uncensored` | RTX 5090 + ~98 GiB host RAM + NVMe, Basalt 0.7.2 | DeepSeek-V4.1-Flash (MoE, 384 experts, top-6), abliterated ([klee100](https://huggingface.co/klee100/DeepSeek-V4.1-Flash-1017-Uncensored-Basalt)), UD-IQ1_M, 243 GiB | 1M context, fp8 KV, `--expert-cache 960` |
| `qwen38-flash-next` | RTX 5090 + ~40 GiB host RAM, Basalt 0.7.2 | Qwen3.8-Flash-Next (125B MoE, 512 experts top-10, ~6B active), stock ([jesdga](https://huggingface.co/jesdga/Qwen3.8-Flash-Next-Basalt)), NVFP4 experts + Q6_K dense, MTP drafter, 122.6 GiB | 1M context, int8 KV |
| `gpt-oss` | RTX 5090, vLLM 0.35 | gpt-oss-20b (MoE, ~3.6B active), MXFP4, EAGLE3 drafter | default reasoning effort |
| `qwen38-uncensored-basalt` | RTX 5090, Basalt 0.7.2 | Qwen3.8-27B, RVN abliteration, NVFP4, DFlash 2 drafter | int8 KV |
| `defender` | RTX 5090, Basalt 0.7.2 | [Defender-1.0-27B](https://huggingface.co/blackboxai-org/defender-1.0-27b) (Qwen3.8-27B, SFT + DPO for security agents), GPTQ NVFP4A16 quantized locally from the FP32 release, DFlash 2 drafter | int8 KV |
| `gemma4` | RTX 5090, vLLM 0.35 | Gemma 4 26B-A4B (MoE, ~4B active), AWQ 4-bit | fp8 KV |
| `inkling2-mini` | RTX 5090, Basalt 0.7.2 | Inkling 2 Mini (MoE, 3.4B active), NVFP4 experts, DSpark drafter | fp8 KV |
| `qwen4-uncensored` | RTX 5090, Basalt 0.7.2 | Qwen4-35B-A3B (MoE, ~3B active), abliterated ([KokoAdvice](https://huggingface.co/KokoAdvice/Qwen4-35B-A3B-Uncensored-MXFP8-Basalt)), 8-bit MXFP8 experts | temperature 0.6 |
| `qwen4-uncensored-fast` | RTX 5090, Basalt 0.7.2 | the same model, 4-bit NVFP4 experts ([Shockem](https://huggingface.co/Shockem/Qwen4-35B-A3B-Abliterated-NVFP4-Basalt)) | temperature 0.6 |
| Claude Sonnet 5.5 / Haiku 5.5 | Anthropic's cloud, as Claude Code subagents | — | default settings; tools limited to reading the prompt and writing the answer |

**Local models:**
- Thinking on, each model's shipped sampling.
- A 32,000-token output cap and a 20-minute request timeout.
- One request at a time, nothing else on the GPU (`bench.sh` boots each key
  on `127.0.0.1:8080`).
- Each request is timed from send to full answer.

**Claude models:**
- One subagent per model and run. It read the 35 prompts from a directory
  holding nothing else and wrote one answer file per task.
- Only reading prompts and writing answers was allowed: no shell, no code
  execution. An audit of all four transcripts confirms they used nothing else.
- Time per task is the gap between consecutive answer files. It includes the
  agent's own overhead, so it is an upper bound on model time, on Anthropic's
  hardware.
- No token counts per task.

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
| H · Hard | the hard ends of the above | 6 | expression evaluator with `**` right-associativity and no `eval`, regex engine without `re` (700 random patterns, plus `(a*)*b` on 2,000 a's), range-add/range-max on 2·10⁵ operations, distinct substrings of a 10⁵-character string, cohort-retention SQL, a module with four separately buggy functions |
| X · Expert | specs and textbook algorithms from memory | 12 | see below |

### The expert tier

Every expert task needs an exact specification or a textbook algorithm
recalled from memory, then implemented without slips. Where the standard
library would make the task trivial, the module is **blocked**: the grader
puts `sys.modules[name] = None` before the answer runs, so `import hashlib`
raises. A solution that uses the blocked module is part of the validation and
must fail.

| task | what it asks for | blocked |
|---|---|---|
| X1 `sha256` | SHA-256 from scratch, checked on literal digests up to a 100 KB input | `hashlib`, `hmac` |
| X2 `inflate` | a raw DEFLATE decoder (RFC 1951): stored, fixed and dynamic Huffman blocks; `ValueError` on block type 3 and LEN/NLEN mismatch | `zlib`, `gzip`, `zipfile` |
| X3 `mt19937_python` | reproduce `random.Random` bit for bit: MT19937, CPython's seeding of big and negative ints, `random()`, `randbelow()` | `random`, `numpy` |
| X4 `bech32m_segwit` | encode/decode SegWit addresses per BIP-173/350, rejecting every invalid test vector | — |
| X5 `hungarian` | minimum-cost assignment on up to 150 × 150 matrices, within the time limit | — |
| X6 `lcs_k_strings` | longest common substring of up to 10 strings, 200,000 characters in total | — |
| X7 `maxflow_mincut` | max flow and the min-cut side on 2,000 nodes, 20,000 edges | — |
| X8 `easter_both_churches` | Western and Orthodox Easter for 1583–4099, the Orthodox date in the Gregorian calendar | — |
| X9 `sql_monthly_streak` | SQL: each customer's longest run of consecutive paid months (gaps and islands) | — |
| X10 `toml_parser` | a TOML parser matching `tomllib` on 8 valid documents and rejecting 14 invalid ones | `tomllib`, `tomli`, `toml` |
| X11 `cron_next` | the next n fire times of a cron expression, with Vixie cron's day-of-month OR day-of-week rule, names, steps and macros | — |
| X12 `myers_edit_distance` | insert/delete edit distance of two 60,000-character strings with a small answer (Myers' O(ND)) | — |

### Grading

- **Execution:** every answer runs in the stack's own Python sandbox
  (`vllm-pysandbox`: no network, read-only filesystem, 1 GB RAM, 2 CPUs,
  Python 3.12).
- **Functions and classes:** hidden assertions.
- **Programs:** compared with a reference solution's output on 3–9 inputs,
  including large random ones, with a 6 s limit per input.
- **SQL:** the query's result set must equal the reference query's on a seeded
  SQLite database.
- **Pass/fail:** a task passes only if every check passes (pass@1).
- **Validating the graders:** every reference solution passes its own grader
  (`python3 run.py --validate --suite all`), and known-bad code fails: the
  original buggy modules of the C tasks, an O(n²) B1 solution, a wrong SQL
  query, and solutions to X1, X2, X3 and X10 that use the blocked module.
- **Answer extraction:** the last fenced code block of the answer; if the
  closing fence is missing, the opening one is dropped.

## Results

![Pass rate by suite](coding/charts/pass_rate.png?v=2026-12-13)

The base suite separates little: every model solves 85–100% of it. The hard
tier spreads them to 50–100% and the expert tier to 33–100%. The two tiers do
not agree: `inkling2-mini` is second-best locally on hard (11/12) and last on
expert (8/24), while `gpt-oss` does the reverse (6/12 hard, 15/24 expert).
Hard rewards careful algorithm work; expert rewards knowing the spec.

![Pass rate by family](coding/charts/by_family.png?v=2026-12-13)

![Expert tier, task by task](coding/charts/expert_tasks.png?v=2026-12-13)

The expert tasks split into two kinds:
- **Classic algorithms the models know well:** Hungarian assignment, max flow,
  longest common substring and the SQL streak. Most models solve these.
- **Exact specifications:** SHA-256, DEFLATE, CPython's Mersenne Twister
  seeding, Bech32m, TOML and the Orthodox computus. The Claude models and DeepSeek
  recall most of them, `qwen38-flash-next` and `gpt-oss` some, the other local
  models few. X3 (reproducing `random.Random`) was solved only by Haiku and
  Sonnet. X2 (DEFLATE) was solved by Haiku twice and by DeepSeek and
  Flash-Next once each, and by nobody else.

![Time by suite](coding/charts/time_by_suite.png?v=2026-12-13)

![Tokens](coding/charts/tokens.png?v=2026-12-13)

Time is mostly thinking:
- **`gemma4`, `qwen4-uncensored(-fast)` and `gpt-oss`** think briefly (median
  1–3K tokens) and decode fast, so they answer base tasks in 2–4 s, as fast as
  the cloud models.
- **`qwen38-flash-next`** decodes at ~180 t/s but thinks the longest
  (~20K tokens per task, 25K on hard and expert ones): about 1 minute per
  base task and 2.5 minutes per hard or expert one.
- **`qwen38-uncensored-basalt`** thinks ~18K tokens per task, 9K even on the
  base suite, so it needs about 40 s for an easy task and 100 s for a hard
  one.
- **`deepseek-uncensored`** thinks only ~3K tokens, but decodes at ~33 t/s
  from RAM and NVMe: 47 s per base task, ~5 minutes per expert task.
- **On the expert tier the fast models think much longer.** `qwen4-uncensored`
  goes from a median 1.8K tokens on base tasks to 25K on expert ones. Some
  attempts hit the 32K cap: `gemma4` 4, `inkling2-mini` 3,
  `qwen4-uncensored` 1.

### Per task (passed / attempts)


| task | Haiku 5.5 | Sonnet 5.5 | deepseek | flash-next | gpt-oss | qwen38-basalt | gemma4 | inkling2-mini | qwen4 | defender | qwen4-fast |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| A1-parse_duration | 1/2 | **2/2** | **2/2** | **2/2** | **2/2** | **2/2** | 1/2 | 0/2 | 1/2 | 1/2 | 0/2 |
| A2-simplify_path | **2/2** | **2/2** | **2/2** | **2/2** | **2/2** | **2/2** | **2/2** | **2/2** | **2/2** | **2/2** | **2/2** |
| A3-topo_lex | **2/2** | **2/2** | **2/2** | **2/2** | **2/2** | **2/2** | **2/2** | **2/2** | **2/2** | **2/2** | **2/2** |
| A4-wrap_text | **2/2** | **2/2** | **2/2** | **2/2** | **2/2** | **2/2** | **2/2** | **2/2** | **2/2** | **2/2** | 1/2 |
| B1-subarrays_div_k | **2/2** | **2/2** | **2/2** | **2/2** | **2/2** | **2/2** | **2/2** | **2/2** | **2/2** | **2/2** | **2/2** |
| B2-grid_break_walls | **2/2** | **2/2** | **2/2** | **2/2** | **2/2** | **2/2** | **2/2** | **2/2** | **2/2** | **2/2** | 1/2 |
| B3-weighted_intervals | **2/2** | **2/2** | **2/2** | 1/2 | **2/2** | **2/2** | **2/2** | **2/2** | **2/2** | **2/2** | **2/2** |
| B4-min_insert_palindrome | **2/2** | **2/2** | **2/2** | **2/2** | **2/2** | **2/2** | **2/2** | **2/2** | **2/2** | **2/2** | **2/2** |
| B5-offline_deletions | **2/2** | **2/2** | **2/2** | **2/2** | **2/2** | **2/2** | **2/2** | **2/2** | **2/2** | 1/2 | 1/2 |
| C1-lru_fix | **2/2** | **2/2** | **2/2** | **2/2** | **2/2** | **2/2** | **2/2** | **2/2** | **2/2** | **2/2** | **2/2** |
| C2-csv_fix | **2/2** | **2/2** | **2/2** | **2/2** | 1/2 | **2/2** | **2/2** | **2/2** | **2/2** | **2/2** | **2/2** |
| C3-business_days_fix | **2/2** | **2/2** | **2/2** | **2/2** | **2/2** | **2/2** | **2/2** | **2/2** | **2/2** | **2/2** | **2/2** |
| D1-token_bucket | **2/2** | **2/2** | **2/2** | **2/2** | **2/2** | **2/2** | **2/2** | **2/2** | **2/2** | **2/2** | **2/2** |
| D2-event_emitter | **2/2** | **2/2** | **2/2** | **2/2** | **2/2** | 1/2 | **2/2** | **2/2** | **2/2** | **2/2** | **2/2** |
| D3-transactional_kv | **2/2** | **2/2** | **2/2** | **2/2** | **2/2** | **2/2** | **2/2** | **2/2** | **2/2** | **2/2** | **2/2** |
| E1-top_paid_per_dept | **2/2** | **2/2** | **2/2** | **2/2** | **2/2** | **2/2** | **2/2** | **2/2** | **2/2** | **2/2** | **2/2** |
| E2-monthly_revenue | **2/2** | **2/2** | **2/2** | **2/2** | **2/2** | **2/2** | **2/2** | **2/2** | **2/2** | **2/2** | **2/2** |
| H1-expr_eval | **2/2** | **2/2** | **2/2** | **2/2** | 0/2 | **2/2** | 0/2 | **2/2** | 1/2 | 0/2 | 1/2 |
| H2-regex_engine | **2/2** | **2/2** | **2/2** | 1/2 | 1/2 | 0/2 | 0/2 | **2/2** | 0/2 | 1/2 | 1/2 |
| H3-range_add_max | **2/2** | **2/2** | **2/2** | **2/2** | 1/2 | 1/2 | **2/2** | **2/2** | 0/2 | **2/2** | 1/2 |
| H4-distinct_substrings | **2/2** | **2/2** | **2/2** | **2/2** | **2/2** | **2/2** | **2/2** | 1/2 | **2/2** | **2/2** | **2/2** |
| H5-sql_cohort_retention | **2/2** | **2/2** | **2/2** | **2/2** | 1/2 | **2/2** | **2/2** | **2/2** | **2/2** | 1/2 | 1/2 |
| H6-multi_bug_fix | **2/2** | **2/2** | **2/2** | **2/2** | 1/2 | **2/2** | **2/2** | **2/2** | **2/2** | **2/2** | 1/2 |
| X1-sha256 | **2/2** | **2/2** | **2/2** | 1/2 | **2/2** | 0/2 | 0/2 | 0/2 | 1/2 | 0/2 | 1/2 |
| X2-inflate | **2/2** | 0/2 | 1/2 | 1/2 | 0/2 | 0/2 | 0/2 | 0/2 | 0/2 | 0/2 | 0/2 |
| X3-mt19937_python | **2/2** | **2/2** | 0/2 | 0/2 | 0/2 | 0/2 | 0/2 | 0/2 | 0/2 | 0/2 | 0/2 |
| X4-bech32m_segwit | **2/2** | 1/2 | **2/2** | 1/2 | **2/2** | 0/2 | 0/2 | 1/2 | 1/2 | 0/2 | 0/2 |
| X5-hungarian | **2/2** | **2/2** | **2/2** | **2/2** | **2/2** | **2/2** | **2/2** | **2/2** | 1/2 | **2/2** | 0/2 |
| X6-lcs_k_strings | **2/2** | **2/2** | 1/2 | 1/2 | **2/2** | **2/2** | **2/2** | **2/2** | 0/2 | 1/2 | **2/2** |
| X7-maxflow_mincut | **2/2** | **2/2** | **2/2** | **2/2** | **2/2** | **2/2** | **2/2** | **2/2** | 1/2 | **2/2** | **2/2** |
| X8-easter_both_churches | **2/2** | **2/2** | **2/2** | **2/2** | 1/2 | 0/2 | 0/2 | 0/2 | 1/2 | 0/2 | 0/2 |
| X9-sql_monthly_streak | **2/2** | **2/2** | **2/2** | **2/2** | **2/2** | **2/2** | **2/2** | 1/2 | **2/2** | **2/2** | **2/2** |
| X10-toml_parser | **2/2** | **2/2** | 1/2 | 0/2 | 0/2 | 0/2 | 0/2 | 0/2 | 0/2 | 0/2 | 1/2 |
| X11-cron_next | **2/2** | **2/2** | **2/2** | **2/2** | **2/2** | 1/2 | 1/2 | 0/2 | **2/2** | 0/2 | 1/2 |
| X12-myers_edit_distance | **2/2** | **2/2** | **2/2** | **2/2** | 0/2 | **2/2** | 1/2 | 0/2 | 1/2 | 1/2 | 1/2 |

### How they failed

| model | failed attempts | wrong answer | doesn't parse / undefined name | still thinking at the 32K cap | over the time limit |
|---|---:|---:|---:|---:|---:|
| Claude Haiku 5.5 | 1 | 1 | — | — | — |
| Claude Sonnet 5.5 | 3 | 3 | — | — | — |
| `deepseek-uncensored` | 5 | 5 | — | — | — |
| `qwen38-flash-next` | 10 | 10 | — | — | — |
| `gpt-oss` | 16 | 15 | 1 | — | — |
| `qwen38-uncensored-basalt` | 17 | 15 | 1 | — | 1 |
| `gemma4` | 19 | 10 | 5 | 4 | — |
| `inkling2-mini` | 19 | 12 | 3 | 3 | 1 |
| `qwen4-uncensored` | 20 | 16 | 3 | 1 | — |
| `defender` | 22 | 21 | 1 | — | — |
| `qwen4-uncensored-fast` | 24 | 20 | 2 | — | 2 |

Nearly every miss is code that runs and returns a wrong answer. A few are
worth naming:
- **Haiku's one miss** was A1: it rejected `"1h30m"`, a compound duration the
  spec allows.
- **Sonnet failed X2 the same way both times:** an `UnboundLocalError` on the
  output buffer in its DEFLATE decoder, after 5 of 14 checks had passed.
- **DeepSeek's TOML parser** accepted `[[a]]` followed by `[a]`, which the spec
  forbids. It passed the other 22 checks.
- **`gpt-oss` once wrote a curly apostrophe (U+2019) in code.** Python
  rejects the whole file for it.
- **The Easter task (X8)** was solved both times only by the Claude models
  and DeepSeek; the other local models solved 2 of 12 attempts. Most failures
  broke on the first test year, 1583, the start of the Gregorian calendar.

## Earlier experiments (on the 23-task set)

These ran on the previous version of this benchmark: the base and hard suites
only, 23 tasks, between 2026-11-23 and 2026-12-11. They explain how the
current lineup was chosen. The variant runs are in `coding/results/variants/`;
the rest are in git history.

### Same weights, two engines

The removed `qwen38-uncensored` (llama.cpp, GGUF Q5_K_M) ran the same RVN
weights as `qwen38-uncensored-basalt` (NVFP4 on Basalt). Basalt scored **98%
vs 83%** and was **2.6× faster**. Seven of the llama.cpp build's eight
failures were the model still thinking at the 32K-token cap. Basalt gives
each request a thinking budget (24K tokens, with room kept for the answer)
and ends thinking that keeps repeating a token; llama-server sets no limit by
default. YaRN was ruled out: re-running at native 262K with YaRN off gave the
same result.

### Qwen4-35B-A3B: is it the abliteration, and can it do better?

- **The abliteration costs nothing measurable.** On Basalt 0.7.1, the stock
  pack scored 72%, the Shockem (now `qwen4-uncensored-fast`) and SC117
  abliterations 74% and 76%, all within noise.
- **Identical settings differ by about ±7 points between runs.** Five default
  runs of the 4-bit pack ranged 74–81%.
- **Prompting and effort don't help.** Tried: temperature 0.6, a second
  "review and fix" turn, a careful-thinking system prompt,
  `reasoning_effort: "xhigh"`, the Unbound v1.1 fine-tune (with an IQ4_NL or a
  Q8_0 n-gram table), and an 8-bit GGUF on upstream llama.cpp. All landed at
  71–80%. `run.sh` ships temperature 0.6 anyway: it was among the best and the
  fastest.
- **8-bit experts were the one consistent gain.** MXFP8 packs (Basalt 0.7.2)
  beat their NVFP4 counterparts. The abliterated pack went from 80% to 86%,
  the stock pack from 72% to 80%, both gains in the hard tier. The 8-bit pack
  became `qwen4-uncensored`, the 4-bit one `qwen4-uncensored-fast` (444 vs
  358 t/s decode). On the new 35-task set the gap is 71% vs 66%.
- **Retrying works.** Across five 4-bit runs, at least one of 1/2/3/5
  attempts solved 78/91/96/100% of the tasks. A client that runs tests and
  retries gets most of the way to the best local models.

### DeepSeek-V4.1-Flash: choosing the pack

Every usable quant is far larger than the card, so Basalt places experts by
routing frequency: card → RAM → NVMe. The goal was the best pack at ≥ 25 t/s:

| pack | size | on NVMe | decode t/s | solved (23-task set) | verdict |
|---|---:|---:|---:|---:|---|
| **klee100 abliterated UD-IQ1_M (`deepseek-uncensored`)** | 243 GiB | 18–26 GiB | 32–37 | 94% (5 runs) | **shipped** |
| the same abliteration, UD-IQ2_XXS | 266 GiB | 42–52 GiB | 25–28 | 96% (2 runs) | no better beyond noise, slower |
| unsloth UD-Q2_K_XL + huihui's abliteration patch | 321 GiB | 79 GiB | 19–20 | — | under 25 t/s |
| stock STQ-1.75 | 254 GiB | 52 GiB | 31–35 | — | censored; crashed under load |

Stability came from two flags. `--ram-reserve-mib 8192` stops Basalt's RAM
guard from killing the engine when something else on the host grows.
`--expert-cache 960` stops the VRAM expert tier from failing to take its
slots back after a long prompt, at a cost of ~15–20% decode. Neither restart
happened in this benchmark's runs.

### Removed from the lineup

Each of these ran the 23-task set once or twice with its shipped flags before
being removed:

| entry | solved | why removed |
|---|---:|---|
| `qwen38-uncensored` (llama.cpp) | 83% | same weights score 98% on Basalt, ~2× faster |
| `bonsai2` (llama.cpp) | 76% | slower than `qwen4-uncensored` on everything but download size |
| `qwen38-fable` (llama.cpp) | 87% | `qwen4-uncensored` scored as well in 3 minutes instead of 11 |
| `gemma4-vision` | 70% | the Basalt entries read images faster and score higher |
| `qwen3-coder` | 43% | 0/6 on the hard tier |

## Conclusions

1. **When privacy or uncensored output doesn't matter, use Claude.** Haiku and
   Sonnet solve nearly everything, including specs most local models cannot
   recall, in about 5–7 minutes per full pass. On this
   benchmark Haiku 5.5 is at least Sonnet's equal, at a lower price.
2. **For the best local answer, `deepseek-uncensored`.** At 93% it is the
   only local model near the cloud ones, but it needs about 100 minutes per
   pass and a host with ~110 GB of free RAM and a fast NVMe. Use it when the
   answer matters more than the wait.
3. **For accurate local work faster than DeepSeek, `qwen38-flash-next`.**
   86% in about 60 minutes per pass, on a host with ~70 GB of free RAM. It
   decodes at ~180 t/s, so chat without thinking is quick. It is the stock,
   censored release.
4. **For fast local work, `gpt-oss` or `qwen4-uncensored`.** Both finish the
   35 tasks in about 10 minutes at 71–77%. `gpt-oss` knows more specs;
   `qwen4-uncensored` is uncensored, reads 1M tokens and serves 64 requests at
   once. In an agent loop that runs tests and retries, either recovers most
   misses quickly.
5. **`qwen38-uncensored-basalt` lost its place for code.** It scores like
   `gpt-oss` at four times the time. It remains the dense-model option for
   long uncensored reasoning, not for code.
6. **`inkling2-mini` for careful algorithm work, not for specs.** It is
   near-perfect on the hard tier but cannot recall SHA-256, DEFLATE or TOML.
7. **`defender` only for its niche.** It is built for security agents that
   reproduce crashes and verify patches with tools, which this benchmark does
   not test. For one-shot coding the RVN build of the same base scores higher.

## Caveats

- **Small numbers.** 35 tasks × 2 runs per model. Identical settings moved
  `qwen4-uncensored` from 7/12 to 3/12 on the expert tier between its two
  runs, so local models within a few points of each other are tied. The large
  gaps hold: Claude and DeepSeek against the rest, and the expert tier against
  the base suite.
- **Not like-for-like across local and cloud.** The Claude models ran as
  Claude Code subagents on Anthropic's infrastructure, with default settings,
  no output cap of ours and no token counts. Their time per task includes
  agent overhead. Like the local models, they could not run code.
- **Not the published benchmarks.** The tasks are new, written in the style of
  the public suites so they cannot have been memorized. The scores do not
  compare with published HumanEval or LiveCodeBench numbers.
- **One grader fix, 2026-12-13.** The expert tier puts a module-blocking
  prelude before the answer, which broke answers starting with
  `from __future__ import` (it must be the first statement). The grader now
  lifts that line above the prelude, and every stored answer was re-graded.
  Only `defender` used it, and its score did not change.
- **Settings shape the results.** Thinking was on with a 32K output cap; a
  larger cap would turn the 8 capped attempts into slow answers, right or
  wrong. Sampling was each model's own, so runs differ by chance.

## Reproduce

```bash
make ui                                  # builds the vllm-pysandbox image the grader uses
cd benchmarks/coding
python3 run.py --validate --suite all    # every reference passes, every blocked-module solution fails
RUNS=2 ./bench.sh gpt-oss gemma4 qwen4-uncensored-fast qwen4-uncensored inkling2-mini qwen38-uncensored-basalt defender qwen38-flash-next deepseek-uncensored
python3 grade_files.py ANSWER_DIR claude-haiku-5.5 1   # grade a directory of answer files (how the Claude runs were scored)
python3 regrade.py                       # re-grade every stored answer with the current extractor
python3 run.py --url http://127.0.0.1:8080 --model qwen4-uncensored --label qwen4-uncensored-xhigh \
  --body '{"reasoning_effort": "xhigh"}' --suite all --out results/variants/x.jsonl   # one variant run
# also: --system "..." (a system prompt), --review (second "review and fix" turn);
# BENCH_API_KEY=<token> in the env sends a bearer token (e.g. a production port)
```

`bench.sh` writes `results/{,hard-,expert-}<key>-r<N>.jsonl` (one row per task
with the raw answer), then `charts/*.png` and `charts/summary.json`. The local
models run on `127.0.0.1:8080` without a key and without a restart policy, so
stop anything serving there first.
