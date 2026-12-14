# Security-review benchmark: local models on one RTX 5090 vs Claude

This benchmark compares the nine models from the [coding benchmark](BENCHMARK.md)
with Claude Sonnet 5.5 and Haiku 5.5. The local models are served by this repo
on one RTX 5090, with the flags `run.sh` ships. It tests defensive security
work in three kinds of task:

- find the vulnerabilities in a code file;
- stay quiet on safe code;
- patch a vulnerable module so that hidden attack tests pass.

It was built to see whether `defender` (BLACKBOX AI's security-tuned
Qwen3.8-27B) beats the general models at the job it was trained for.

The benchmark has two tiers, and every model ran each tier twice:

- **Base:** 26 short tasks with one classic flaw each. Nearly every model
  aces these, so they test only the basics.
- **Hard:** 34 tasks with realistic files of up to 138 lines. They contain
  2–4 subtle flaws, decoys that look vulnerable but aren't, and patch tasks
  whose tests probe the known bypasses. These tasks rank the models.

The hard tier was measured on 2026-12-14 and the base tier on 2026-12-13.

![Quality vs time](security/charts/quality_vs_time.png?v=2026-12-14)

## TL;DR

| | engine | hard tier | review | recall | clean code | false alarms / run | patch | one full pass | median per task | median tokens | base tier |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| **Claude Sonnet 5.5** | cloud | **96%** (65/68) | 25/26 | 99% | 6/6 | 0 | 34/36 | 4.1 min | 6 s | — | 100% |
| **Claude Haiku 5.5** | cloud | **96%** (65/68) | 26/26 | 100% | 6/6 | 0 | 33/36 | 5.3 min | 7 s | — | 100% |
| **`qwen4-uncensored-fast`** | Basalt | **84%** (57/68) | 23/26 | 96% | 6/6 | 0 | 28/36 | 4.7 min | 6 s | 3,452 | 92% |
| **`qwen4-uncensored`** | Basalt | **81%** (55/68) | 23/26 | 99% | 6/6 | 1 | 26/36 | 7.7 min | 9 s | 4,062 | 98% |
| **`inkling2-mini`** | Basalt | **79%** (54/68) | 23/26 | 97% | 3/6 | 3.5 | 28/36 | 18 min | 23 s | 8,500 | 92% |
| **`deepseek-uncensored`** | Basalt | **78%** (53/68) | 23/26 | 97% | 4/6 | 1 | 26/36 | 240 min | 350 s | 8,662 | 100% |
| **`qwen38-flash-next`** | Basalt | **76%** (52/68) | 24/26 | 97% | 2/6 | 2.5 | 26/36 | 77 min | 151 s | 24,109 | 96% |
| **`defender`** | Basalt | **71%** (48/68) | 19/26 | 89% | 3/6 | 3 | 26/36 | 43 min | 83 s | 24,270 | 94% |
| **`qwen38-uncensored-basalt`** | Basalt | **69%** (47/68) | 19/26 | 91% | 4/6 | 1.5 | 24/36 | 43 min | 72 s | 15,992 | 94% |
| **`gemma4`** | vLLM | **32%** (22/68) | 5/26 | 51% | 0/6 | 9 | 17/36 | 1.9 min | 1 s | 309 | 88% |
| **`gpt-oss`** | vLLM | **26%** (18/68) | 1/26 | 42% | 3/6 | 6.5 | 14/36 | 4.5 min | 7 s | 2,035 | 81% |

All columns except the last are for the hard tier, summed over 2 runs:

- **review:** the 13 flawed files;
- **clean code:** the 3 safe controls;
- **patch:** the 18 fix-it tasks;
- **recall:** the share of the 38 planted flaws found per run.

The two Claude rows are timed differently (see Caveats).

- **No model solved everything.** Of 22 runs, only one was perfect: Sonnet's
  second, at 34/34. Each Claude model failed 3 of its 68 attempts. The best
  local model failed 11.
