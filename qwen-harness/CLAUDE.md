# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

A local, single-machine web workspace that gives long-running jobs to a model on **Ollama** and shows every step as a
live execution graph. Pure Python standard library on the backend (no web framework), vanilla JS on the frontend (no
framework, no build step). Minimal third-party deps. Python 3.12+, managed with `uv`.

The project root is `qwen-harness/`. Sibling directories (`harness-builder/`, `qwen-harness-old-*`, the `*.zip`
archives) are not part of the live project — ignore them unless asked.

## Commands

All commands run from the project root (`qwen-harness/`) through `uv`, which creates `.venv` and installs on first use.

```bash
./start.sh                                   # serve the workspace on http://localhost:8765
uv run --no-dev qwen-harness                 # same, directly

# Tests (unittest, 120 tests). MUST pass -s tests: there is no tests/__init__.py and the
# tests import fake_ollama as a top-level module, so tests/ has to be the discovery root.
uv run --no-dev python -m unittest discover -s tests -p 'test_*.py'

# A single module / class / method: run from inside tests/ so fake_ollama resolves.
cd tests && uv run --no-dev python -m unittest test_judge
cd tests && uv run --no-dev python -m unittest test_app.AppTests.test_name

uv run ruff check .                          # lint (line-length 120)
uv run mypy                                  # strict type check (qwen_harness, plugins, checks)
```

Requires `uv` and `bubblewrap` (`bwrap`) on the host; the sandbox will not run without bwrap. Tests that need the
sandbox are skipped when `bwrap` is absent.

### Offline analysis / benchmark CLIs

```bash
uv run --no-dev measurement doctor|report|verify|score ...   # offline evidence analysis, never runs archived content
python -m qwen_harness.benchmark.run ...                     # OWASP BenchmarkJava vuln-detection scoring
```

See `README.md` for the full benchmark and measurement invocations and their caveats.

## Architecture

### The job model (the core idea)

A **job** is a task broken into **steps**, run through a workflow graph: `pick a step -> think, act, observe … submit ->
checks -> next step`. One `Session` (conversation) travels through *all* steps of a job — it is not reset per step.

- `job.py` — the workflow graph: picks the next step, runs it, records the outcome, loops until done. Defines job
  endings (Finished / Needs your help / Did not succeed / Stopped / Interrupted).
- `session.py` — runs one step to completion: the think→tool→observe loop, submission, rejection/retry, and the
  stall/limit machinery. The largest and most central module.
- `state.py` — SQLite persistence of what a job needs to resume after a crash: `steps`, `notes`, and a single
  checkpointed `conversation` row. This is the durability boundary.
- `context.py` — keeps the conversation inside the model's memory window. Compacts **in place** at ~65% full by
  summarising older turns, while keeping the rules, the current task, and recent turns verbatim.
- `guard.py` — pure functions that detect when the model is stuck (circling / overthinking, repeated identical calls,
  repeated errors, stalls). It only *detects*; what the model is then told lives in `prompts/`.

### Model and sandbox

- `llm.py` — streaming client for Ollama's native `/api/chat` (the only endpoint that accepts `num_ctx`). Owns retries,
  GPU-placement handling, and halt conditions. There is no OpenAI-compatible path.
- `workspace.py` — each job gets a private folder it sees as `/work`. Shell/Python tool commands run inside a
  **bubblewrap** sandbox that can write only to that folder and cannot see the user's home directory. This is a
  security boundary — treat changes here with care.
- `web/runs.py` — `RunManager` owns every run on disk and executes them strictly **one at a time**, because they share
  one GPU. Runs are stored under `data/`.
- `web/server.py` — the local-only HTTP server and JSON API (stdlib `http.server`), plus static file serving with a
  strict CSP. Listens on localhost only.
- `trace.py` — the flight recorder: one JSONL line per graph-node state change, newest line per node id wins. The
  frontend graph (`web/static/graph.js`, `app.js`) renders directly from this.

### The file-driven catalog (extension model)

`catalog.py` loads everything that can be added/changed/removed as a file, **hot** — the next job sees the change with
no restart. A broken file is reported on the page and does not affect the others. Files whose names start with `_` are
ignored (e.g. `_template.md`). This is the primary way the system is extended; prefer adding a file over changing core
code.

| Dir | Contents | Contract |
|---|---|---|
| `agents/` | one `.md` per agent: YAML front matter between `---` lines, then the system prompt | fields validated in `agents.py`; see `_template.md` |
| `skills/` | know-how guides (`.md`) with `name`/`description` front matter | listed to the model, which opens what it needs |
| `checks/` | pass/fail criteria: `.py` (`check(result, workspace) -> list[problem]`), `.sh` (exit 0 passes), or `.md` (model re-reviews) | `checks.py` |
| `plugins/` | extra tools (`.py`), each defining `TOOLS = (Tool(...),)` | run **outside** the sandbox — only add trusted ones; `catalog.py` |
| `prompts/` | the workflow prompt text with `{{placeholders}}` | placeholder set is fixed in `prompts.py`; see `prompts/README.md` |

Built-in tools live in `qwen_harness/tools/` (`files`, `shell`, `python`, `web`, `chart`) and are registered via the
same `TOOLS` tuple convention as plugins (`BUILTIN_TOOL_MODULES` in `catalog.py`).

### Configuration

`config.py` holds `DEFAULT_SPEC` — every job setting a user can set (model, context window, timeouts, limits,
`compact_at_percent`, `max_attempts`, etc.) — and validates a spec once via `jsonschema`. An agent file may override any
of these under `settings:`.

### `measurement/` and `benchmark/`

Separate, mostly self-contained subpackages for offline evaluation. `measurement/` audits and scores saved runs and
**never executes archived content** (important invariant — keep it that way). `benchmark/` scores the agent against
OWASP BenchmarkJava. Neither is in the hot path of running a job.

## Conventions specific to this codebase

- **Every module starts with a one-line docstring stating its single purpose.** Match this when adding a module.
- JSON data is typed through `jsontypes.py` (`Json`, `JsonObject`) — do not reach for `Any` or bare `dict`.
- User-facing strings (prompts, errors shown on the page, the README) are written in plain, non-technical English
  ("the person", "the job"). Keep that voice in anything a user will read; keep code comments technical and in English.
- The design is deliberately dependency-light and framework-free (stdlib HTTP server, vanilla JS). Do not introduce a
  web framework, a frontend build step, or an LLM SDK without being asked.
- `mypy` runs in `strict` mode over `qwen_harness`, `plugins`, and `checks` — new code there must type-check cleanly.
