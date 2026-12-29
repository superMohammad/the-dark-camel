"""The playwright_browser plugin against a real local JS page: rendering, captured requests, in-page
eval and screenshots, and job-scoped cleanup. Skipped when Playwright or its Chromium build is unavailable."""

import shutil
import sys
import tempfile
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread

from qwen_harness import resources
from qwen_harness.cancel import CancelToken
from qwen_harness.catalog import ToolContext, load_catalog
from qwen_harness.workspace import Workspace

PROJECT = Path(__file__).resolve().parents[1]

PAGE = b"""<!doctype html><html><head><title>Start</title></head><body>
<div id="out">loading</div>
<script>
  localStorage.setItem('token', 'abc123');
  fetch('/api/widgets').then(r => r.json()).then(d => {
    document.getElementById('out').textContent = 'widgets: ' + d.count;
  });
</script></body></html>"""


def _browser_available() -> bool:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        return False
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True, args=["--no-sandbox"])
            browser.close()
        return True
    except Exception:  # noqa: BLE001 - any launch failure means the smoke test cannot run
        return False


class _Handler(BaseHTTPRequestHandler):
    def log_message(self, *_: object) -> None:
        pass

    def do_GET(self) -> None:
        if self.path == "/api/widgets":
            body = b'{"count": 3}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
        else:
            body = PAGE
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


@unittest.skipUnless(_browser_available(), "Playwright Chromium is not available")
class PlaywrightBrowserTests(unittest.TestCase):
    def setUp(self) -> None:
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        Thread(target=self.server.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"
        self.root = Path(tempfile.mkdtemp())
        self.context = ToolContext(Workspace(self.root, None, True), CancelToken(), 100_000)
        self.tools = load_catalog(PROJECT).tools

    def tearDown(self) -> None:
        self.tools["browser_close"].run({}, self.context)
        self.server.shutdown()
        self.server.server_close()
        shutil.rmtree(self.root, ignore_errors=True)

    def run_tool(self, tool: str, **arguments: object) -> str:
        return self.tools[tool].run(dict(arguments), self.context)

    def test_renders_js_and_captures_requests(self) -> None:
        page = self.run_tool("browser_goto", url=self.base)
        self.assertIn("HTTP 200", page)
        self.assertIn("Title: Start", page)
        self.assertIn("widgets: 3", page)  # text only exists after the fetch's JS runs

        network = self.run_tool("browser_network")
        self.assertIn("/api/widgets", network)

        html = sorted((self.root / ".browser").glob("*.html"))
        self.assertEqual(len(html), 1)

    def test_eval_reads_storage(self) -> None:
        self.run_tool("browser_goto", url=self.base)
        self.assertIn("abc123", self.run_tool("browser_eval", expression="localStorage.getItem('token')"))

    def test_screenshot_is_saved(self) -> None:
        self.run_tool("browser_goto", url=self.base)
        message = self.run_tool("browser_screenshot", name="home")
        self.assertIn("/work/shots/home.png", message)
        self.assertTrue((self.root / "shots" / "home.png").is_file())

    def test_absolute_url_required(self) -> None:
        with self.assertRaises(ValueError):
            self.run_tool("browser_goto", url="/relative")


@unittest.skipUnless(_browser_available(), "Playwright Chromium is not available")
class BrowserCleanupTests(unittest.TestCase):
    """A job that never calls browser_close must still have its Chromium freed when the job ends."""

    def setUp(self) -> None:
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        Thread(target=self.server.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"
        self.root = Path(tempfile.mkdtemp())
        self.key = str(self.root.resolve())
        self.context = ToolContext(Workspace(self.root, None, True), CancelToken(), 100_000)
        self.tools = load_catalog(PROJECT).tools
        self.plugin = sys.modules["qwen_plugin_playwright_browser"]

    def tearDown(self) -> None:
        resources.close(self.key)
        self.server.shutdown()
        self.server.server_close()
        shutil.rmtree(self.root, ignore_errors=True)

    def test_job_end_closes_an_unclosed_browser(self) -> None:
        self.tools["browser_goto"].run({"url": self.base}, self.context)
        self.assertIn(self.key, self.plugin._BROWSERS)

        resources.close(self.key)  # the run worker does this in its finally, even without browser_close

        self.assertNotIn(self.key, self.plugin._BROWSERS)
        self.assertEqual(self.tools["browser_close"].run({}, self.context), "No browser was open for this job.")

        # A later job opens a fresh browser without inheriting the closed one.
        page = self.tools["browser_goto"].run({"url": self.base}, self.context)
        self.assertIn("HTTP 200", page)
        self.assertIn(self.key, self.plugin._BROWSERS)


if __name__ == "__main__":
    unittest.main()