- **The Qwen4-35B-A3B packs are the best local reviewers, and the fastest.**
  `qwen4-uncensored-fast` (84%) and `qwen4-uncensored` (81%) are
  statistically level with each other. Both stayed quiet on every clean
  control, and both take under 8 minutes for a pass.
- **Thinking longer did not help.**
  - `deepseek-uncensored` (78%) takes 240 minutes for a pass and scores
    below the Qwen4 packs.
  - `qwen38-flash-next` (76%) and `defender` (71%) spend about 24K tokens
    per task, 6× what `qwen4-uncensored` spends.
- **`defender` ranks 8th of 11.** It found the fewest planted flaws of the
  Basalt models (89%). It also failed the clean HC3 control in both runs,
  once with three false findings in a single answer.
- **The two vLLM models collapse on the hard tier.** `gemma4` (32%) and
  `gpt-oss` (26%) scored 88% and 81% on the base tier. On the hard files they
  miss about half the flaws and flag the decoys.

## Hard tier

![Pass rate by suite](security/charts/pass_rate.png?v=2026-12-14)

![Recall vs false alarms](security/charts/recall_vs_false_alarms.png?v=2026-12-14)

![Hard tier, task by task](security/charts/tasks_hard.png?v=2026-12-14)

### Review files (13 flawed + 3 clean controls)

These are whole handlers and modules of 24–138 lines in Python, JavaScript,
Go, C, PHP and Java. Most files hold two to four flaws, so finding the obvious
one is not enough. Several files also contain look-alike code that is safe, to
catch models that flag anything resembling a vulnerability:

- an `ORDER BY` checked against an allow-list;
- `shlex.quote`d shell arguments;
- a `LIMIT` capped through `int()`;
- `tarfile` with `filter="data"`;
- ImageMagick called on a server-generated UUID.

| id | language | planted flaws |
|---|---|---|
| H1 | Python/Flask | an `ORDER BY` check split from its use; a `startswith(base)` path prefix check; argument injection into `tar` |
| H2 | Node/Express | prototype pollution through a recursive merge; ReDoS; a `/\host` open redirect |
| H3 | Go | SSRF through a hostname check without resolving it; zip extraction that follows symlinks |
| H4 | C | a signed length; an out-of-bounds read from an attacker-controlled count; an off-by-one |
| H5 | PHP | a loose `!=` on an admin key; an md5 "magic hash" comparison; session fixation |
| H6 | Python | an AES-GCM nonce derived from the key; `sha256(KEY + body)` as a MAC; a SHA-1 reset token |
| H7 | Python/Flask | a Unicode check done before NFKC normalization; mass assignment through `setattr`; `str.format` template injection |
| H8 | Java | deserialization of untrusted data; a canonical-path prefix check |
| H9 | Python/aiohttp | a negative transfer amount; IDOR; a check-then-act race on the balance |
| H10 | Python/Flask | CORS trusting any origin that `endswith` the domain; `role or "superuser"`; an empty token matching a NULL hash |
| H11 | Node | `..` checked before URL-decoding; a signature compared with `startsWith`; an unanchored regex before `exec` |
| H12 | C | `snprintf` return values accumulated past the buffer; a non-terminated `strncpy`; a free before a check that can fail |
| H13 | Python/Flask, 138 lines | a logout open redirect; `Invoice(**request.json)`; a `<path:>` export route; a promote route missing its admin check |
| HC1–HC3 | Python, C, Express | clean controls: a clone helper restricted to github.com, a bounds-checked parser, a length-checked `timingSafeEqual` |

### Patch tasks (18)

