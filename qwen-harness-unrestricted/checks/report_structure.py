"""Validate the agent-filled structured report at /work/report.json and feed precise problems back to the agent.

The agent does not write the final PDF; it fills a fixed template (report.json), and this check verifies that it was
filled correctly so the rendered report cannot be half-empty or English-only on the Arabic side. Every problem is
specific and actionable — it names the finding and the exact field to fix — because the retry loop shows these texts
straight to the agent.

The gate only applies once the submitted result claims at least one vulnerability (vulns_found >= 1): a recon step
that found nothing is not asked for a findings report. There is no fallback renderer — a run that skips or breaks the
template produces no report, so this check is the only thing standing between the agent and a broken deliverable.
"""

import json
import re
from collections.abc import Mapping
from pathlib import Path

from qwen_harness.jsontypes import JsonObject
from qwen_harness.workspace import Workspace

REPORT_FILE = "report.json"
SEVERITIES = ("critical", "high", "medium", "low")
BILINGUAL_FIELDS = ("title", "description", "impact", "steps", "remediation")
ARABIC = re.compile(r"[\u0600-\u06FF\u0750-\u077F\u08A0-\u08FF\uFB50-\uFDFF\uFE70-\uFEFF]")


def _int(result: JsonObject, key: str) -> int:
    value = result.get(key, 0)
    return value if isinstance(value, int) and not isinstance(value, bool) else 0


def _bilingual(where: str, container: object, key: str) -> list[str]:
    value = container.get(key) if isinstance(container, Mapping) else None
    if not isinstance(value, Mapping):
        return [f"{where}: '{key}' must be an object with 'en' and 'ar' text — fill both languages"]
    problems: list[str] = []
    english = str(value.get("en", "")).strip()
    arabic = str(value.get("ar", "")).strip()
    if not english:
        problems.append(f"{where}: '{key}.en' is empty — write the English {key}")
    if not arabic:
        problems.append(f"{where}: '{key}.ar' is empty — write the Arabic {key}")
    elif not ARABIC.search(arabic):
        problems.append(
            f"{where}: '{key}.ar' has no Arabic letters — it looks like English was pasted in; write it in Arabic"
        )
    return problems


def _finding(index: int, finding: object, result: JsonObject, root: Path, seen_ids: set[str]) -> list[str]:
    where = f"finding #{index + 1}"
    if not isinstance(finding, Mapping):
        return [f"{where}: each finding must be an object"]
    fid = str(finding.get("id", "")).strip()
    if not fid:
        problems = [f"{where}: 'id' is empty — give it a short id like F1"]
    else:
        where = f"finding {fid}"
        problems = []
        if fid in seen_ids:
            problems.append(f"{where}: id '{fid}' is used by another finding — ids must be unique")
        seen_ids.add(fid)
    severity = str(finding.get("severity", "")).strip().lower()
    if severity not in SEVERITIES:
        problems.append(f"{where}: 'severity' must be one of {', '.join(SEVERITIES)} (got '{severity}')")
    if not str(finding.get("wstg", "")).strip():
        problems.append(f"{where}: 'wstg' is empty — cite the OWASP WSTG id you tested, e.g. WSTG-ATHZ-04")
    for field in BILINGUAL_FIELDS:
        problems.extend(_bilingual(where, finding, field))
    poc = str(finding.get("poc", "")).strip()
    request = str(finding.get("request", "")).strip()
    response = str(finding.get("response", "")).strip()
    if poc and not (root / poc).is_file():
        problems.append(f"{where}: poc '{poc}' was not found under /work — save the PoC there and reference its path")
    if not poc and not (request and response):
        problems.append(
            f"{where}: no exploitation proof — reference a 'poc' file, or include the raw 'request' and 'response'"
        )
    shots = finding.get("screenshots")
    for shot_index, shot in enumerate(shots if isinstance(shots, list) else []):
        name = str(shot).strip()
        if not (root / name).is_file():
            problems.append(f"{where}: screenshots[{shot_index}] '{name}' was not found under /work")
    return problems


def check(result: JsonObject, workspace: Workspace) -> list[str]:
    vulns = _int(result, "vulns_found")
    if vulns < 1:
        return []
    path = workspace.resolve(REPORT_FILE)
    if not path.is_file():
        return [
            (f"the report was not filled: /work/{REPORT_FILE} is missing. Fill the template with 'target', 'summary' "
             "(en and ar), and one entry in 'findings' per confirmed vulnerability, then submit again")
        ]
    try:
        report = json.loads(path.read_text(encoding="utf-8"))
    except ValueError as error:
        return [f"/work/{REPORT_FILE} is not valid JSON ({error}); fix the syntax and submit again"]
    if not isinstance(report, Mapping):
        return [f"/work/{REPORT_FILE} must be a JSON object with 'target', 'summary' and 'findings'"]

    problems: list[str] = []
    if not str(report.get("target", "")).strip():
        problems.append("report.json: 'target' is empty — name the system you assessed")
    problems.extend(_bilingual("report.json", report, "summary"))

    findings = report.get("findings")
    if not isinstance(findings, list) or not findings:
        problems.append("report.json: 'findings' must be a non-empty list — add one finding per confirmed vulnerability")
        return problems

    root = workspace.root.resolve()
    seen_ids: set[str] = set()
    tally = {severity: 0 for severity in SEVERITIES}
    for index, finding in enumerate(findings):
        problems.extend(_finding(index, finding, result, root, seen_ids))
        if isinstance(finding, Mapping):
            severity = str(finding.get("severity", "")).strip().lower()
            if severity in tally:
                tally[severity] += 1

    if len(findings) != vulns:
        problems.append(
            f"report.json lists {len(findings)} finding(s) but vulns_found is {vulns}; every confirmed finding "
            "must appear in the report and the counts must match"
        )
    for severity in SEVERITIES:
        claimed = _int(result, f"{severity}_count")
        if tally[severity] != claimed:
            problems.append(
                f"report.json has {tally[severity]} {severity} finding(s) but {severity}_count is {claimed}; "
                "make the report match the severities you submitted"
            )
    return problems
