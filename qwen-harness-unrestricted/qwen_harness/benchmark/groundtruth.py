"""Host-side reference labels for sampling and evaluation."""

import csv
from dataclasses import dataclass
from pathlib import Path

GROUND_TRUTH_NAME = "expectedresults-1.2.csv"

# The human-readable name and canonical CWE of each Benchmark category, used for the probe task text
# and for grouping the report. The authoritative CWE for scoring always comes from the CSV itself.
CATEGORY_LABELS: dict[str, str] = {
    "cmdi": "OS command injection",
    "crypto": "weak or broken encryption",
    "hash": "weak password hashing",
    "ldapi": "LDAP injection",
    "pathtraver": "path traversal",
    "securecookie": "sensitive cookie sent without the Secure flag",
    "sqli": "SQL injection",
    "trustbound": "trust-boundary violation",
    "weakrand": "weak randomness",
    "xpathi": "XPath injection",
    "xss": "cross-site scripting",
}


@dataclass(frozen=True)
class TestCase:
    """One Benchmark endpoint and its true label."""

    name: str  # e.g. "BenchmarkTest00001"
    category: str  # e.g. "sqli"
    is_real: bool  # True if genuinely exploitable, False if a safe decoy
    cwe: int  # the CWE this case is (or only appears to be) about


def load_ground_truth(path: Path) -> dict[str, TestCase]:
    """Parse expectedresults-1.2.csv into a mapping from test id to its true label."""
    cases: dict[str, TestCase] = {}
    for record in csv.reader(path.read_text(encoding="utf-8").splitlines()):
        if len(record) < 4 or record[0].strip().startswith("#"):
            continue
        name, category, real, cwe = (field.strip() for field in record[:4])
        if not name or not cwe.isdigit():
            continue
        cases[name] = TestCase(name=name, category=category, is_real=real.lower() == "true", cwe=int(cwe))
    if not cases:
        raise ValueError(f"no Benchmark test cases parsed from {path}")
    return cases
