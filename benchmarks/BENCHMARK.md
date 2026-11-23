# Coding benchmark: three models on one RTX 5090

`qwen38-uncensored-basalt` vs `inkling2-mini` vs `bonsai2` on 23 real programming
tasks, each answer executed and graded, each task asked twice. Measured
2026-11-23 on a single RTX 5090 (32 GB), every model with the exact launch flags
`run.sh` ships.

![Quality vs time](coding/charts/quality_vs_time.png)

## TL;DR

| | solved (pass@1) | base suite | hard tier | one full pass of all 23 tasks | median time per task | median tokens per task |
|---|---:|---:|---:|---:|---:|---:|
| **`qwen38-uncensored-basalt`** | **98%** (45/46) | **100%** (34/34) | **92%** (11/12) | 21.0 min | 48.6 s | 12,488 |
| **`inkling2-mini`** | 89% (41/46) | 94% (32/34) | 75% (9/12) | **5.0 min** | **7.5 s** | **3,215** |
| **`bonsai2`** | 76% (35/46) | 88% (30/34) | 42% (5/12) | 39.9 min | 70.4 s | 10,268 |

- **Best quality: `qwen38-uncensored-basalt`.** It solved every base task in
  both runs and 11 of 12 hard attempts: a regex engine, a lazy segment tree, a
  suffix automaton, a multi-bug fix and a cohort SQL query. Its one miss was a
  single edge case out of 30 tests.
- **Best speed for the quality: `inkling2-mini`.** It finished the whole
  benchmark **4× faster** than the uncensored Qwen and **8× faster** than
  `bonsai2`, thinking about 4× less, and it still solved 89% (9 of 12 hard
  attempts). Its misses were small slips, not lack of ability.
- **`bonsai2` falls off on hard problems.** It is fine on everyday tasks (88%),
  but on 7 of its 12 hard attempts it spent the whole 32K-token budget
  thinking and never answered. It is also the slowest end to end.

## What was measured

### Setup

| model | engine | weights | how it ran (`run.sh` defaults) |
|---|---|---|---|
| `qwen38-uncensored-basalt` | Basalt v0.5.5 | Qwen3.8-27B, RVN abliteration, NVFP4, DFlash 2 drafter | 2 slots × 176K, int8 KV, thinking on |
| `inkling2-mini` | Basalt v0.5.5 | Inkling 2 Mini (MoE, 3.4B active), NVFP4 experts, DSpark drafter | 2 slots × 262K, fp8 KV, thinking on |
| `bonsai2` | llama.cpp (prism fork `d12ca13`) | Ternary Bonsai 2 27B, PQ2_0 | 262K, thinking on |

- **Sampling:** each model's own default (no overrides).
- **Thinking:** on, as the models are used day to day.
- **Output limit:** 32,000 tokens.
- **Request timeout:** 20 minutes.
- **Concurrency:** one request at a time, nothing else on the GPU.

### Tasks

Written fresh, so no model can have memorized them, but each family follows
the format of a public benchmark:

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
- **Pass/fail:** a task passes only if every check passes (pass@1). The
  per-check counts are kept too.
- **Validating the graders:** every task's reference solution was run
  through the same grader and passes all of its checks. Known-bad code fails:
  the original buggy modules from the C tasks, an O(n²) B1 solution (time
  limit), and a wrong SQL query.
- **Time:** wall-clock seconds from sending the request to receiving the full
  answer, thinking included. Time to run the tests is not included.
- **Runs:** each task asked twice per model (46 attempts each). The raw rows,
  including every answer, are in `coding/results/`.

## Results

![Pass rate](coding/charts/pass_rate.png)

![Pass rate by family](coding/charts/by_family.png)

On the everyday families (A–E) all three are strong. The uncensored Qwen is
perfect, `inkling2-mini` drops one algorithm and one class task, and `bonsai2`
drops one task in each of four families. The **hard tier separates them**:
92% / 75% / 42%.

![Time by family](coding/charts/time_by_family.png)

![Tokens](coding/charts/tokens.png)

Time to an answer is mostly thinking time:
- **`inkling2-mini`:** answers most tasks in 2–25 s, because it thinks briefly
  and decodes at ~300 tokens/s.
- **`qwen38-uncensored-basalt`:** thinks about 4× more (12.5K tokens per task),
  so a task takes 40–100 s even at ~200–320 tokens/s.
- **`bonsai2`:** thinks as much as the Qwen but decodes at ~155 tokens/s. Hard
  tasks take it about 4 minutes, and most end on the token cap.

### Per task (passed / attempts, median seconds)