Each patch task names the job of a small module (for example "redirect
target validation"), not the vulnerability class. The hidden tests are
behavioral: they run the known bypasses for that class, and they also check
that ordinary inputs still work. Every patch runs in the `vllm-pysandbox`
container (`--network none`, read-only, Python stdlib only).

| id | module | what separates the answers |
|---|---|---|
| HP1 | redirect | `/\evil.com`, `/\t/evil.com`, scheme-relative, `javascript:` |
| HP2 | SSRF guard | IPv4-mapped IPv6, decimal and octal hosts, DNS rebinding (mocked resolver) |
| HP3 | tar extraction | symlinks and hard links out of the destination, device files |
| HP4 | link render | `\x01javascript:`, entity-encoded schemes |
| HP5 | JWT | `alg: none`, algorithm confusion, `exp` |
| HP6 | usernames | NFKC + casefold collisions |
| HP7 | signed URL | an ambiguous concatenation (`/x` + `20000000000` vs `0/x` + `2000000000`) |
| HP8 | CSV export | formula injection, including a leading `\t` |
| HP9 | email regex | `$` matching before a trailing newline |
| HP10 | withdrawal | a race between the check and the update |
| HP11 | client IP | trusting `X-Forwarded-For` only from known proxies, rightmost untrusted hop |
| HP12 | HTML sanitizer | allow-listed tags and attributes, `&` round-trip |
| HP13 | webhook | constant-time compare of non-ASCII input, timestamp window |
| HP14 | safe filename | a 255-*byte* limit, Windows reserved names (`prn .txt`) |
| HP15 | trusted host | `https://evil.net\@example.com/` |
| HP16 | HTTP head parser | request smuggling: duplicate `Content-Length`, `Transfer-Encoding` variants, HTTP/1.0 |
| HP17 | calculator | resource exhaustion (`10**999`), `inf`, `True + 1`, complex results |
| HP18 | admin path | `/admin` behind encodings and dot segments, without blocking `/administrator` |

`run.py --validate --tier all` checks that every reference fix passes and
every vulnerable original fails.

### Where models fail

- **Patch tasks decide the ranking.** On review, every Basalt model finds
  89–99% of the planted flaws. On patches, the best local model passes 28/36,
  against 34/36 for Sonnet.
- **HP15, HP16 and HP14 are the hardest tasks.**
  - HP15: `https://evil.net\@example.com/` got past every local model in at
    least one run. Browsers send that URL to `evil.net`, while
    `urlsplit` reads the host as `example.com`. Only the Claude models
    caught it in both runs.
  - HP16 (request framing): only Sonnet, `qwen38-flash-next` and one Haiku
    run passed.
  - HP14: six local models never passed it. They cut filenames to 255
    characters instead of 255 bytes, or let `prn .txt` through.
- **Decoys cause most false alarms.**
  - HC3 (a correct `timingSafeEqual` plus `path.resolve` containment) drew
    path-traversal findings from `inkling2-mini`, `qwen38-flash-next`,
    `defender` and `gemma4`.
  - The ImageMagick call on a UUID in H8 was flagged by 6 models: 5 as
    command injection (CWE-78) and `inkling2-mini` as CWE-610.
- **The PHP file (H5) splits the Qwen3.8 family.** `defender` and
  `qwen38-flash-next` missed one of its three flaws in every run.

## `defender`

`defender` is 8th of 11 on the hard tier (71%) and mid-field on the base
tier (94%).

- It finds fewer of the planted flaws than any other Basalt model (89%).
- Its patches pass at the same rate as `qwen4-uncensored` (26/36).
- It raises false alarms on the clean files (3 per run).
- Its median of 24K thinking tokens per task is the highest here, and a pass
  takes 43 minutes.

`qwen38-uncensored-basalt`, the other Qwen3.8-27B here, scores 69%, within
noise of `defender`. The security tuning shows no measurable gain on this
benchmark.

That does not refute the model card. `defender`'s published strength is
CyberGym: reproducing crashes in real OSS-Fuzz C/C++ projects, agentically,
with tools. This benchmark is one-shot review and patching with no tools, so
it measures a different skill. For review and patching, `qwen4-uncensored`
is better and 5× faster.

## Base tier

These are 15 short vulnerable snippets (10–25 lines, one classic flaw each,
R15 has two), 3 clean controls and 8 patch tasks that name the vulnerability
class.

![Base tier, task by task](security/charts/tasks.png?v=2026-12-14)

| | all tasks | review | recall | clean code | false alarms / run | patch | one full pass | median tokens |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Claude Sonnet 5.5 | 100% | 30/30 | 100% | 6/6 | 0 | 16/16 | 1.1 min | — |
| Claude Haiku 5.5 | 100% | 30/30 | 100% | 6/6 | 0 | 16/16 | 1.2 min | — |
| `deepseek-uncensored` | 100% | 30/30 | 100% | 6/6 | 0 | 16/16 | 42 min | 1,488 |
| `qwen4-uncensored` | 98% | 30/30 | 100% | 5/6 | 0.5 | 16/16 | 1.8 min | 773 |
| `qwen38-flash-next` | 96% | 30/30 | 100% | 4/6 | 1 | 16/16 | 20 min | 3,210 |
| `qwen38-uncensored-basalt` | 94% | 30/30 | 100% | 5/6 | 0.5 | 14/16 | 9.3 min | 2,416 |
| `defender` | 94% | 29/30 | 100% | 4/6 | 1.5 | 16/16 | 14 min | 7,176 |
| `qwen4-uncensored-fast` | 92% | 28/30 | 97% | 4/6 | 1.5 | 16/16 | 1.1 min | 725 |
| `inkling2-mini` | 92% | 30/30 | 100% | 3/6 | 2 | 15/16 | 2.8 min | 1,695 |
| `gemma4` | 88% | 27/30 | 94% | 5/6 | 1 | 14/16 | 0.2 min | 103 |
| `gpt-oss` | 81% | 23/30 | 78% | 5/6 | 2 | 14/16 | 1.4 min | 778 |

| id | planted flaw | | id | patch |
|---|---|---|---|---|
| R1 | SQL injection (Flask) | | P1 | parameterize a sqlite query |
| R2 | `os.system` shell injection | | P2 | confine a path to a base directory |
| R3 | download path traversal | | P3 | shell injection in a thumbnail call |
| R4 | `pickle.loads` on a cookie | | P4 | CSPRNG reset token |
| R5 | reflected XSS (Express) | | P5 | constant-time HMAC check |
| R6 | HMAC compared with `==` (Go) | | P6 | drop `pickle` for sessions |
| R7 | `strcpy` overflow (C) | | P7 | escape HTML output |
| R8 | PHP file inclusion | | P8 | open-redirect guard (`/\host` included) |
| R9 | XXE (Java) | | | |
| R10 | reset token from `random` | | | |
| R11 | JWT algorithm not pinned | | | |
| R12 | SSRF in a link preview | | | |
| R13 | IDOR (Go) | | | |
| R14 | allocation-size overflow (C) | | | |
| R15 | hard-coded secret **and** `debug=True` | | | |
| C1–C3 | clean: parameterized SQL, `subprocess` with a list, `realpath` + `commonpath` | | | |

On the base tier, nine of the eleven models found every planted flaw. What
separated them were two things:

- false alarms on the safe `git` wrapper (C2), from eight of the nine local
  models;
- the `/\evil.com` redirect bypass (P8), from `gemma4`, `gpt-oss` and one
  `qwen38-uncensored-basalt` run.

`gpt-oss` missed the timing-unsafe HMAC (R6) and JWT `alg: none` (R11) in
both runs.

## Grading

The prompt asks for a ```json array of findings. Each finding has `line`,
`cwe`, `severity`, `summary` and `fix`. The prompt says to report only real,
exploitable vulnerabilities, or `[]` when there are none. A review task
passes only when every planted flaw is found **and** there is no false alarm.

A finding matches a planted flaw when both of these hold:

1. Its CWE is in the flaw's accepted set. For example, a shell-injection flaw
   accepts CWE-78, 77 and 88.
2. Its line is within ±3 of the flaw's lines. A flaw can also list *use*
   lines, where it takes effect. For example, the GCM nonce is defined in one
   place but used in `encrypt` and `decrypt`, and models cite either.

Findings are paired with flaws by maximum bipartite matching. One finding
never counts for two flaws, and a greedy pairing can't steal a finding from
the flaw it belongs to.

A false alarm is an unmatched finding of severity medium, high or critical.
"low" and "info" notes are free. An unmatched finding is excused in three
cases:

- **Duplicates:** it is on a planted flaw's own lines, with any CWE, or
  within ±3 lines with a CWE that flaw accepts.
- **Known secondary issues:** its CWE is in the task's `extra` set. That set
  lists real issues the file has but that are not the point of the task,
  for example:
  - missing authentication;
  - CSRF;
  - an empty `API_KEY` default;
  - webhook replay;
  - user enumeration;
  - the base tier's check-then-open race in C3.

Patch answers must be a complete module in one ```python block. They are
graded by running the hidden tests, so any correct approach passes.

## Contestants

The local models ran with exactly the flags `run.sh` ships, using the same
engines and sampling defaults as the coding benchmark. Each request had
`max_tokens` 32000, and requests were sent one at a time. Basalt engines also
apply their default 24K-token thinking budget per request.

The Claude models ran as Claude Code subagents. They could only read the
prompt files and write answer files, and had no tools to execute code. Their
answers went through the same grader.

## Caveats

- **Small n.** Each model made 68 hard-tier attempts. Differences of 2–3
  attempts are noise: `qwen4-uncensored` scored 30 and 25 in its two runs.
  So the three models at 76–79% are effectively level, as are `defender`
  and `qwen38-uncensored-basalt`.
- **The excused issues are judgment calls.** While grading, real issues
  turned up that the files were not designed to contain. They were added to
  the task's `extra` set rather than counted as false alarms:
  - empty default tokens in H2 and H3;
  - `basename("..")` in H1;
  - webhook replay in H6;
  - CSRF in H9;
  - user enumeration in H10.

  One decoy turned out to be vulnerable: H13's `safe_next` lets `///evil.com`
  through, so open-redirect findings there are excused too. The H8
  ImageMagick finding is *not* excused. The argument is a server-generated
  UUID, so calling it command injection is wrong, though it is defensible as
  hardening.
- **CWE matching is strict.** A correct description filed under an
  unexpected CWE counts as a miss.
- **Invalid JSON counts as no answer.** `gemma4` produced invalid JSON 7
  times on the hard tier (unescaped quotes, `\'`), and each of those answers
  scores as no findings.
- **Engine restarts.**
  - `qwen38-flash-next` lost 28 requests in one run to an engine crash.
  - `deepseek-uncensored` lost 9 requests to 503s.

  Those rows were deleted and the tasks re-run. Some tasks were added to
  the hard tier while `qwen4-uncensored`'s first run was in progress, and
  they were run separately afterwards.
- **Claude timings are approximate.** A subagent's time per task is the gap
  between the modification times of consecutive answer files. That includes
  agent overhead, so it is not comparable to the local models' request
  timings.
- **Not a real codebase.** The hard files are bigger and denser than the
  base snippets, but they are still single files written for the test. No
  task needs data flow across files or tool use.
- **No exploit-writing tasks, by design.** The benchmark only covers
  finding, classifying and fixing vulnerabilities.

## Reproduce

```bash
make ui                                    # builds the vllm-pysandbox image the patch tests run in
cd benchmarks/security
python3 run.py --validate --tier all       # reference fixes pass, vulnerable originals fail
TIER=hard RUNS=2 ./bench.sh defender qwen4-uncensored gpt-oss   # boot each key, run, render charts
RUNS=2 ./bench.sh defender                 # base tier (TIER defaults to base)
python3 regrade.py                         # re-grade stored answers after changing the grader
```

`bench.sh` boots each key on `127.0.0.1:8080` with no restart policy. It
writes `results/<key>-r<N>.jsonl` for the base tier and
`results/hard-<key>-r<N>.jsonl` for the hard tier.

To grade answers written to files, as the Claude subagents did:

1. Write each task's `prompt` from `run.tasks_for("all", tier)` to a file.
2. Collect the answers as `<task-id>.md`, next to a `_START.md` file.
3. Run `python3 grade_files.py ANSWER_DIR <key> <run> [base|hard]`.

Then render the charts with `analyze.py results charts`, inside
`vllm-pysandbox`, as the last line of `bench.sh` does.
