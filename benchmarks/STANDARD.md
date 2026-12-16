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

Runs pending.
