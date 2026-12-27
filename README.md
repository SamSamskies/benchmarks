# Local Model Benchmarks

This repository provides two local Ollama evaluation tools:

1. **Real-World Task Benchmark & Dashboard (`evals/runner.py`)** — evaluates installed models across **Suite v3.0.0 (Daily Driver, 8 tasks / 80 checks)** or **Suite v2.0.0 (Classic, 6 tasks / 60 checks)** (**Intelligence Index**) alongside **Time per Task**, visualized on an interactive Artificial Analysis–style dashboard (`dashboard/index.html`).
2. **Ollama Speed Benchmark (`benchmark.sh`)** — a lightweight Bash CLI measuring pure decode throughput (tokens/sec).

---

## Real-World Task Benchmark & Dashboard

Measures both accuracy and inference latency across deterministic engineering suites (**v3.0.0 Daily Driver** by default, with **v2.0.0 Classic** frozen for historical comparison):

### Suite v3.0.0 (Default — 8 tasks, 80 checks)

| Task ID | Label | Category | What It Tests |
| --- | --- | --- | --- |
| `agentic-repo-triage` | Agentic | Agentic Coding | Multi-turn native tool calls (`list_files`, `read_file`, `apply_edit`, `run_tests`) to patch 3 cross-file TS bugs |
| `frontend-accessible-combobox` | Frontend | Frontend Engineering | WAI-ARIA 1.2 combobox state engine, async race cancellation, XSS-safe `<mark>` highlighting, and CSS |
| `ts-async-debugging` | TS Debug | JS/TS Debugging | Fixing 6 async/concurrency, UTF-8 byte-limit, retry, `AbortSignal`, timer, and shutdown bugs in `EventBatcher<T>` |
| `writing-incident-postmortem` | Writing | Technical Writing | Blameless postmortem + leak-free customer status update distilled from Slack/PagerDuty logs under word budgets |
| `longctx-incident-qa` | Long Ctx | Long-Context Q&A | Reconciling a ~58 KB / 40-doc dossier across superseding ADRs, rollbacks, staging/prod traps, and abstention |
| `sql-temporal-ledger` | SQL | Relational Analytics | Latest-revision multi-currency SaaS MRR with as-of FX rates, retroactive credits, and cohort NDR% |
| `diff-patch-refactor` | Patching | Code Patching | Surgical unified diff adding nested rules, semver ops, expiration, SHA-256 rollout, and cycle-safe dependencies |
| `security-code-review` | Security | Security Review | Detecting 6 vulnerabilities (ignoring 3 safe red herrings) plus Node-verified HMAC & path-traversal fixes |

### Suite v2.0.0 (Classic — `--suite v2`, 6 tasks, 60 checks)

| Task ID | Label | Category | What It Tests |
| --- | --- | --- | --- |
| `trace-code-puzzles` | Tracing | Code Execution Tracing | Exact mental simulation across 10 Python snippets (closures, `finally`, `groupby`, lookahead regex, dict keys, rounding) |
| `debug-async-cache` | Debug | Root-Cause Debugging | Fixing 6 interacting bugs in a byte-bounded LRU+TTL cache without a bug hint list |
| `sql-cohort-sessions` | SQL | Relational Analytics | Gaps-and-islands web sessionization, 30-minute attribution windows, and conversion rates per country |
| `algo-k-stops-routing` | Algorithms | Graph Algorithms | Fixing a visited-set Dijkstra bug for K-stop shortest paths across cycles, parallel edges, and 200-node graphs |
| `logic-weighted-knapsack-dag` | Planning | Combinatorial Optimization | Optimal project subset under dual budgets (`eng_weeks <= 24`, `infra_cost <= 30`), DAG deps, exclusions, and compliance |
| `synth-contract-audit` | Audit | Multi-Doc Synthesis | Reconciling MSA precedence, signed amendments, non-binding sales email, notice exclusions, and SLA credits |

### Quick start

Run one or more installed models (`ollama list`) on Suite v3.0.0:

```bash
python3 evals/runner.py inkling-2-mini:26b-a5b-nvfp4 --think minimal
```

Or run the frozen v2.0.0 suite:

```bash
python3 evals/runner.py inkling-2-mini:26b-a5b-nvfp4 --suite v2 --think minimal
```

During execution, `evals/runner.py` displays the active thinking level (`think=...`, including `(default)` when inherited from the model) in the model banner, warmup output, live per-task progress, and summary lines. Results are saved per model and thinking level in `eval_results/v3/<model-slug>__<think-level>.json` (or `eval_results/<model-slug>__<think-level>.json` for `v2`), and `dashboard/data.json` + `dashboard/data.js` are rebuilt automatically so both suites and multiple thinking levels can be compared in the dashboard.

