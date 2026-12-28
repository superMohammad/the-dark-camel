# Minimal code

Agent patches can be several times larger than needed, and the ones closest in size to the reference fix pass most often. That is a correlation, but smaller diffs are also easier to review. A short instruction to make the smallest change cut patch size by about 40% on average with no significant change in pass rate.

## Before writing
1. Does this need to exist? Check whether the problem is already solved.
2. Can the standard library or an installed package do it?
3. Can existing code be reused or deleted instead?
4. What is the smallest change that passes the test?

## While writing
- Prefer functions and plain data. Use a class when state and behavior truly belong together.
- Prefer one file until it is hard to navigate.
- Hard-code a value until a second caller needs another one.
- Handle errors where something can be done about them, usually at the boundary. Do not guard against states that cannot occur.
- Match the style of the surrounding code.
- Do not add unrequested features, refactors, docs or config.

## Before finishing
- Delete unused code, abandoned attempts, debug output and temporary files.
- Read the diff. Every changed line should trace to the task.
- Report lines added and removed, and any new dependency.

## Do not go too small
Some models under-solve when pushed toward minimal changes: two in one study lost 5-8 points. So:

- The tests decide whether it is done, not the line count.
- Keep validation of outside input, error handling at boundaries, security checks, limits and tests.
- If the task needs a refactor, do it and say why.

Quality also erodes over many iterations, and prompting alone does not stop it. Schedule a cleanup pass after every few features, with the tests as a guard.

## Project instruction files
Keep `AGENTS.md` or `CLAUDE.md` short: commands, hard constraints, and conventions that cannot be seen in the code. In one study, generated context files did not improve success and raised cost by over 20%, while instructions that were present were generally followed. Every line therefore has a price, so do not paste this skill into them.

## Stack
| Need | Start with | Move on when |
|---|---|---|
| State | SQLite | Several machines write at once |
| Search | `rg`, SQLite FTS5 | It measurably misses relevant items |
| Orchestration | A `for` loop | Branches, approvals or resumable steps appear |
| Tests and evals | pytest | Sandboxes or many parallel runs are needed |
| Traces | JSONL or SQLite | People need shared dashboards |
