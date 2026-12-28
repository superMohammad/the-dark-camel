import json
import sys
import tempfile
import threading
import time
import unittest
import urllib.request
import urllib.error
from http.server import ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from qwen_harness.web.server import JobManager, build_app


def _start_server(manager: JobManager) -> tuple[ThreadingHTTPServer, str]:
    handler = build_app(manager)
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    host, port = server.server_address
    return server, f"http://{host}:{port}"


def _http_json(url: str, method: str, payload: dict | None = None) -> tuple[int, dict]:
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    request = urllib.request.Request(url, data=data, method=method)
    if payload is not None:
        request.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            body = json.loads(response.read().decode("utf-8"))
            return response.status, body
    except urllib.error.HTTPError as error:
        body = json.loads(error.read().decode("utf-8") or "{}")
        return error.code, body


class WebServerTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.manager = JobManager(self.root)
        self.server, self.base = _start_server(self.manager)

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self._tmp.cleanup()

    def test_index_served(self) -> None:
        with urllib.request.urlopen(self.base + "/", timeout=5) as response:
            self.assertEqual(response.status, 200)
            body = response.read().decode("utf-8")
            self.assertIn("qwen-harness", body)
            self.assertIn("Execution graph", body)

    def test_static_assets_served(self) -> None:
        with urllib.request.urlopen(self.base + "/static/app.js", timeout=5) as response:
            self.assertEqual(response.status, 200)
            self.assertIn("EventSource", response.read().decode("utf-8"))

    def test_jobs_list_empty(self) -> None:
        status, body = _http_json(self.base + "/api/jobs", "GET")
        self.assertEqual(status, 200)
        self.assertEqual(body["jobs"], [])
        self.assertIn("defaults", body)
        self.assertEqual(body["defaults"]["context_window"], 131072)

    def test_post_requires_goal_and_tasks(self) -> None:
        status, body = _http_json(self.base + "/api/jobs", "POST", {})
        self.assertEqual(status, 400)
        self.assertIn("goal", body["error"])

        status, body = _http_json(self.base + "/api/jobs", "POST", {"goal": "x"})
        self.assertEqual(status, 400)
        self.assertIn("tasks", body["error"])

    def test_unknown_run_is_404(self) -> None:
        status, body = _http_json(self.base + "/api/jobs/nope", "GET")
        self.assertEqual(status, 404)
        self.assertIn("no job", body["error"])

    def test_artifacts_lists_sandbox_files(self) -> None:
        # Seed a fake run directly without starting a thread so we don't need Ollama.
        run_id = "fake-run"
        work_dir = self.root / run_id
        (work_dir / "sandbox" / "charts").mkdir(parents=True)
        chart_path = work_dir / "sandbox" / "charts" / "hello.png"
        chart_path.write_bytes(b"\x89PNG\r\n\x1a\nFAKE")
        trace_path = work_dir / "trace.jsonl"
        trace_path.write_text("")
        self.manager._jobs[run_id] = {
            "run_id": run_id,
            "work_dir": str(work_dir),
            "trace_path": str(trace_path),
            "state": "done",
            "spec": {},
            "started": time.time(),
            "ended": time.time(),
            "report": None,
            "error": None,
        }

        status, body = _http_json(self.base + f"/api/jobs/{run_id}/artifacts", "GET")
        self.assertEqual(status, 200)
        paths = [art["path"] for art in body["artifacts"]]
        self.assertIn("sandbox/charts/hello.png", paths)
        chart = next(art for art in body["artifacts"] if art["path"].endswith("hello.png"))
        self.assertEqual(chart["kind"], "chart")

    def test_artifact_download_blocks_escape(self) -> None:
        run_id = "escape"
        work_dir = self.root / run_id
        work_dir.mkdir(parents=True)
        (work_dir / "trace.jsonl").write_text("")
        self.manager._jobs[run_id] = {
            "run_id": run_id,
            "work_dir": str(work_dir),
            "trace_path": str(work_dir / "trace.jsonl"),
            "state": "done",
            "spec": {},
            "started": 0,
            "ended": 0,
            "report": None,
            "error": None,
        }
        request = urllib.request.Request(self.base + f"/api/jobs/{run_id}/file?path=../../etc/passwd")
        try:
            with urllib.request.urlopen(request, timeout=5) as response:
                self.fail(f"expected error, got {response.status}")
        except urllib.error.HTTPError as error:
            self.assertIn(error.code, (400, 403, 404, 500))
            body = json.loads(error.read().decode("utf-8") or "{}")
            self.assertIn("escape", body.get("error", "").lower() + body.get("error", "").lower())

    def test_stream_tails_trace_file(self) -> None:
        run_id = "stream"
        work_dir = self.root / run_id
        work_dir.mkdir(parents=True)
        trace_path = work_dir / "trace.jsonl"
        trace_path.write_text(json.dumps({"kind": "session.start", "ts": "2026-12-25T00:00:00"}) + "\n")
        self.manager._jobs[run_id] = {
            "run_id": run_id,
            "work_dir": str(work_dir),
            "trace_path": str(trace_path),
            "state": "done",
            "spec": {},
            "started": 0,
            "ended": 0,
            "report": {"ok": True},
            "error": None,
        }

        request = urllib.request.Request(self.base + f"/api/jobs/{run_id}/stream")
        with urllib.request.urlopen(request, timeout=5) as response:
            self.assertEqual(response.headers.get("Content-Type"), "text/event-stream; charset=utf-8")
            data = b""
            start = time.monotonic()
            while time.monotonic() - start < 3:
                chunk = response.fp.read1(1024) if hasattr(response.fp, "read1") else response.read(1024)
                if not chunk:
                    break
                data += chunk
                if b"job.finished" in data:
                    break
            text = data.decode("utf-8")
            self.assertIn("session.start", text)
            self.assertIn("job.finished", text)


if __name__ == "__main__":
    unittest.main()
