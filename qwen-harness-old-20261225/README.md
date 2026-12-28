# qwen-harness

A plugin-style agent harness for long-running tasks on **Qwen3 8-27B uncensored**
(or any Ollama model), built from the `harness-builder` playbook.

Everything here is hot-swappable: system prompts, skills (markdown files), tools
(python plugins). The core is one agent loop driven by a small graph, with
tracing, checkpoints, reflection, and durable state in SQLite.

## Highlights

- **Ollama tuned for long context**: `OLLAMA_CONTEXT_LENGTH=131072`,
  `OLLAMA_KV_CACHE_TYPE=q8_0`, `OLLAMA_FLASH_ATTENTION=1`, `num_ctx=131072`,
  `num_predict=16384`, request timeout defaults to **6 hours**.
- **Plugin-style**:
  - Tools: drop a `*.py` file with `register(registry)` in `plugins/`.
  - Skills: drop a `*.md` file (optional frontmatter) in `skills/`.
  - System prompt blocks: `registry.add_system_block(name, text)`.
- **Freedom by default, caps on demand**: `max_steps_per_session`,
  `max_sessions_per_job`, `max_tool_calls_per_turn`, `max_shrinks_per_session`
  are all `None` by default. Set any to cap it.
- **Graph**: `Graph(pick → act → check → pick | done)` with conditional edges.
  Swap in nodes to add reviewers, planners, parallel branches.
- **Tracing**: every llm call, tool call, shrink, checkpoint, reflection,
  verdict is one JSONL line at `trace.jsonl`.
- **Checkpoints**: full message history saved to SQLite every N steps; recover
  with `state.latest_checkpoint(db, task_id)`.
- **Reflection**: after each session the model writes JSON lessons which land
  in a FTS5 memory store, scoped per job, with helped/hurt feedback that
  retires bad lessons.
- **Structured JSON**: `make_submit_result_tool(schema=...)` enforces shape at
  task end; `config.structured_output=True` forces JSON-mode responses.
- **Evidence graph**: tasks link to the facts they produced, so later sessions
  see only what they need.
- **Context management**: offloading large tool output to disk, masking,
  compaction, reset — chosen by `config.context_fill_trigger` and `shrink`.
- **Long-running**: each session is disposable; the job resumes from SQLite.

## Install & run the model

```bash
# Terminal 1 — start Ollama with the right settings.
bash run_qwen.sh

# Make sure the model is pulled and has the tag you used.
# ollama pull orcarouter/Qwen3.8-27B-Uncensored:latest
```

Confirm context size:

```bash
ollama ps          # should show num_ctx=131072 and "100% GPU"
```

## Install the harness

```bash
# No dependencies are required for the core.
# Install the extras if you want the matching tools:
pip install -e '.[web,chart]'
```

## Quick start (local web dashboard)

```bash
python -m qwen_harness.web.server --host 127.0.0.1 --port 8765 --root runs
```

Then open http://127.0.0.1:8765 in a browser. You get:

- A **Launch** form (model, base URL, goal, task, skills, plugins, limits).
- A **Workflow graph** (`pick → act → check → done`) that highlights the active
  node as the agent moves through the loop.
- A **Live stream** of every event: `session.start`, `llm.call.start/end`,
  `tool.call.start/end`, `shrink.*`, `reflection.saved`, `verdict.*`,
  `job.finished`.
- **Metrics**: step, sessions, tokens, tool-calls, status.
- **Inputs & outputs**: the last model text/tool_calls and the last tool's
  arguments + output (truncated to 4 KB each).
- **Charts & artifacts**: every PNG the agent renders with `make_chart`, and
  every file it writes into its sandbox, listed on the right and previewed
  inline.
- **Final report**: the result JSON once the job ends.

Each run lives under `./runs/<run_id>/`:
```
runs/<run_id>/
├── trace.jsonl       # append-only JSONL trace (SSE source)
├── state.sqlite      # tasks, facts, sessions, checkpoints
├── memory.sqlite     # FTS5 lessons
└── sandbox/          # tools write here (charts, scripts, outputs)
```

