---
name: harness-builder
description: Build, review or optimize LLM agents and agent harnesses with minimal code and measured results. Covers evals, context management (compaction, masking, offloading, resets, prompt caching) for any window size, long-term memory, durable state, tool design, workflow and evidence graphs, single vs multi-agent choices, long-running sessions, and local models. Use this whenever the user builds or debugs an agent, agent loop, LangGraph or LangChain workflow, tool set, eval suite, or context and memory layer, or says an agent forgets, loops, drifts, runs out of context, breaks rules after compaction, is slow or expensive, or claims work is done when it is not, even if they never say "harness".
---

# Harness Builder

A harness is everything around the model: prompt, tools, context, state, control flow, verification and evals. Build the smallest one that passes the evals, and let measurements justify every part you add. Harness changes alone can move scores by several points, in both directions.

## Workflow

### 1. Define done
Write down the goal, the constraints (model, effective context window, hardware, budget, permissions) and how success is checked by code. If success cannot be checked, settle that with the user first. Everything later depends on it.

### 2. Write the eval before the features
Start with 20-50 tasks taken from real use and real failures. A first version can begin with 5 while the loop is still being built. Read `references/evals.md`.

### 3. Build the plain baseline
One agent, one loop, a few tools, no framework features beyond what the task needs. Run it at least 3 times per task and save the traces. Without this number, no later improvement can be credited to the architecture.

For a new project, copy `assets/template/`. It is about 360 lines of standard-library Python plus tests. Leave out `memory.py` if nothing has to outlive a job:

| File | Purpose |
|---|---|
| `state.py` | SQLite tasks, verified facts, dependencies, session log, crash recovery |
| `harness.py` | Agent loop, tool errors, output offloading, context trigger, handoff, fresh sessions |
| `context.py` | Masking, safe compaction and reset, chosen with one option |
| `memory.py` | Lessons across jobs: verified writes, replacement, search, expiry, rollback |
| `test_harness.py` | Behavior tests that use a scripted model, so no GPU or API is needed |

Run one process per database. Supply four things: the `tools`, a `verify(task, text)` function that returns `(passed, evidence)`, the system prompt, and the effective context window in tokens.

```python
db = state.connect("state.db")
if not db.execute("SELECT 1 FROM nodes LIMIT 1").fetchone():
    parse = state.add_task(db, "Parse orders.csv and write totals.json")
    state.add_task(db, "Write report.md from totals.json", after=[parse])
chat = harness.openai_chat("http://localhost:11434/v1", "your-model")
print(harness.run(db, chat, SYSTEM, GOAL, tools, verify, "runs", context_window=WINDOW))
```

In an existing project, keep its structure and apply only the parts it lacks. If the project uses LangGraph, start from `assets/langgraph_loop.py`, which drives the same `state.py`.

### 4. Read the failures
Read failed traces before changing anything. Name the failure, count it, and fix the most common one first.

| Symptom | Likely cause | First fix |
|---|---|---|
| Says done, but it is not | Model grades itself | Code verifier that checks the artifact |
| Forgets facts or repeats work | State lives only in messages | Store facts and failed attempts, load them in the brief |
| Repeats mistakes across jobs | No long-term memory | Store verified lessons, then test with and without them |
| Gets worse late in a run | Context is too full | Keep output out first, then mask, compact or reset |
| Breaks a rule after compaction | The summary dropped it | Carry rules over word for word, and test with planted rules |
| Wrong tool or bad arguments | Overlapping tools, vague errors | Merge tools, sharpen descriptions, make errors say how to fix |
| Never stops | No limits | Step, token and attempt limits |
| Slow on every step | Prompt cache misses | Stable prefix, append-only history |
| Near 0% on a task in every trial | Broken task or grader | Check it with a reference solution |

### 5. Change one thing, then measure
Log each trial as a JSON line with `variant`, `task`, `passed`, and optionally `tokens`, `steps`, `seconds`. Then run this from the skill folder:

```bash
python scripts/compare_runs.py runs.jsonl baseline candidate
```

Keep a change if pass rate improves, or if it holds while tokens, time or code go down. Otherwise revert it. An interval that includes zero is not evidence of improvement.

### 6. Remove what is not earning its place
Once it works, take out one component at a time and rerun. Do this again whenever the model changes: stronger models need less scaffolding, while smaller and local models usually need more.

## Defaults

These hold until an eval says otherwise.

- **One agent.** Add agents only for work that is independent and parallel, or for an isolated verifier.
- **Verification belongs to code.** The model proposes, a verifier decides, and only the verifier writes `verified`.
- **State lives on disk.** Any session can die and the next one continues.
- **One task per session.** Start fresh sessions with a short brief instead of one endless conversation.
- **Sizes are shares of the effective window.** Never hard-code a window size or a token limit made for one model.
- **Keep tokens out before removing them.** Bound tools, save large output to files and process data in code. Then mask, compact or reset.
- **Rules survive every shrink.** Goal, rules and task are never summarized.
- **Memory holds verified lessons only.** Each has a source, a scope and a way to be replaced or deleted.
- **The prompt prefix never changes mid-session.** That includes the tool list, timestamps and key order.
- **Errors stay in context.** They stop the model repeating the same mistake.
- **SQLite and files first.** No vector database, graph database, memory framework or gateway until a measured failure needs one.
- **Least privilege.** Sandbox execution, restrict paths and network, and treat tool output as data rather than instructions.

## Code rules

Agents often write more code than a task needs, so hold the line here. Details and exceptions are in `references/minimal-code.md`.

- Write the least code that passes the tests, and touch only what the task needs.
- Write no comments or docstrings. Use clear names. Exceptions: descriptions the model reads, such as `@tool` docstrings, and one line for a non-obvious workaround.
- Use the standard library, then installed packages. Ask before adding a dependency.
- Do not add an abstraction, option or wrapper before its second real use.
- Never drop input validation at boundaries, error handling, security checks or tests to save lines.

## References

Read only the file the current step needs.

| File | Read it when |
|---|---|
| `references/evals.md` | Writing tasks, graders or judges, or comparing variants |
| `references/context.md` | Context fills up, compaction or caching is involved, or input is larger than the window |
| `references/sessions.md` | Runs are long, or work must stop and resume |
| `references/memory.md` | Something should be remembered across jobs or users |
| `references/architecture.md` | Choosing tools, graphs, memory, frameworks, agent count or security controls |
| `references/local-models.md` | The model runs on Ollama, llama.cpp or vLLM |
| `references/minimal-code.md` | Writing or reviewing the code itself |
| `references/evidence.md` | The user asks why, or a default is in dispute |

## Report

When finished, tell the user what was built, baseline vs final numbers with trial counts, what was tried and dropped, known failures, and lines and dependencies added. Say plainly what was not measured.
