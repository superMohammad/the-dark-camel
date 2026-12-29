"""The PoC replay-readiness check objects only on deterministic, non-circular contradictions."""

import importlib.util
import tempfile
import unittest
from pathlib import Path

from qwen_harness.jsontypes import JsonObject
from qwen_harness.workspace import Workspace

_spec = importlib.util.spec_from_file_location("vuln_poc_replay", Path("checks/vuln_poc_replay.py"))
assert _spec is not None and _spec.loader is not None
_module = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_module)
check = _module.check


def _clean_result() -> JsonObject:
    return {"vulns_found": 2, "confirmed_with_poc": 2, "critical_count": 1, "high_count": 1,
            "medium_count": 0, "low_count": 0, "attack_chains": []}


class VulnPocReplay(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp())
        self.workspace = Workspace(root=self.root, commands=(), internet=False)
        pocs = self.root / "pocs"
        pocs.mkdir()
        (pocs / "idor.sh").write_text("#!/bin/bash\ncurl -s http://127.0.0.1:8080/api/users/2\n", encoding="utf-8")
        (pocs / "sqli.sh").write_text("#!/bin/bash\nsqlmap -u 'http://127.0.0.1:8080/?id=1' --batch\n", encoding="utf-8")

    def test_consistent_result_with_valid_pocs_passes(self) -> None:
        self.assertEqual(check(_clean_result(), self.workspace), [])

    def test_severity_counts_must_sum_to_vulns(self) -> None:
        result = {**_clean_result(), "high_count": 5}
        problems = check(result, self.workspace)
        self.assertTrue(any("add up to" in p for p in problems))

    def test_claiming_more_pocs_than_saved_objects(self) -> None:
        result = {**_clean_result(), "confirmed_with_poc": 9, "critical_count": 9, "high_count": 0, "vulns_found": 9}
        problems = check(result, self.workspace)
        self.assertTrue(any("re-runnable .sh PoC" in p for p in problems))

    def test_findings_without_any_poc_objects(self) -> None:
        empty = Path(tempfile.mkdtemp())
        workspace = Workspace(root=empty, commands=(), internet=False)
        result = {**_clean_result(), "confirmed_with_poc": 0}
        problems = check(result, workspace)
        self.assertTrue(any("not a confirmed vulnerability" in p for p in problems))

    def test_unrunnable_poc_is_caught_without_executing_it(self) -> None:
        # A PoC that would delete a file if run, but is broken bash: bash -n never executes it.
        marker = self.root / "canary"
        marker.write_text("intact", encoding="utf-8")
        (self.root / "pocs" / "broken.sh").write_text(
            f"#!/bin/bash\nif then rm -f {marker}\n", encoding="utf-8")
        result = {**_clean_result(), "vulns_found": 3, "confirmed_with_poc": 3, "critical_count": 2}
        problems = check(result, self.workspace)
        self.assertTrue(any("broken.sh" in p and "syntax error" in p for p in problems))
        self.assertEqual(marker.read_text(encoding="utf-8"), "intact")  # never executed


if __name__ == "__main__":
    unittest.main()