### Runner options

| Option | Description | Default |
| --- | --- | --- |
| `--suite SUITE` | Benchmark suite (`v3` / `3.0.0` or `v2` / `2.0.0`) | `v3` (`3.0.0`) |
| `--url URL` | Ollama server URL | `$OLLAMA_HOST` or `http://127.0.0.1:11434` |
| `--timeout SECONDS` | Per-task wall-clock deadline | `600` (`v3`) / `480` (`v2`) |
| `--num-predict TOKENS` | Max output/thinking tokens per task | `32768` (`v3`) / `16384` (`v2`) |
| `--num-ctx TOKENS` | Context window size | `40960` (`v3`) / `24576` (`v2`) |
| `--temperature FLOAT` | Override sampling temperature | model default |
| `--think LEVEL` | Override Ollama `think` setting (`minimal`, `low`, `medium`, `high`, `xhigh`, `true`, `false`) | model default |
| `--tasks id1,id2` | Re-run a subset of tasks and merge into the model's saved JSON | all suite tasks |
| `--no-rebuild` | Skip regenerating `dashboard/data.{json,js}` | off |

### Viewing the dashboard

Open `dashboard/index.html` directly, or serve it locally:

```bash
python3 -m http.server 8765 --bind 127.0.0.1 --directory dashboard
```

Then visit `http://127.0.0.1:8765` to inspect:
- **Intelligence** and **Time per Task** charts (with per-task scope filtering)
- **Speed vs. Intelligence Frontier** scatter plot
- **Task-by-Task Breakdown** sortable table with a click-to-inspect modal showing every automated assertion, model output, thinking trace, and prompt

### Agent skill & grader self-test

- A reusable skill lives in [`.agents/skills/local-model-eval`](.agents/skills/local-model-eval/SKILL.md).
- Verify all graders across both suites (`v2.0.0` and `v3.0.0`) against their reference solutions before running models:

```bash
python3 -m evals.suites --self-test
```

---

## Ollama Speed Benchmark (`benchmark.sh`)

A dependency-light Bash CLI that measures the **generation speed (tokens/sec)** of your local Ollama models and prints a sorted comparison table.

### Requirements

- A running [Ollama](https://ollama.com) server (`ollama serve`)
- `curl` and `jq`
- `ollama` CLI (only needed for the `--all` flag)

### Quick start

```bash
./benchmark.sh qwen3:latest gemma3:latest
```

Benchmark every installed model and save a CSV:

```bash
./benchmark.sh --all -o results.csv
```

Use a model list file with more runs and a longer generation:

```bash
./benchmark.sh -f models.txt -n 5 -t 1000
```

### Options

| Option | Description | Default |
| --- | --- | --- |
| `-a`, `--all` | Benchmark every installed model (from `ollama list`) | off |
| `-f`, `--file FILE` | Read model names from `FILE` (one per line, `#` comments allowed) | - |
| `-p`, `--prompt TEXT` | Prompt to send | a fixed medium prompt |
| `-n`, `--runs N` | Timed runs per model to average | `3` |
| `-t`, `--tokens N` | Tokens to generate per run (`num_predict`) | `200` |
| `-u`, `--url URL` | Ollama host | `$OLLAMA_HOST` or `http://localhost:11434` |
| `-o`, `--output FILE` | Also write results as CSV | - |
| `-h`, `--help` | Show help | - |

Models can be passed as positional arguments, via `--file`, via `--all`, or any combination.

### Legacy Codex skill (`ollama-benchmark`)

This repository also includes an `ollama-benchmark` skill in
[`.agents/skills/ollama-benchmark`](.agents/skills/ollama-benchmark/SKILL.md) for running `benchmark.sh` and exporting CSV/throughput runs to `sites/flint-benchmarks/dist/`.

### How the throughput metric works

For each request `benchmark.sh` calls Ollama's `POST /api/generate` with `"stream": false`:

```
tokens_per_sec = eval_count / (eval_duration / 1e9)
```

This isolates pure **decode throughput** — excluding model load time and prompt processing.

#### Why these choices

- **Warmup run.** Before the timed runs, one request is sent and discarded so the model is already loaded in memory. Cold-start load time never pollutes the measurement.
- **Fixed `options`.** Each request uses `seed: 42`, `temperature: 0`, `num_predict: <tokens>`, and `stop: []`. These keep the requested settings consistent; use the actual token counts printed for each run when comparing output lengths.
- **Token count (default 200).** More tokens lowers variance and amortizes per-request overhead for a steadier tok/s reading, at the cost of runtime. 200 is a fast default; raise it with `-t` (e.g. `-t 500` or `-t 1000`) for maximum stability.
