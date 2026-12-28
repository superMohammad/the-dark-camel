# Long-running sessions

A long job should survive any single session. Keep its state on disk, and treat each session as disposable.

## Session loop
1. Load the goal, one task, its verified facts, relevant lessons and notes from failed attempts.
2. Work until finished, or until a step or context limit.
3. Shrink the context if one task needs more room. See `context.md`.
4. If shrinking no longer helps, write a handoff: what is confirmed, what failed and why, next action.
5. Let the verifier decide, store the outcome, close the session.

`harness.run` does all of this.

## Compaction or reset
| Situation | Prefer |
|---|---|
| One task that cannot be split, with a lot of connected reasoning | Compaction |
| Independent or ordered tasks with checkable results | Reset between tasks |
| The model keeps circling the same idea | Reset, with the failed attempts listed |
| Several compactions already | Reset |
| Strong model, and both score the same | Whichever is simpler |

## Stop conditions
Set all of these: steps per session, shrinks per session, attempts per task, sessions per run. A task that uses up its attempts becomes `failed` and is reported, not retried forever. Also stop when several sessions in a row add no verified fact.

## Recovery
- Mark a task as running before work starts, so a crash is visible and counts as an attempt.
- Make side effects safe to repeat, or record them before and after.
- Write state in one transaction.
- Test it: kill the process mid-task, start again, and confirm that nothing verified is redone.

## Coding agents on a repository
- Keep a JSON feature list, all marked failing. Agents may only flip the pass field, and only after a real test.
- Keep a short progress log, and make one git commit per feature.
- Start each session with a setup script and a smoke test, so broken state is caught before new work.
