# Prompts

What every agent is told while it works. Edit a file, save, and the next job uses it. Keep the file names. Who an agent is
and how it behaves belongs in its own file in `agents/`.

Words in double curly brackets, like `{{today}}`, are filled in. You may move or remove them. A name that does not exist is
reported on the page.

| File | When it is used | Placeholders |
|---|---|---|
| `rules.md` | Added after every system prompt | `today`, `skill_index` |
| `brief.md` | Starts every step | `goal`, `task`, `position`, `earlier_results`, `notes` |
| `submit_result.md`, `report_blocked.md` | Describe the two tools that end a step | none |
| `rejected.md` | The result failed a check | `problems` |
| `review.md` | Given to the reviewer for plain-language checks | none |
| `nudge.md` | It replied without acting | none |
| `overthinking.md`, `circling.md`, `cut_off.md` | Its thinking or reply was stopped | none |
| `stuck.md` | It repeats the same call, or gets the same error again and again | `what` |
| `blocked_check.md` | It wants to give up for the first time | none |
| `wrap_up.md` | Its time or turns are nearly used up | `left` |
| `last_call.md` | It goes on working after that warning | none |
| `summarise.md` | Rules for compacting its memory when it fills up | none |
