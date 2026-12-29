"""Validate recorded predictions without coercing malformed results to negatives."""

import json
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from qwen_harness.jsontypes import JsonObject


@dataclass(frozen=True)
class Finding:
    """One raw vulnerability claim about a test endpoint."""

    test_id: str
    cwe: int
    vulnerable: bool


@dataclass(frozen=True)
class Prediction:
    """The single verdict kept for a test id after de-duplication."""

    test_id: str
    vulnerable: bool
    cwe: int | None  # the flagged CWE when vulnerable, else None


def finding_from_result(result: JsonObject, test_id: str) -> Finding:
    vulnerable, cwe = result.get("vulnerable"), result.get("cwe")
    if result.get("benchmark_test", test_id) != test_id or type(vulnerable) is not bool or type(cwe) is not int:
        raise ValueError(f"Invalid identifier or verdict types for {test_id}")
    if cwe < 0 or vulnerable != (cwe > 0):
        raise ValueError(f"Inconsistent label for {test_id}")
    return Finding(test_id, cwe, vulnerable)


def dedupe(findings: Iterable[Finding]) -> dict[str, Prediction]:
    predictions: dict[str, Prediction] = {}
    for f in findings:
        if f.test_id in predictions or f.cwe < 0 or f.vulnerable != (f.cwe > 0):
            raise ValueError(f"Duplicate or inconsistent prediction for {f.test_id}")
        predictions[f.test_id] = Prediction(f.test_id, f.vulnerable, f.cwe if f.vulnerable else None)
    return predictions


def read_run_result(run_dir: Path) -> JsonObject | None:
    """Read the last submitted result from a completed run folder's run.json, or None if absent."""
    run_file = run_dir / "run.json"
    if not run_file.exists():
        return None
    run = json.loads(run_file.read_text(encoding="utf-8"))
    results = run.get("results")
    if not isinstance(results, list) or not results:
        return None
    last = results[-1]
    return last if isinstance(last, dict) else None