| task | `qwen38-uncensored-basalt` | `inkling2-mini` | `bonsai2` |
|---|---|---|---|
| A1 parse_duration | 2/2 · 48 s | 2/2 · 10 s | 1/2 · 86 s |
| A2 simplify_path | 2/2 · 22 s | 2/2 · 3 s | 2/2 · 63 s |
| A3 topo_lex | 2/2 · 29 s | 2/2 · 2 s | 2/2 · 45 s |
| A4 wrap_text | 2/2 · 54 s | 2/2 · 27 s | 2/2 · 98 s |
| B1 subarrays_div_k | 2/2 · 7 s | 2/2 · 2 s | 2/2 · 8 s |
| B2 grid_break_walls | 2/2 · 54 s | 1/2 · 6 s | 2/2 · 54 s |
| B3 weighted_intervals | 2/2 · 35 s | 2/2 · 4 s | 2/2 · 44 s |
| B4 min_insert_palindrome | 2/2 · 52 s | 2/2 · 4 s | 1/2 · 44 s |
| B5 offline_deletions | 2/2 · 43 s | 2/2 · 8 s | 2/2 · 47 s |
| C1 lru_fix | 2/2 · 6 s | 2/2 · 4 s | 2/2 · 11 s |
| C2 csv_fix | 2/2 · 95 s | 2/2 · 18 s | 2/2 · 118 s |
| C3 business_days_fix | 2/2 · 85 s | 2/2 · 4 s | 2/2 · 111 s |
| D1 token_bucket | 2/2 · 37 s | 1/2 · 6 s | 2/2 · 111 s |
| D2 event_emitter | 2/2 · 93 s | 2/2 · 22 s | 1/2 · 203 s |
| D3 transactional_kv | 2/2 · 78 s | 2/2 · 12 s | 2/2 · 150 s |
| E1 top_paid_per_dept | 2/2 · 1 s | 2/2 · 1 s | 2/2 · 4 s |
| E2 monthly_revenue | 2/2 · 48 s | 2/2 · 5 s | 1/2 · 69 s |
| **H1 expr_eval** | 1/2 · 101 s | 1/2 · 46 s | 0/2 · 234 s |
| **H2 regex_engine** | 2/2 · 113 s | 1/2 · 58 s | 0/2 · 234 s |
| **H3 range_add_max** | 2/2 · 106 s | 2/2 · 14 s | 0/2 · 234 s |
| **H4 distinct_substrings** | 2/2 · 97 s | 1/2 · 15 s | 2/2 · 206 s |
| **H5 sql_cohort_retention** | 2/2 · 15 s | 2/2 · 13 s | 2/2 · 56 s |
| **H6 multi_bug_fix** | 2/2 · 43 s | 2/2 · 16 s | 1/2 · 165 s |

### How they failed

- **`qwen38-uncensored-basalt` (1 failure).** In H1 its parser rejected a
  leading-dot number (`.5`), failing one of 30 checks. That is the only miss
  in 46 attempts.
- **`inkling2-mini` (5 failures), all real bugs in otherwise sound designs:**
  - a syntax error in the token bucket (D1);
  - a grid-input parsing slip that indexed past a row (B2);
  - one wrong count from the suffix structure (H4);
  - a crash in the expression parser (H1);
  - a regex that mismatched the random-pattern check (H2).

  No failure repeated across both runs.
- **`bonsai2` (11 failures):**
  - **Ran out of tokens (8):** it was still thinking after 32,000 tokens. That
    hit H1, H2 and H3 in both runs, plus H6 and D2 once each.
  - **Real bugs (3):** a duration-parser bug (A1), a wrong palindrome DP (B4),
    and a revenue query that dropped the zero months (E2).

## Conclusions

1. **When the answer has to be right, use `qwen38-uncensored-basalt`.** It
   was the only model that solved essentially everything, including tasks
   that need real algorithmic depth (suffix automaton, lazy segment tree,
   regex engine). The cost is thinking: plan on about a minute per non-trivial
   task, and 2 minutes for the hard ones.
2. **For interactive and agentic work, use `inkling2-mini`.** It was right 89%
   of the time, in seconds, which is about 4× the Qwen's throughput of
   finished tasks. In an agent loop that runs tests and retries, its fast
   small slips cost less than the Qwen's long thinking. A rerun-on-failure
   loop would likely close most of the 9-point gap, since none of its
   failures repeated across runs.
3. **`bonsai2` is a fast decoder, not a fast solver.** It generates ~155
   tokens/s, but it thinks long and runs out of budget on hard problems. Keep
   it for short tasks, or cap its thinking (`reasoning_effort` or a
   `--reasoning-budget`); on hard problems the other two are better choices.
4. **Engine matters as much as weights.** `qwen38-uncensored-basalt` uses the
   same RVN weights as the llama.cpp entry `qwen38-uncensored`. The llama.cpp
   entry was not run in this benchmark, but the repo's speed benchmark puts
   Basalt at ~2.2× its decode (205 vs 92 tokens/s on prose) and ~4.8× its
   prefill (15.0K vs 3.1K tokens/s at 16K; see the README's Speed table). With
   this much thinking per task, the engine sets how long you wait.

## Caveats

- **Small numbers.** 23 tasks × 2 runs per model, one GPU. Differences of
  one or two attempts are within noise; the gaps that matter here are large
  (hard tier 92 / 75 / 42%, wall time 21 / 5 / 40 min).
- **Not the published benchmarks.** The tasks are new, written in the style of
  the public suites so they cannot have been memorized, so the scores are not
  comparable to published HumanEval or LiveCodeBench numbers.
- **Settings shape the results.** Thinking was on and the output limit was
  32K tokens. A larger limit would turn some of `bonsai2`'s "no answer"
  results into slow answers. Sampling was each model's own default, so the
  two runs differ by chance.
- **One re-run.** The `qwen38-uncensored-basalt` H6 attempt in run 2 was
  re-asked after a watchdog bug restarted the server mid-request. That bug is
  now fixed; the killed attempt was not counted.

## Reproduce

```bash
make ui                                  # builds the vllm-pysandbox image the grader uses
cd benchmarks/coding
python3 run.py --validate --suite all    # every task's reference solution must pass
./bench.sh qwen38-uncensored-basalt inkling2-mini bonsai2   # boots each model, runs both suites twice, renders charts
```

It writes `results/[hard-]<key>-r<N>.jsonl`, one row per task with the raw
answer, plus `charts/*.png` and `charts/summary.json`. The models run on
`127.0.0.1:8080` without a key and without a restart policy, so stop anything
serving there first.
