# Qwen workspace

A local web page that gives long jobs to a model on Ollama and shows every step as a live map.

```bash
./start.sh        # then open http://localhost:8765
```

## Ollama

The memory window (131072), longest answer (16384) and timeout (6 hours) are sent with every request. The KV cache type can
only be set on the Ollama service itself, in `/etc/systemd/system/ollama.service.d/context.conf`. After changing it:

```bash
sudo systemctl daemon-reload && sudo systemctl restart ollama
```

The page warns when Ollama is running without q8_0.

By default the whole model is placed on the graphics card, which fits a 24 GB card with little to spare. If other programs
need that memory, the job stops with an explanation. Close them and press Continue, or switch the setting off.

## Make it yours

A new purpose takes one new file. Copy `agents/_template.md`, rename it, write who the agent is, and pick its tools,
commands, skills and checks. The next job can use it, no restart needed. A broken file is reported on the page and never
affects the other agents.

| Folder | Holds |
|---|---|
| `agents/` | One `.md` file per agent: settings on top, system prompt below. `_template.md` explains every option |
| `skills/` | Know-how guides (`.md`). Listed to the model, which opens the ones it needs |
| `checks/` | What a result must pass. `.md` plain-language criteria, `.sh` script or `.py` function |
| `plugins/` | Extra tools (`.py`), each defining `TOOLS = (Tool(...),)`. Start from `pentest_tools.py`. They run outside the sandbox, so only add ones you trust |
| `prompts/` | What every agent is told while it works. See `prompts/README.md` |

## How a job runs

```
pick a step -> think, act, observe ... submit -> checks -> next step
```

One conversation travels through all steps. When it fills 65% of the memory window it is compacted in place and the task
carries on: the model writes down what it learned in a fixed form, and that replaces the older work. The rules, the current task and the latest turns
stay word for word. The full conversation stays in the job's folder.

Every job ends in exactly one of these ways:

| Ending | When | Continue |
|---|---|---|
| Finished | Every step passed its checks | |
| Needs your help | It reported twice that it cannot go on without you | Passes on your answer |
| Did not succeed | All attempts failed, or your time or turn limit was reached. It is warned before a limit, and at the very end it can only hand in. A turn that is already running is finished first | Tries again with what it learned |
| Stopped | You pressed Stop | Goes on from the last finished turn |
| Interrupted | The model, a check or the app broke | Goes on from the last finished turn |

What happens when it gets stuck:

| Sign | Reaction |
|---|---|
| Thinking repeats itself, or is longer than the limit | Interrupted while it writes. Its notes are kept and it must act |
| Same call, same result, nothing changed, three times. Also when calls take turns | Told to try something of a different kind |
| Same error four times after different tries | The same |
| Three such warnings within 40 turns, or five replies without an action | The attempt stops. The next one starts from a summary |

To check a change to a prompt, tool or model, run the fixed tasks in `evals/` and compare the scores (see
`qwen_harness/evaluate.py`). Add a case with two files: the task, and a script that scores it.

A result is accepted only when it is complete, its files exist, its web addresses were really visited and the agent's
checks pass. Commands run in a sandbox that can write only to the job's folder and cannot see your home folder.

Runs are kept in `data/`.

## OWASP Benchmark scoring

