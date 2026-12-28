# Memory

Context is what the model sees now. State is what one job needs to continue. Memory is what should outlive the job. Keep them in separate stores, because they are written, trusted and deleted differently.

## Do you need it?
Add memory only when the same facts or mistakes come back across jobs. Test it against no memory on the same tasks. Many memory systems underperform simple baselines, and a wrong memory does harm in every later job.

## What to store
| Kind | Example | Store |
|---|---|---|
| Facts | "Export files use tabs" | One entry per subject |
| Lessons | "Retry the upload once after a 409, since the first call locks" | Distilled, with the condition for using it |
| Procedures | Steps that worked and were verified | A script or skill, not prose |
| Episodes | Full traces | Files, searched only when needed |

Store what is verified, reusable and hard to find again. Leave out what the code, docs or a quick lookup already answers, along with secrets, personal data and raw logs.

## Lifecycle
`assets/template/memory.py` implements this in one SQLite file with full-text search.

1. **Write**: only after the verifier passes. Record scope, subject, source and time. Unverified items wait as `pending` and are never recalled.
2. **Reconcile**: compare with the active entry for the same subject at write time. Refresh, replace or keep it. Appending both versions leaves the model to pick one, and models often act on the old one.
3. **Recall**: filter by scope, search, and return a few entries. More entries helped factual questions but hurt acting tasks in one study.
4. **Use**: label them as possibly outdated, and have the agent check before a costly action.
5. **Feedback**: count whether tasks that used an entry passed. Retire entries that keep appearing in failures. This is a rough signal, not proof.
6. **Expire and delete**: give changing facts an expiry date. Be able to remove everything from one source.

```python
store = memory.connect("memory.db")

def lessons(task):
    return [row["content"] for row in memory.recall(store, SCOPE, task["content"])]

harness.run(db, chat, SYSTEM, GOAL, tools, verify, "runs", context_window=WINDOW, lessons=lessons)
memory.remember(store, SCOPE, "export delimiter", "Export files use tabs", source="job-14", verified=True, days=90)
```

When a fact changes, also look for entries that depended on it. Updating only the changed entry leaves its consequences wrong.

## Keep detail
- Add or edit single entries. Rewriting the whole memory with a model wears away detail over time.
- Distill failures into a condition and an action. Raw transcripts recalled into context mostly add noise.
- Keep a link to the evidence, so an entry can be checked again.

## Search
Start with keyword search. Add embeddings when logged misses show that wording is the problem. Add a graph when questions need several linked facts and the extra delay is acceptable: in one comparison it led on recall of long dialogues but was 10-100 times slower. No method won everywhere.

## Poisoning
A false memory is loaded again and again, so guard the write path:

- Never let web pages, files or tool output write to memory directly. Require verification against something outside the text.
- Do not rely on a content filter. Plain false statements look like true ones, and in one test the filter stopped none of 360.
- Store the source with every entry, and delete by source when one turns out to be bad.
- Keep separate scopes per project, user and trust level.

## Test
- **Value**: pass rate with and without memory.
- **Update**: change a fact, then check that the agent acts on the new value, not only that it can state it.
- **Harm**: plant a wrong entry and see whether checks catch it.
- **Abstain**: ask about something never stored.
- **Cost**: tokens and time added per task.
