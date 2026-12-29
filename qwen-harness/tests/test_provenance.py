"""The run manifest records the effective config and environment, is written once and never rewritten,
distinguishes user-set from default values, and never carries process-environment secrets."""

import json
import os
import tempfile
import unittest
from pathlib import Path

from fake_ollama import submit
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


if __name__ == "__main__":
    unittest.main()
