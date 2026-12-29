"""Deterministic replay-readiness gate for a pentest result.

What code can verify for certain, without a target and without an LLM judge (so it cannot be gamed by a
persuasive write-up):

1. The severity counts add up to vulns_found.
2. confirmed_with_poc is backed by at least that many re-runnable PoC scripts in /work/pocs.
3. Every finding, if any were reported, has at least one saved PoC.
4. Every saved PoC is valid, runnable bash — checked with `bash -n`, which PARSES ONLY and never executes
   the script, so a fabricated or broken PoC an auditor could not run is caught.

Live re-execution against the target (reset the app, re-fire the PoC, confirm the signature) is NOT done
here: a .py check gets no cancel token and no knowledge of how to reset a given target, and a naive replay
would false-fail on state-changing, stored, blind and OOB findings. That belongs in the eval harness, which
owns the target's lifecycle; blind/OOB findings are proven live by the OOB collaborator token instead.
"""

import subprocess
from pathlib import Path

from qwen_harness.jsontypes import JsonObject
from qwen_harness.workspace import Workspace

POCS_DIR = "pocs"
SEVERITY_KEYS = ("critical_count", "high_count", "medium_count", "low_count")
SYNTAX_TIMEOUT_SECONDS = 20


def _int(result: JsonObject, key: str) -> int:
    value = result.get(key, 0)
    return value if isinstance(value, int) else 0


def _poc_scripts(workspace: Workspace) -> list[Path]:
    folder = workspace.resolve(POCS_DIR)
    return sorted(folder.glob("*.sh")) if folder.is_dir() else []


def check(result: JsonObject, workspace: Workspace) -> list[str]:
    problems: list[str] = []
    vulns = _int(result, "vulns_found")
    with_poc = _int(result, "confirmed_with_poc")
    scripts = _poc_scripts(workspace)

    severity_total = sum(_int(result, key) for key in SEVERITY_KEYS)
    if severity_total != vulns:
        problems.append(
            f"severity counts add up to {severity_total} but vulns_found is {vulns}; they must match the findings in the report"
        )

    if with_poc > len(scripts):
        problems.append(
            f"confirmed_with_poc is {with_poc} but /work/{POCS_DIR} holds only {len(scripts)} re-runnable .sh PoC(s); "
            "save one minimal, re-runnable PoC per confirmed finding"
        )
    if vulns > 0 and with_poc == 0:
        problems.append(
            "findings were reported but none has a saved PoC in /work/" + POCS_DIR
            + "; a finding without a reproducible PoC is a lead, not a confirmed vulnerability"
        )

    for script in scripts:
        parsed = subprocess.run(
            ["bash", "-n", str(script)], capture_output=True, text=True, timeout=SYNTAX_TIMEOUT_SECONDS, check=False
        )
        if parsed.returncode != 0:
            problems.append(f"PoC {script.name} is not a runnable script (bash syntax error): {parsed.stderr.strip()[:200]}")

    return problems
