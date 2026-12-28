# Architecture

## Contents
Control flow, tools, workflow graphs, evidence graph, memory, multi-agent, security.

## Control flow
Choose the first that fits:

1. **Plain code** when the steps are known. No model decides the order.
2. **Workflow** when the steps are known but some need a model.
3. **Single agent loop** when the steps depend on what is found.
4. **Several agents** only under the conditions below.

Anything that can be computed should be: parsing, routing, deduplication, counting and validation.

## Tools
- Build tools around tasks, not API endpoints. One `schedule_event` beats list, check and create.
- If a person cannot say which of two tools applies, merge or rename them.
- Use specific parameter names (`user_id`, not `user`) and strict schemas. Return readable names over opaque IDs.
- Bound every response with a default limit and offer ranges or filters.
- Errors should say what to change, with an example of valid input.
- Start with 5-8 tools. Remove tools the traces never use.
- When a step chains many calls, let the model write one script that calls them in a sandbox and returns the result.
- Strong models may do better with little more than a shell. Weaker ones benefit from specialized tools.

## Workflow graphs
Use a graph when there are branches, loops, retries or human approval to make explicit. For a straight line, write functions.

- Make a step a node only if it needs its own routing, retry or checkpoint. Four or five nodes is plenty for most agents: pick, act, verify, report.
- Every cycle needs a limit in state, not only in a prompt.
- Keep graph state small: IDs and paths, not documents.
- Use a persistent checkpointer. In-memory ones lose everything on restart.
- A resumed node runs again from its start, so make side effects safe to repeat.

`assets/langgraph_loop.py` implements this. Call `state.recover(db, max_attempts)` before invoking it, and set `recursion_limit` in the config to at least 3 times the expected number of sessions, plus a few.

## Evidence graph
Tasks and verified facts form a directed graph: a task opens when the tasks it depends on are verified, and a passed task produces a fact with its evidence. This keeps the model from having to remember the whole job. Send only the current task and its linked facts.

Two SQLite tables hold it. A graph database adds nothing at this size.

Related work reports large gains for this pattern, but on small benchmarks and without isolating the graph. Compare it with a plain text log on your own tasks.

## Memory
Use the message list within a session, SQLite state across sessions of one job, and a small store of verified lessons across jobs. Search documents by keyword before adding embeddings or a graph. Details are in `memory.md`.

## Multi-agent
Use it when at least one is true:

- Subtasks are independent and can run in parallel, and one agent alone still scores low.
- A verifier must not see the worker's reasoning.
- A side investigation would flood the main context, and only its conclusion matters.

Avoid it for sequential work. In a study of 180 configurations, every multi-agent design did worse there, and returns turned negative once a single agent passed about 45%. If you do use it, route results through a coordinator that checks them, since unchecked agents amplified errors far more.

On one local GPU, parallel agents compete for the same memory. Run roles one after another.

## Security
- Tool output, files and web pages can carry instructions. Treat them as data.
- Avoid giving one agent all three of: untrusted input, sensitive data, and a way to change or send things outside. If it needs all three, require approval for the third.
- Enforce limits in the environment: container, file paths, network allowlist, timeouts, spending caps. A prompt is not a control.
- Check targets and arguments in code before any action with side effects.
- Keep secrets out of prompts, traces and stored state.
- Review third-party skills and tool servers, including their scripts, before installing.
