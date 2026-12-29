"""Fills the {{placeholders}} in prompt files. The wording itself lives in prompts/, never in code."""

import re
from collections.abc import Mapping

WORKFLOW_PROMPTS: Mapping[str, frozenset[str]] = {
    "rules": frozenset({"today", "skill_index"}),
    "brief": frozenset({"goal", "task", "position", "earlier_results", "notes"}),
    "submit_result": frozenset(),
    "rejected": frozenset({"problems"}),
    "nudge": frozenset(),
    "cut_off": frozenset(),
    "circling": frozenset(),
    "overthinking": frozenset(),
    "stuck": frozenset({"what"}),
    "report_blocked": frozenset(),
    "blocked_check": frozenset(),
    "wrap_up": frozenset({"left"}),
    "last_call": frozenset(),
    "review": frozenset(),
    "summarise": frozenset(),
}
_PLACEHOLDER = re.compile(r"\{\{\s*(\w+)\s*\}\}")


def prompt_problem(name: str, text: str) -> str | None:
    if name not in WORKFLOW_PROMPTS:
        return f"the workflow has no prompt called {name!r}. Expected one of: {', '.join(WORKFLOW_PROMPTS)}"
    unknown = sorted(set(_PLACEHOLDER.findall(text)) - WORKFLOW_PROMPTS[name])
    if unknown:
        known = ", ".join(sorted(WORKFLOW_PROMPTS[name])) or "none"
        return f"unknown placeholder {', '.join(unknown)}. Available here: {known}"
    return None


def fill(template: str, values: Mapping[str, str]) -> str:
    """Single pass, so placeholder-like text inside a value (such as the user's task) is left alone."""
    return _PLACEHOLDER.sub(lambda match: values[match.group(1)], template)
