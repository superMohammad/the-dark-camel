"""The http_session plugin against a real local server: cookie persistence, default headers,
no redirect following, request history and PoC generation."""

import json
import shutil
import tempfile
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread

from qwen_harness.cancel import CancelToken
from qwen_harness.catalog import ToolContext, load_catalog
from qwen_harness.workspace import Workspace

PROJECT = Path(__file__).resolve().parents[1]


class _Handler(BaseHTTPRequestHandler):
    def log_message(self, *_: object) -> None:
        pass

    def _echo(self) -> None:
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(json.dumps({name.lower(): value for name, value in self.headers.items()}).encode())

    def do_GET(self) -> None:
        if self.path == "/login":
            self.send_response(200)
            self.send_header("Set-Cookie", "sid=secret123; Path=/; HttpOnly")
            self.end_headers()
            self.wfile.write(b"ok")
        elif self.path == "/redirect":
            self.send_response(302)
            self.send_header("Location", "/echo")
            self.end_headers()
        else:
            self._echo()

    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length", "0") or "0")
        body = self.rfile.read(length)
        self.send_response(201)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(json.dumps({"received": body.decode()}).encode())


class HttpSessionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        Thread(target=self.server.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"
        self.root = Path(tempfile.mkdtemp())
        self.context = ToolContext(Workspace(self.root, None, True), CancelToken(), 100_000)
        catalog = load_catalog(PROJECT)
        self.tools = catalog.tools

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        shutil.rmtree(self.root, ignore_errors=True)

    def run_tool(self, tool: str, **arguments: object) -> str:
        return self.tools[tool].run(dict(arguments), self.context)

    def test_cookie_and_default_header_persist_across_calls(self) -> None:
        login = self.run_tool("http_request", method="GET", url=f"{self.base}/login")
        self.assertIn("200 OK", login)
        self.assertIn("cookie jar updated: sid", login)

        self.run_tool("http_set_header", name="Authorization", value="Bearer T0KEN")
        echo = self.run_tool("http_request", method="GET", url=f"{self.base}/echo")
        sent = json.loads(echo.split("\n\n", 1)[1])
        self.assertEqual(sent["cookie"], "sid=secret123")
        self.assertEqual(sent["authorization"], "Bearer T0KEN")

    def test_redirects_are_not_followed(self) -> None:
        result = self.run_tool("http_request", method="GET", url=f"{self.base}/redirect")
        self.assertIn("302", result)
        self.assertIn("< location: /echo", result.lower())

    def test_post_body_is_sent_verbatim(self) -> None:
        result = self.run_tool(
            "http_request",
            method="POST",
            url=f"{self.base}/mass",
            headers={"Content-Type": "application/json"},
            body='{"role":"admin"}',
        )
        self.assertIn("201", result)
        received = json.loads(result.split("\n\n", 1)[1])
        self.assertEqual(received["received"], '{"role":"admin"}')

    def test_history_and_poc_file_are_written(self) -> None:
        self.run_tool("http_request", method="GET", url=f"{self.base}/login")
        self.run_tool("http_set_header", name="Authorization", value="Bearer T0KEN")
        self.run_tool("http_request", method="GET", url=f"{self.base}/echo")

        history = self.run_tool("http_history")
        self.assertIn("#0  GET", history)
        self.assertIn("#1  GET", history)

        message = self.run_tool("http_save_poc", name="auth_echo", index=1)
        self.assertIn("/work/pocs/auth_echo.sh", message)
        poc = (self.root / "pocs" / "auth_echo.sh").read_text()
        self.assertTrue(poc.startswith("#!/usr/bin/env bash"))
        self.assertIn("curl -ski -X GET", poc)
        self.assertIn("Authorization: Bearer T0KEN", poc)
        self.assertIn("Cookie: sid=secret123", poc)

        captures = sorted((self.root / ".http").glob("*.txt"))
        self.assertEqual(len(captures), 2)

    def test_absolute_url_required(self) -> None:
        with self.assertRaises(ValueError):
            self.run_tool("http_request", method="GET", url="/relative/path")

    def test_bad_poc_index_is_rejected(self) -> None:
        self.run_tool("http_request", method="GET", url=f"{self.base}/echo")
        with self.assertRaises(IndexError):
            self.run_tool("http_save_poc", name="x", index=9)


if __name__ == "__main__":
    unittest.main()
