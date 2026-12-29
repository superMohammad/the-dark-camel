"""The report_structure check: it gates only when findings are claimed, and returns precise, per-field problems."""

import copy
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path

from qwen_harness.jsontypes import JsonObject
from qwen_harness.workspace import Workspace

_CHECK = Path(__file__).resolve().parent.parent / "checks" / "report_structure.py"
_spec = importlib.util.spec_from_file_location("report_structure", _CHECK)
assert _spec is not None and _spec.loader is not None
_module = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_module)
check = _module.check


def _result() -> JsonObject:
    return {"vulns_found": 1, "confirmed_with_poc": 1, "critical_count": 1, "high_count": 0,
            "medium_count": 0, "low_count": 0}


def _report() -> dict:
    return {
        "target": "http://localhost:3000",
        "summary": {"en": "One serious flaw was found.", "ar": "اكتُشف خلل خطير واحد."},
        "findings": [{
            "id": "F1",
            "title": {"en": "SQL injection", "ar": "حقن SQL"},
            "severity": "critical",
            "wstg": "WSTG-INPV-05",
            "description": {"en": "`q` is injectable.", "ar": "المعامل `q` قابل للحقن."},
            "impact": {"en": "DB read.", "ar": "قراءة قاعدة البيانات."},
            "steps": {"en": "Send a payload.", "ar": "أرسل حمولة."},
            "poc": "pocs/sqli.sh",
            "screenshots": ["shots/sqli.png"],
            "remediation": {"en": "Parameterize.", "ar": "استخدم استعلامات مُعاملة."},
        }],
        "attack_chains": [{"en": "SQLi -> takeover.", "ar": "حقن SQL ← استيلاء."}],
    }


class ReportStructure(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp())
        self.workspace = Workspace(root=self.root, commands=(), internet=False)
        (self.root / "pocs").mkdir()
        (self.root / "pocs" / "sqli.sh").write_text("#!/bin/bash\ncurl x\n", encoding="utf-8")
        (self.root / "shots").mkdir()
        (self.root / "shots" / "sqli.png").write_bytes(b"\x89PNG\r\n")

    def _write(self, report: object) -> None:
        (self.root / "report.json").write_text(json.dumps(report), encoding="utf-8")

    def test_complete_report_passes(self) -> None:
        self._write(_report())
        self.assertEqual(check(_result(), self.workspace), [])

    def test_recon_step_with_no_findings_is_not_gated(self) -> None:
        # No report.json at all, but nothing was claimed — the step is not a findings report.
        self.assertEqual(check({"vulns_found": 0}, self.workspace), [])

    def test_missing_report_is_reported(self) -> None:
        problems = check(_result(), self.workspace)
        self.assertTrue(any("report.json is missing" in p for p in problems))

    def test_invalid_json_is_reported(self) -> None:
        (self.root / "report.json").write_text("{ not json", encoding="utf-8")
        problems = check(_result(), self.workspace)
        self.assertTrue(any("not valid JSON" in p for p in problems))

    def test_missing_arabic_is_reported(self) -> None:
        report = _report()
        report["findings"][0]["impact"]["ar"] = ""
        self._write(report)
        problems = check(_result(), self.workspace)
        self.assertTrue(any("'impact.ar' is empty" in p for p in problems))

    def test_english_pasted_into_arabic_is_reported(self) -> None:
        report = _report()
        report["findings"][0]["description"]["ar"] = "The q is injectable."
        self._write(report)
        problems = check(_result(), self.workspace)
        self.assertTrue(any("no Arabic letters" in p for p in problems))

    def test_missing_poc_file_is_reported(self) -> None:
        report = _report()
        report["findings"][0]["poc"] = "pocs/missing.sh"
        self._write(report)
        problems = check(_result(), self.workspace)
        self.assertTrue(any("poc 'pocs/missing.sh' was not found" in p for p in problems))

    def test_missing_screenshot_file_is_reported(self) -> None:
        report = _report()
        report["findings"][0]["screenshots"] = ["shots/missing.png"]
        self._write(report)
        problems = check(_result(), self.workspace)
        self.assertTrue(any("shots/missing.png' was not found" in p for p in problems))

    def test_bad_severity_is_reported(self) -> None:
        report = _report()
        report["findings"][0]["severity"] = "spicy"
        self._write(report)
        problems = check(_result(), self.workspace)
        self.assertTrue(any("'severity' must be one of" in p for p in problems))

    def test_count_mismatch_is_reported(self) -> None:
        self._write(_report())
        problems = check({**_result(), "vulns_found": 2, "high_count": 1}, self.workspace)
        self.assertTrue(any("lists 1 finding" in p for p in problems))

    def test_duplicate_ids_are_reported(self) -> None:
        report = _report()
        second = copy.deepcopy(report["findings"][0])
        report["findings"].append(second)
        self._write(report)
        problems = check({**_result(), "vulns_found": 2, "critical_count": 2}, self.workspace)
        self.assertTrue(any("ids must be unique" in p for p in problems))

    def test_missing_proof_is_reported(self) -> None:
        report = _report()
        del report["findings"][0]["poc"]
        self._write(report)
        problems = check(_result(), self.workspace)
        self.assertTrue(any("no exploitation proof" in p for p in problems))


if __name__ == "__main__":
    unittest.main()
