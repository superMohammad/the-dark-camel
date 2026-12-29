"""The run manifest records the effective config and environment, is written once and never rewritten,
distinguishes user-set from default values, and never carries process-environment secrets."""

import json
import os
import tempfile
import unittest
from pathlib import Path

from fake_ollama import call, submit
from test_app import AppCase

from qwen_harness import provenance, state
from qwen_harness.config import parse_spec

PROJECT = Path(__file__).resolve().parents[1]
# An unreachable base_url (port 1 refuses at once) keeps the model/version lookups offline and fast.
RAW = {"steps": ["do it"], "seed": 7, "base_url": "http://127.0.0.1:1"}


class ManifestTests(unittest.TestCase):
    def setUp(self) -> None:
        self.folder = Path(tempfile.mkdtemp())
        self.spec = parse_spec(dict(RAW), {})

    def _build(self) -> dict:
        return provenance.build(PROJECT, "run-x", 123.0, self.spec, RAW, {}, ("plain",))

    def test_manifest_has_the_expected_sections(self) -> None:
        manifest = self._build()
        self.assertEqual(manifest["manifest_version"], provenance.MANIFEST_VERSION)
        self.assertEqual(manifest["experiment"], {"run_id": "run-x", "created": 123.0})
        self.assertEqual(manifest["configuration"]["effective"]["seed"], 7)
        self.assertEqual(manifest["database"]["schema_version"], state.SCHEMA_VERSION)
        self.assertIn("python", manifest["runtime"])
        self.assertIn("commit", manifest["source_control"])
        self.assertEqual(manifest["model"]["installed"], None)  # unreachable, so explicitly unknown

    def test_config_sources_separate_user_from_default(self) -> None:
        source = self._build()["configuration"]["source"]
        self.assertEqual(source["seed"], "user")
        self.assertEqual(source["steps"], "user")
        self.assertEqual(source["temperature"], "default")

    def test_written_once_and_never_rewritten(self) -> None:
        provenance.write(self.folder, PROJECT, "run-x", 123.0, self.spec, RAW, {}, ())
        first = provenance.read(self.folder)
        other = parse_spec({"steps": ["do it"], "seed": 999, "base_url": "http://127.0.0.1:1"}, {})
        provenance.write(self.folder, PROJECT, "run-x", 456.0, other, RAW, {}, ())
        self.assertEqual(provenance.read(self.folder), first)  # the second write left the manifest alone

    def test_no_environment_secret_leaks_into_the_manifest(self) -> None:
        os.environ["QWEN_TEST_SECRET"] = "SUPERSECRET-TOKEN-7f3a"
        try:
            dumped = json.dumps(self._build())
        finally:
            del os.environ["QWEN_TEST_SECRET"]
        self.assertNotIn("SUPERSECRET-TOKEN-7f3a", dumped)

    def test_two_manifests_are_comparable(self) -> None:
        other_spec = parse_spec({"steps": ["do it"], "seed": 8, "base_url": "http://127.0.0.1:1"}, {})
        mine = self._build()
        theirs = provenance.build(PROJECT, "run-y", 123.0, other_spec, RAW, {}, ("plain",))
        self.assertNotEqual(mine["configuration"]["effective"]["seed"], theirs["configuration"]["effective"]["seed"])

    def test_drift_reports_only_real_changes(self) -> None:
        manifest = self._build()
        self.assertEqual(provenance.drift(manifest, manifest), [])
        changed = json.loads(json.dumps(manifest))
        changed["evaluation"]["criteria_fingerprint"] = "something-else"
        self.assertEqual(provenance.drift(manifest, changed), ["the checks or review criteria"])

    def test_an_unknown_value_is_not_counted_as_drift(self) -> None:
        known = json.loads(json.dumps(self._build()))
        known["model"]["digest"] = "abc123"
        unknown = json.loads(json.dumps(known))
        unknown["model"]["digest"] = None  # Ollama unreachable at resume must not look like a changed model
        self.assertEqual(provenance.drift(known, unknown), [])


class ManifestWrittenOnCreate(AppCase):
    def test_creating_a_run_writes_its_manifest(self) -> None:
        self.model(lambda body, n: submit())
        run_id = self.launch("do it", seed=42)
        folder = self.manager.trace_path(run_id).parent
        manifest = provenance.read(folder)
        self.assertIsNotNone(manifest)
        assert manifest is not None
        self.assertEqual(manifest["experiment"]["run_id"], run_id)
        self.assertEqual(manifest["configuration"]["effective"]["seed"], 42)
        self.finished(run_id)


class DriftOnResume(AppCase):
    """When a job is continued after its checks or model changed, the manifest makes that visible, and a
    strict policy refuses the resume rather than let a changed run pass for a controlled one."""

    def _blocked_run(self, **settings: object) -> str:
        self.model(lambda body, n: {"calls": [call("report_blocked", reason="x", tried=["y"], need="z")]})
        run_id = self.launch("do it", **settings)
        self.assertEqual(self.finished(run_id)["status"], "blocked")
        return run_id

    def _tamper_criteria(self, run_id: str) -> None:
        path = self.manager.trace_path(run_id).parent / "manifest.json"
        manifest = json.loads(path.read_text())
        manifest["evaluation"]["criteria_fingerprint"] = "changed-since-start"
        path.write_text(json.dumps(manifest))

    def test_warn_policy_notes_the_change_and_still_continues(self) -> None:
        run_id = self._blocked_run()
        self._tamper_criteria(run_id)
        status, _ = self.api("POST", f"/api/runs/{run_id}/resume", {"answer": "go"})
        self.assertEqual(status, 200)
        self.finished(run_id)
        self.assertIn("The environment changed since this run started", [node.title for node in self.nodes(run_id)])

    def test_strict_policy_refuses_the_resume(self) -> None:
        run_id = self._blocked_run(drift_policy="strict")
        self._tamper_criteria(run_id)
        status, error = self.api("POST", f"/api/runs/{run_id}/resume", {"answer": "go"})
        self.assertEqual(status, 409)
        self.assertIn("strict drift policy", error["error"])


if __name__ == "__main__":
    unittest.main()
