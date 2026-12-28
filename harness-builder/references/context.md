# Context management

Recall drops as context fills, so the goal is the smallest set of tokens that lets the next step succeed, whatever the window size.

## Contents
Effective window, technique ladder, compaction, masking, retrieval and code, prompt cache, choosing by evidence, symptoms.

## Effective window
Size everything from the effective window, never from a fixed number. It is the smallest of:

1. the model's limit,
2. the limit the server is configured with,
3. the point where your eval score starts to drop. This is often well below the first two.

Split it by share, then tune:

| Part | Share |
|---|---|
| System prompt and tool definitions | up to 10% |
| Task, rules, verified facts, lessons | up to 10% |
| Working history | about 50% |
| Free: last tool results, summary, answer | about 30% |

In a small window, shares are not enough. Check in absolute tokens that the prompt, the tools, the largest tool result and an answer fit together. If the fixed parts take more than a quarter of it, cut tools and instructions before anything else. A very large window does not remove the need: quality, time and cost still grow with use.

## Technique ladder
Start at the top. Move down only when the eval or the token log shows a need.

| # | Technique | What it does | Main risk |
|---|---|---|---|
| 1 | Bounded tools | Filter, paginate and trim before the model sees output | Hiding something relevant |
| 2 | Just-in-time retrieval | Keep paths, IDs and queries in context, load content when needed | Extra steps |
| 3 | Code over data | The model writes a script that loops, filters and joins, and only the result enters context | Needs a sandbox |
| 4 | Offloading | Full output goes to a file, with an excerpt and the path in context | The model may not look back |
| 5 | Isolation | A subtask runs in its own context and returns a short result | Lost detail, extra calls |
| 6 | Masking | Old tool results become one-line pointers | Cache miss, some re-reading |
| 7 | Compaction | Older history becomes a structured summary, recent turns stay | Silent loss of rules and exact values |
| 8 | Reset with handoff | A new session starts from stored state | Loss of anything not stored |

Techniques 1-5 keep tokens out. Techniques 6-8 remove them later, and each one loses something. Prefer keeping out.

The template implements 1, 4, 6, 7 and 8. Choose with the `shrink` option: `context.mask`, `context.compact`, `context.mask_then_compact` (default) or `context.reset`. `fill` sets the trigger as a share of `context_window`.

## Compaction
Compaction replaces older history with a summary and continues. It carries on a task that cannot be split, but it does not preserve behavior on its own. Studies found that early instructions, process rules and "do not touch" limits disappear far more often than feature requirements, and that task success can hide the loss.

**Protect**
- Keep the system prompt, goal, rules and current task out of the summary, and carry them over word for word.
- Keep the last few turns word for word.
- Save the full transcript to a file, and put its path in the summary.

**Write**
- Ask for fixed headings: confirmed results with evidence paths, decisions and reasons, failed attempts and causes, files and identifiers, open problems, next action.
- Demand exact names, paths, numbers and error messages.
- First tune the prompt to miss nothing, then to drop what is not used.
- Use the same model at first. A smaller summarizer hurt some models badly.

**Time**
- Best moment: when a stage is finished, such as after finding the cause and before editing. Do not cut through an unresolved step.
- Always keep a size trigger as a backstop. Models rarely compact by themselves when only prompted to.
- Leave room for the summary itself. Compacting at the very limit fails.

**Repeat**
- Do not summarize summaries, since errors pile up. Append a new section for the new work, as the template does.
- Cap the number of compactions, then reset from stored state.
- Compaction must free real space. If it does not, reset.

**Test**
- Plant 5-10 rules and facts early, force compaction, then check with code whether they are still followed. Include exclusions and exact values.
- Compare compaction with masking and reset on the same tasks. No method won everywhere.

## Masking
- Replace old tool results, and keep reasoning, actions and errors.
- Keep the most recent turns whole. Five to ten is a common range.
- Make the pointer usable: size, file and line, or the call that gets it back.
- Clear a lot at once. Clearing a little on every turn breaks the cache each time.
- It costs no model call, so try it before compaction.

## Retrieval and code
- Load up front only what nearly every task needs. Let the agent find the rest with search, list and range reads.
- For input larger than the window, keep it in a file or variable. Let the model inspect the size and a sample, then write code to search or split it. Call the model on pieces only when they need reading, not counting.
- When a step makes many tool calls and needs one number, expose the tools as functions in a sandbox and let one script do it. This was the most consistently strong strategy in one long-context study.
- With a large tool collection, load a short index first and full definitions on request. Append them, so the prefix stays the same.

## Prompt cache
Agents read far more tokens than they write, so reusing the processed prefix dominates speed and cost.

- Order content from stable to changing: system prompt, tools, task, history.
- Keep timestamps, random IDs and counters out of the prefix.
- Append only. Serialize with a fixed key order. Keep the tool list fixed.
- Ask for the summary by appending to the existing history, so that the call itself reuses the cache.
- Masking and compaction break the cache from the first changed message, so do them rarely.
- If waiting for summaries hurts, prepare them in the background and switch at the next step. Add this only after measuring the delay.

## Attention
- Restate the open checklist after major steps in a long session.
- Restate a critical rule once in the middle of a long run. In one study a single reminder helped and more added nothing.
- Send event-based reminders with a cap, for example after repeated errors or when finishing with open items. Reminders on every turn become noise.
- Vary repetitive batch work or split it into sessions, because models copy the pattern of recent turns.

## Choosing by evidence
Log tokens per step, share of tokens by source, cache hits or prompt time, shrink events, and files read again after a shrink. Then compare one policy at a time:

```python
for name, policy in {"reset": context.reset, "mask": context.mask, "compact": context.compact}.items():
    harness.run(db_for(name), chat, SYSTEM, GOAL, tools, verify, f"runs/{name}", context_window=WINDOW, shrink=policy)
```

Smaller models gained less from advanced methods in one study, and giving them a memory tool or a token counter made them worse. Do more of the work in code for them.

## Symptoms
| Symptom | Fix |
|---|---|
| Breaks a rule after compaction | Move the rule to the protected part, and add it to the planted-rule test |
| Reads the same files again after shrinking | Keep more recent turns, or store the finding as a fact |
| Shrinks again within a few steps | Tool output is too large. Go back to techniques 1-4 |
| Summary is vague | Fixed headings, demand exact values |
| Slow right after shrinking | Expected cache miss. Shrink less often and by more |