## Programmatic use

```python
from qwen_harness import Config, Limits, Registry, run_job
from qwen_harness.plugins import load_all
from qwen_harness.tools import (
    make_file_tools, make_shell_tool, make_python_tool,
    make_web_search_tool, make_web_fetch_tool,
    make_chart_tool, make_submit_result_tool,
)

registry = Registry()
registry.add_tools(make_file_tools("runs/sandbox"))
registry.add_tool(make_python_tool("runs/sandbox"))
registry.add_tool(make_web_search_tool())
registry.add_tool(make_chart_tool("runs/sandbox"))
registry.add_tool(make_submit_result_tool(schema=MY_SCHEMA))
load_all(registry, plugins_dir="plugins", skills_dir="skills")

config = Config(
    model="orcarouter/Qwen3.8-27B-Uncensored:latest",
    context_window=131072,
    max_output_tokens=16384,
    use_skills=("general", "financial_analyst"),
    limits=Limits(request_timeout_seconds=6 * 3600),  # defaults; everything else is unlimited
)

report = run_job(
    config=config,
    registry=registry,
    system="You are a careful long-running agent.",
    goal="Produce a trade plan for AAPL.",
    verify=my_verifier,
    tasks=["Analyse AAPL and submit the trade plan."],
    recall_scope="ticker:AAPL",
)
```

See `examples/financial_analyst.py` for the end-to-end wiring.

## Adding a tool (plugin)

Create `plugins/my_tool.py`:

```python
from qwen_harness.registry import Registry, Tool

def register(registry: Registry) -> None:
    def mytool(x: int, y: int) -> str:
        return str(x + y)
    registry.add_tool(Tool(
        name="add",
        description="Add two integers.",
        parameters={"type": "object",
                    "properties": {"x": {"type": "integer"}, "y": {"type": "integer"}},
                    "required": ["x", "y"]},
        run=mytool,
    ))
```

That's it. Pass `plugins_dir="plugins"` to `load_all()`.

## Adding a skill

Create `skills/my_skill.md`:

```markdown
---
name: my_skill
tags: [whatever]
---

# Rules the model should follow for this scope

- Do X before Y.
- Always end with `submit_result(...)`.
```

Pick it per-job with `Config(use_skills=("my_skill",))` or `--use-skill my_skill`.

## Limits

```python
Limits(
    max_steps_per_session=None,     # None = unlimited turns per session
    max_tool_calls_per_turn=None,   # None = unlimited parallel tool calls
    max_sessions_per_job=None,      # None = unlimited sessions
    max_attempts_per_task=3,
    max_shrinks_per_session=None,
    request_timeout_seconds=6*3600, # 6 hours per LLM request
)
```

## Files

```
qwen-harness/
├── run_qwen.sh                # Start ollama with 131k ctx + q8_0 kv + flash-attn
├── pyproject.toml
├── qwen_harness/
│   ├── config.py              # Config + Limits + Checkpoint dataclasses
│   ├── llm.py                 # Ollama /api/chat client; normalises tool_calls
│   ├── registry.py            # Tool/Skill registry + system-prompt composition
│   ├── state.py               # SQLite: tasks, facts, edges, sessions, checkpoints
│   ├── memory.py              # SQLite FTS5 lessons across jobs
│   ├── context.py             # mask / compact / reset / mask_then_compact
│   ├── trace.py               # JSONL tracer with spans
│   ├── graph.py               # Minimal pick→act→check workflow graph
│   ├── reflect.py             # Session-end reflection into memory
│   ├── plugins.py             # Load tools and skills from directories
│   ├── harness.py             # run_session + run_job
│   ├── cli.py                 # python -m qwen_harness.cli
│   └── tools/                 # Built-in tools: files, shell, python, web, chart, submit_result
├── plugins/example_calculator.py
├── skills/general.md
├── skills/financial_analyst.md
├── examples/financial_analyst.py
└── tests/test_harness.py       # Scripted model: no GPU, no network
```

## Testing

```bash
python3 -m unittest tests.test_harness -v
```

All 13 tests run offline against a scripted model.
