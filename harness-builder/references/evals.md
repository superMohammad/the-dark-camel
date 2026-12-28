# Evals

## Tasks
- Use 20-50 tasks from real use and past failures. Early changes have large effects, so a small set is enough to see them.
- Give each task clear success criteria and a reference solution that passes the grader.
- Include cases where the agent should not act, so it does not learn to over-trigger.
- Split tasks into a tuning set and a held-out set. Use the held-out set only to confirm a final choice.
- Start every trial from a clean state: no leftover files, databases, caches or git history.

## Graders
Use the first one that can measure the thing:

1. **Code**: tests, file contents, database state, exact values. Fast and repeatable.
2. **LLM judge**: only for qualities code cannot check.
3. **Human**: to calibrate the judge and spot-check the code graders.

Grade the final state, not the path taken. Valid solutions often take unexpected routes. Track steps and tool calls as metrics instead.

For false claims, count both sides: real results found, and results reported that are not real.

## LLM judges
- Judge one quality per prompt, with a pass/fail definition and an "unknown" option.
- Label at least 50 examples by hand, and report the judge's true-positive and true-negative rates on examples not used to write its prompt.
- For pairwise comparisons, swap the order and count a win only if it survives the swap. A judge can be consistent and still favor a position.
- Pin the judge model. Changing it changes the measurement, so recalibrate.

## Trials and metrics
- Run at least 3 trials per task. Report the mean pass rate and the share of tasks that pass every trial.
- Record tokens, steps, tool errors, wall time and cost. Split them by passed and failed runs.
- Record the exact model, quantization, context size, temperature and harness commit. A score belongs to the model and harness together.
- Compare on the same tasks, model and limits, changing one thing.

## Error analysis
1. Read at least 20 failed traces in full.
2. Write one sentence on the first thing that went wrong in each.
3. Group the sentences into failure types and count them.
4. Fix the largest group, rerun, repeat.

Check verification first. In a large harness study it was the most often labeled failure in the sample, and runs almost never recovered from it, while tool-call errors were usually recovered.

## Suites
- **Capability**: hard tasks with a low pass rate that show progress.
- **Regression**: tasks that pass reliably. Run these on every change.

Move a task from capability to regression once it passes consistently. Add harder tasks when scores approach 100%.

## Context and memory changes
Pass rate alone misses the damage. Add:
- planted rules and exact values that must survive a shrink,
- files read again after a shrink,
- the same tasks with memory on and off, and with one outdated entry planted.

## Tools
- pytest and `scripts/compare_runs.py` are enough to start.
- Inspect AI adds sandboxes, scorers, a log viewer, Ollama support and a bridge for LangChain agents.
- Harbor packages tasks as an instruction, a container and tests, which suits comparing whole agents.
