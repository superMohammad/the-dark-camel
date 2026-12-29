"""The js_recon plugin: endpoint and secret extraction from a saved JS/HTML file under /work."""

import shutil
import tempfile
import unittest
from pathlib import Path

from qwen_harness.cancel import CancelToken
from qwen_harness.catalog import ToolContext, load_catalog
from qwen_harness.workspace import Workspace

PROJECT = Path(__file__).resolve().parents[1]

SAMPLE_JS = """
const API = "https://api.example.com/v2/users";
fetch('/rest/admin/application-version');
axios.post("/api/Feedbacks", body);
const key = "AKIAIOSFODNN7EXAMPLE";
const googleKey = 'AIzaSyA1234567890abcdefghijklmnopqrstuv';
const token = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjMifQ.c2lnbmF0dXJlX2hlcmU";
const config = { client_secret: 'sup3r-s3cret-value' };
"""


class JsReconTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp())
        self.context = ToolContext(Workspace(self.root, None, True), CancelToken(), 100_000)
        self.tools = load_catalog(PROJECT).tools

    def tearDown(self) -> None:
        shutil.rmtree(self.root, ignore_errors=True)

    def write(self, name: str, text: str) -> None:
        (self.root / name).write_text(text, encoding="utf-8")

    def run_tool(self, **arguments: object) -> str:
        return self.tools["js_extract"].run(dict(arguments), self.context)

    def test_finds_endpoints_and_secrets(self) -> None:
        self.write("main.js", SAMPLE_JS)
        result = self.run_tool(path="/work/main.js")
        self.assertIn("https://api.example.com/v2/users", result)
        self.assertIn("/rest/admin/application-version", result)
        self.assertIn("/api/Feedbacks", result)
        self.assertIn("AKIAIOSFODNN7EXAMPLE", result)
        self.assertIn("AIzaSyA1234567890abcdefghijklmnopqrstuv", result)
        self.assertIn("JSON Web Token", result)
        self.assertIn("sup3r-s3cret-value", result)

    def test_clean_file_reports_nothing(self) -> None:
        self.write("clean.js", "const sum = (a, b) => a + b;\nexport default sum;\n")
        self.assertEqual(self.run_tool(path="/work/clean.js"), "No endpoints or secrets matched in this file.")

    def test_missing_file_is_rejected(self) -> None:
        with self.assertRaises(FileNotFoundError):
            self.run_tool(path="/work/nope.js")

    def test_path_outside_work_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            self.run_tool(path="/etc/passwd")


if __name__ == "__main__":
    unittest.main()
