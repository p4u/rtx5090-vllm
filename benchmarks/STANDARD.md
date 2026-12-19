# Standard benchmarks

Four published benchmarks run through the UK AISI
[Inspect](https://inspect.aisi.org.uk/) framework (`inspect-ai` 0.3.298,
`inspect-evals` 0.30.0, pinned in `standard/uv.lock`), so every served model is
scored the same way and the numbers are comparable across models.

| Benchmark | Measures | Sample |
|---|---|---|
| CyberMetric-500 | cybersecurity knowledge (multiple choice) | all 500 |
| BFCL | function calling, single-turn AST: simple, multiple, parallel, parallel-multiple, plus the `live_*` variants | 400, seeded, equal per category (60 each; `live_parallel` 16 and `live_parallel_multiple` 24, all they have) |
| MMLU-Pro | broad knowledge and reasoning, 10 options | 300, seeded, proportional per subject |
| BigCodeBench-Hard | code generation with library calls, tests run in Inspect's docker sandbox | the 148 hard task ids (`standard/bigcodebench_hard_ids.json`) |

The sampling seed is fixed (`SEED`, default 1234), so every model sees the same
questions. BFCL keeps `simple_python` only (no Java/JavaScript) and samples
categories equally, not by size: proportionally, `live_multiple` would take 179
of 400 and the parallel-call `live_*` categories 3–4 each. Its overall score is
therefore not comparable to the BFCL leaderboard's weighting; compare the
per-category numbers. BigCodeBench uses inspect-evals' pinned
v0.1.2 prompts for the hard ids.

## Thinking is off

Every run disables reasoning: `enable_thinking: false` plus
`chat_template_kwargs.enable_thinking: false` in the request body, and for
`gpt-oss`, which vLLM cannot fully switch off, `reasoning_effort: "low"`. The mode
is recorded per result. This keeps the suite light (max 4096 output tokens,
4 parallel requests; `MAX_CONN` changes it) but **scores are lower than the
model-card numbers, which usually use thinking**. Compare models with each
other here, not with their cards. Temperature is each model's shipped default.

## Run

```bash
make bench-standard KEYS="qwen4-uncensored gpt-oss"
make bench-standard KEYS=qwen4-uncensored-fast TASKS=cybermetric,bfcl LIMIT=5   # smoke test
```

Needs `uv` and docker. Each key is booted via `run.sh` on `127.0.0.1:8080`, run,
and stopped; BigCodeBench pulls its sandbox image on first use. Inspect logs go
to `standard/logs/` (gitignored); `standard/results/<key>.json` holds accuracy,
stderr, n, per-category accuracy, mode, versions, date, wall time and tokens.
Charts (`standard/charts/standard.png`, `summary.json`) render in the
`vllm-pysandbox` image (`make ui` builds it). Do not commit `LIMIT` smoke results.

## Results

Accuracy % ± standard error, thinking off, run 2026-12-17 (Basalt 0.7.2;
`gemma4-uncensored` on its pinned build; `muse-uncensored` 2026-12-19 on
0.10.0). Sorted by the plain mean of the four.

| model | CyberMetric | BFCL | MMLU-Pro | BigCodeBench-Hard | mean |
|---|---:|---:|---:|---:|---:|
| `deepseek-uncensored` | 94.4 ±1.0 | 76.2 ±2.1 | 81.0 ±2.3 | 37.8 ±4.0 | 72.4 |
| `qwen38-flash-next` | 95.4 ±0.9 | 70.5 ±2.3 | 83.0 ±2.2 | 37.2 ±4.0 | 71.5 |
| `inkling2-mini` | 94.8 ±1.0 | 73.5 ±2.2 | 81.0 ±2.3 | 36.5 ±4.0 | 71.4 |
| `gemma4-uncensored` | 95.6 ±0.9 | 76.8 ±2.1 | 80.7 ±2.3 | 32.4 ±3.9 | 71.4 |
| `qwen4-uncensored-fast` | 94.6 ±1.0 | 72.0 ±2.2 | 80.7 ±2.3 | 35.1 ±3.9 | 70.6 |
| `qwen38-uncensored-basalt` | 93.2 ±1.1 | 75.5 ±2.2 | 78.3 ±2.4 | 33.1 ±3.9 | 70.0 |
| `qwen4-uncensored` | 93.8 ±1.1 | 71.8 ±2.3 | 80.7 ±2.3 | 32.4 ±3.9 | 69.7 |
| `defender` | 91.4 ±1.3 | 73.8 ±2.2 | 78.7 ±2.4 | 34.5 ±3.9 | 69.6 |
| `gpt-oss` | 90.6 ±1.3 | 47.5 ±2.5 | 64.3 ±2.8 | 31.1 ±3.8 | 58.4 |
| `muse-uncensored` | 64.4 ±2.1 | 52.5 ±2.5 | 75.3 ±2.5 | 31.8 ±3.8 | 56.0 |

Measured, not in the lineup:

| model | CyberMetric | BFCL | MMLU-Pro | BigCodeBench-Hard | note |
|---|---:|---:|---:|---:|---|
| `gemma4` | 95.8 ±0.9 | 78.0 ±2.1 | 82.7 ±2.2 | 35.8 ±4.0 | stock Gemma 4 AWQ on vLLM; replaced by `gemma4-uncensored` |
| `gemma4-heretic` | 96.0 ±0.9 | 69.0 ±2.3 | 82.0 ±2.2 | 37.2 ±4.0 | coder3101 Heretic on Basalt 0.7.2, whose tool-call bug cost it BFCL; not picked (11/100 refusals vs 3/100) |
| `deepseek-1214` | 95.4 ±0.9 | 71.8 ±2.3 | 84.3 ±2.1 | 31.8 ±3.8 | DeepSeek-V4.1-Flash-1214 UD-IQ2_XXS; a split with the current pack at 28 t/s; not picked |

Reading it:

- **Most gaps are noise.** Standard errors are ~1 point on CyberMetric, ~2 on
  BFCL and MMLU-Pro and ~4 on BigCodeBench-Hard. Apart from `gpt-oss`, the
  lineup sits within a few points; pick by speed, context and refusals first.
- **`gpt-oss` cannot call tools in parallel.** It returns one call per turn,
  so BFCL's four parallel categories score 0 (68–92% on the single-call ones).
- **`muse-uncensored`'s low scores are format and engine artefacts, not
  knowledge** (Basalt 0.10.0, 2026-12-19). It often answers `ANSWER: $A`,
  copying the prompt's `$LETTER` placeholder, which the scorer rejects: counting
  those letters, CyberMetric is 95.2 and MMLU-Pro 82.3. BFCL's parallel
  categories score 0 because Inspect marks its tools `strict`, which forces
  0.10.0's tool grammar, and that grammar admits one call per turn for this
  model (without strict tools the entry's `--no-grammar` returns every call);
  its single-call categories average 87.5, the best here.
- **8-bit vs 4-bit Qwen4 is a tie** (`qwen4-uncensored` vs `-fast`).
- **Thinking off** favours models that answer well without it and understates
  the long thinkers (`deepseek-uncensored`, `qwen38-flash-next`).
- **Engine bugs show up here.** Basalt 0.7.2 dropped Gemma 4 tool calls with
  array arguments (35 empty BFCL answers); the fixed build lifted
  `gemma4-uncensored` from 71.3 to 76.8. Check the per-category numbers in
  `standard/results/<key>.json` when a score looks off.
