"""Run-level wiring for the new features: provider secrets, the provider-check endpoint and the report endpoint."""

import http.client
import json
import shutil
import tempfile
import threading
import unittest
from pathlib import Path

from test_providers import FakeProvider

from qwen_harness import provenance
from qwen_harness.web.runs import RunManager
from qwen_harness.web.server import Server, build_handler

PROJECT = Path(__file__).resolve().parents[1]
DEAD = "http://127.0.0.1:1/v1"  # nothing listens here; the background worker fails fast and leaves the files intact


class RunFeatures(unittest.TestCase):
    def setUp(self) -> None:
        self.folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.folder, True)
        self.project = self.folder / "project"
        for name in ("agents", "checks", "plugins", "prompts", "skills"):
            shutil.copytree(PROJECT / name, self.project / name)
        data = self.folder / "data"
        data.mkdir()
        self.manager = RunManager(self.project, data)
        self.server = Server(("127.0.0.1", 0), build_handler(self.manager, self.project))
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.addCleanup(self.manager._lock_file.close)

    def api(self, method: str, path: str, body: object = None) -> tuple[int, object]:
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
        payload = json.dumps(body).encode() if body is not None else None
        connection.request(method, path, payload, {"Content-Type": "application/json"})
        response = connection.getresponse()
        data = response.read()
        connection.close()
        return response.status, data

    def create(self, **spec: object) -> dict:
        base = {"agent": "pentest", "steps": ["test it"], "base_url": DEAD}
        status, data = self.api("POST", "/api/runs", {**base, **spec})
        self.assertEqual(status, 201, data)
        return json.loads(data)

    # ---- provider secrets ----

    def test_openai_key_is_kept_out_of_spec_run_and_provenance(self) -> None:
        run = self.create(provider="openai", model="gpt-x", api_key="sk-TOP-SECRET")
        self.assertEqual(run["spec"]["provider"], "openai")
        self.assertNotIn("api_key", run["spec"])
        run_folder = Path(run["folder"]).parent
        self.assertNotIn("sk-TOP-SECRET", (run_folder / "run.json").read_text())
        manifest = provenance.read(run_folder)
        self.assertNotIn("sk-TOP-SECRET", json.dumps(manifest))
        secret = json.loads((run_folder / "secret.json").read_text())
        self.assertEqual(secret["api_key"], "sk-TOP-SECRET")

    def test_ollama_run_writes_no_secret_file(self) -> None:
        run = self.create(provider="ollama", model="m", base_url="http://127.0.0.1:1")
        self.assertFalse((Path(run["folder"]).parent / "secret.json").exists())

    def test_finding_sweeps_passes_through_to_the_spec(self) -> None:
        run = self.create(finding_sweeps=4)
        self.assertEqual(run["spec"]["finding_sweeps"], 4)

    # ---- provider-check endpoint ----

    def test_provider_check_reports_openai_health(self) -> None:
        fake = FakeProvider(lambda body: [], ["gpt-x", "gpt-y"])
        self.addCleanup(fake.close)
        status, data = self.api("POST", "/api/provider-check",
                                {"provider": "openai", "base_url": fake.url, "model": "gpt-x", "api_key": "k"})
        self.assertEqual(status, 200, data)
        body = json.loads(data)
        self.assertTrue(body["health"]["reachable"])
        self.assertEqual(body["health"]["problems"], [])

    def test_provider_check_rejects_non_object(self) -> None:
        status, _ = self.api("POST", "/api/provider-check", [1, 2, 3])
        self.assertEqual(status, 400)

    # ---- report endpoint ----

    def test_report_endpoint_returns_pdf(self) -> None:
        run = self.create()
        work = Path(run["folder"])
        work.mkdir(parents=True, exist_ok=True)
        report = {
            "target": "http://localhost:3000",
            "summary": {"en": "One flaw was found.", "ar": "اكتُشف خلل واحد."},
            "findings": [{
                "id": "F1", "title": {"en": "SQLi", "ar": "حقن SQL"}, "severity": "critical", "wstg": "WSTG-INPV-05",
                "description": {"en": "Injectable `q`.", "ar": "المعامل `q` قابل للحقن."},
                "impact": {"en": "DB read.", "ar": "قراءة قاعدة البيانات."},
                "steps": {"en": "Send a payload.", "ar": "أرسل حمولة."},
                "remediation": {"en": "Parameterize.", "ar": "استخدم استعلامات مُعاملة."},
            }],
        }
        (work / "report.json").write_text(json.dumps(report), encoding="utf-8")
        for lang in ("en", "ar"):
            status, data = self.api("GET", f"/api/runs/{run['id']}/report?lang={lang}")
            self.assertEqual(status, 200, lang)
            self.assertTrue(data.startswith(b"%PDF-"), lang)

    def test_report_endpoint_rejects_bad_language(self) -> None:
        run = self.create()
        status, _ = self.api("GET", f"/api/runs/{run['id']}/report?lang=fr")
        self.assertEqual(status, 400)


if __name__ == "__main__":
    unittest.main()