`qwen_harness/benchmark/` measures the agent's vulnerability-detection accuracy against
[OWASP BenchmarkJava v1.2](https://github.com/OWASP-Benchmark/BenchmarkJava) — 2,740 Java endpoints, each either
genuinely vulnerable or a safe look-alike, with a shipped answer key (`expectedresults-1.2.csv`).

```bash
scripts/setup_benchmark.sh                 # clone, build and serve it on https://localhost:8443/benchmark/
./start.sh                                  # in another terminal, so the harness app is up on :8765
python -m qwen_harness.benchmark.run \
    --app http://localhost:8765 --data ./data \
    --ground-truth ~/BenchmarkJava/expectedresults-1.2.csv \
    --crawler ~/BenchmarkJava/data/benchmark-crawler-http.xml \
    --out ./benchmark_results --size 100 --seed 1337
```

The `benchmark` agent probes one endpoint for one vulnerability class per job and returns a yes/no verdict. The runner
samples a fair, reproducible subset spread across difficulty — every CWE category (with a floor so rare types appear) and
a 50/50 split when both classes have enough cases — then scores verdicts against the answer key: TP/FP/TN/FN, precision, recall,
F1, FPR and the OWASP Benchmark Score (TPR − FPR), overall and per CWE, with coverage, time and token cost. Results are
written as `benchmark_results.json` and `.pdf`. Use `--size <n>` for a different sample (`--size 2740` for the full run).

The host reads the key to select cases and score them. That alone cannot establish blinding.
The saved pilot includes explicit citations of the key. Treat its numbers as descriptive only.
Undefined rates are unavailable. The offline scorer also reports confidence intervals and individual exclusions.

## Offline audit and opt-in measurements

Run these from the project root in the existing project environment.

```bash
python -m qwen_harness.measurement doctor
python -m qwen_harness.measurement report --source benchmark_results --out experiments/review
python -m qwen_harness.measurement verify --source benchmark_results --out experiments/review
python -m qwen_harness.measurement score --labels labels.json --predictions predictions.json
```

Report requires a frozen archive containing benchmark_results.json, predictions.json and runs/<case>_*/ with
run.json, checkpointed state.db and trace.jsonl. Choose a new output directory for each report.
The audit reconstructs labels from the saved report. Hashes detect changes relative to the manifest.
Keep an independent copy of the manifest and obtain private reference labels from the examiner after submission.
The score command accepts JSON arrays. Each reference has test_id, category, cwe (positive integer) and is_real
(boolean). Predictions use test_id, vulnerable (boolean) and cwe (the reference class when positive, otherwise zero).
Missing, malformed and inconsistent predictions do not receive credit. Wilson intervals describe the available
observations only. They cannot correct selection bias or reference exposure.

Set QWEN_MEASURE=1 in the app environment to collect per-run measurements.jsonl outside the job workspace.
Read it with `python -m qwen_harness.measurement events --source PATH_TO_JSONL`.
The log contains counters and event timings without model text, arguments or tool output.
Duration fields from the provider are in nanoseconds. Application peak RSS uses the host resource module's units.
Absent counters remain null. An unresolved request has no recorded terminal event.
A completed tool call does not establish correctness or compliance.

Run `python -m qwen_harness.measurement profile` for synthetic JSON serialization measurements.
For Linux host counters, use `python -m qwen_harness.measurement monitor --seconds 60 --out host.jsonl`
with a new file. Samples cover the entire host including other applications. NVIDIA utilization, memory
in MiB and power in watts are recorded when available. Open dashboard.html in the report folder for
the audit summary and case table.

Run `python -m qwen_harness.measurement storage` for a read-only duplicate preview.
To bind predictions before seeing reference labels, use the following commands in separate stages.
The examiner must keep the printed hash independently before releasing labels. The receipt cannot prove
that labels were private, or authenticate the creation time by itself.

```bash
python -m qwen_harness.measurement freeze --predictions predictions.json --receipt receipt.json
python -m qwen_harness.measurement grade --predictions predictions.json --receipt receipt.json --held-hash "$HELD_HASH" --labels labels.json
```

For a separate arithmetic and formatting control, run
`QWEN_MEASURE=1 python -m scripts.measure_memory experiments/new-control`.
Supply the same `--control experiments/new-control` to report and verify. The control uses an isolated test agent,
16,384 tokens of context and thinking disabled. It measures instruction retention on this fixture only.
The environment snapshot describes the reporting machine. Keep the measurement host metadata separately.
A report publishes only after verification. If interrupted, rerun against the same frozen source.
The comparison scripts are `python -m scripts.measure_trace` and
`PYTHONPATH=tests python -m scripts.measure_overhead`.

## Independent scoring after completion

Use `python -m qwen_harness.measurement` from the project environment. These commands run separately from
the agent and its runtime checks. They never send a grade back to the agent. Keep references, receipts and
reports outside the agent workspace. Reports can contain excerpts of private evidence.

1. Capture the last accepted result of a completed run. Include `--artifact notes.txt` only when the judge
   should also see that file's UTF-8 text as `evidence_text`. The capture reads no other paths from the result.
   Start with new evidence and receipt paths.

```bash
python -m qwen_harness.measurement capture --run data/runs/RUN_ID/run.json \
  --test-id arithmetic --evidence evidence.json --receipt receipt.json
```

2. The examiner retains the printed SHA-256 hash independently as `HELD_HASH` before releasing the reference.
   For an existing JSON array of completed submissions, use `freeze --evidence evidence.json --receipt receipt.json`
   instead. This checks file integrity only. It cannot attest when an external submission was finished.

3. Provide one reference per test ID. For example, the arithmetic control expects the exact answer and no files.

```json
[{"test_id":"arithmetic","expected":{"answer":"SUM=41 maple","files":[]},
  "points":{"answer":3,"files":1},"rubric":"Require exact text and an empty file list."}]
```

4. Save the reference as `labels.json` and run the scorers. Use a fresh output path for each evaluation.

```bash
python -m qwen_harness.measurement judge --mode both --judge-model qwen3.8:27b \
  --evidence evidence.json --labels labels.json --receipt receipt.json \
  --held-hash "$HELD_HASH" --out grades.json
```

Use `--mode code` without a model for exact typed JSON field comparison, or `--mode llm` for rubric grading
with an installed local Ollama tag. Each field earns one point unless the reference supplies positive
integer weights for every field. The LLM sees one evidence row, expected values and rubric per request.
It receives no tools or code verdicts. Only use a trusted local Ollama installation.
The existing classification reference format is also accepted. The resulting grade measures field agreement.
Use `score` for the classification confusion matrix.

The report records separate scores, criterion explanations, model identity, timings and input hashes.
Both mode reports pass/fail agreement, Cohen's kappa when defined, and cases with differing criterion decisions.
Missing submissions, invalid classifications and evaluator errors are ungraded. The command writes the report
and exits unsuccessfully for incomplete grading. A completed grade of zero is a valid result.
Include only self-contained evidence. Oversize cases are reported as errors instead of being shortened.

## Development

```bash
uv run python -W ignore -m unittest discover -s tests
uv run mypy && uv run ruff check .
```
