"""A scripted Ollama that speaks the real streaming protocol, including its failures."""

import json
import threading
import time
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from qwen_harness.jsontypes import JsonObject

MODEL = "fake:latest"


def call(name: str, **arguments: object) -> dict[str, object]:
    return {"name": name, "arguments": arguments}


def submit(**changes: object) -> dict[str, object]:
    result = {"answer": "done", "files": [], "sources": [], "confidence": 0.9, "open_questions": []}
    return {"calls": [call("submit_result", **{**result, **changes})]}


class FakeOllama:
    """`script` gets the request body and its number and returns a reply description, or an HTTP status code."""

    def __init__(self, script: Callable[[JsonObject, int], dict[str, object] | int]) -> None:
        self.requests: list[JsonObject] = []
        self.script = script
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: object) -> None:
                pass

            def do_GET(self) -> None:
                self._send(200, json.dumps({"models": [{"name": MODEL}] if self.path == "/api/tags" else []}).encode())

            def _send(self, code: int, body: bytes) -> None:
                self.send_response(code)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_POST(self) -> None:
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                if self.path == "/api/show":
                    if body["model"] != MODEL:
                        self._send(404, b'{"error":"model not found"}')
                        return
                    self._send(200, json.dumps({
                        "details": {"family": "demo", "parameter_size": "7B", "quantization_level": "Q4"},
                        "model_info": {"general.architecture": "demo", "demo.context_length": 65536},
                        "capabilities": ["completion"], "parameters": "temperature 0.5",
                    }).encode())
                    return
                fake.requests.append(body)
                for message in body["messages"]:
                    for item in message.get("tool_calls", []):
                        if not isinstance(item["function"]["arguments"], dict):
                            self._send(400, b'{"error":"Value looks like object"}')
                            return
                reply: dict[str, object] | int = fake.script(body, len(fake.requests))
                if isinstance(reply, int):
                    self._send(reply, b'{"error":"scripted failure: cudaMalloc failed: out of memory"}')
                    return
                self.send_response(200)
                self.end_headers()
                try:
                    self._stream(reply)
                except (BrokenPipeError, ConnectionResetError):
                    fake.disconnects += 1

            def _line(self, message: dict[str, object], **extra: object) -> None:
                self.wfile.write(json.dumps({"message": message, "done": False, **extra}).encode() + b"\n")
                self.wfile.flush()

            def _stream(self, reply: dict[str, object]) -> None:
                self._line({"thinking": reply.get("thinking", "hmm")})
                for piece in reply.get("stream", []):  # type: ignore[attr-defined]
                    self._line({"thinking": piece})
                for _ in range(int(reply.get("hang", 0))):  # type: ignore[call-overload]
                    time.sleep(0.05)
                    self._line({"thinking": "."})
                if reply.get("drop"):
                    return
                self._line({"content": reply.get("content", "")})
                calls = reply.get("calls", [])
                if calls:
                    self._line({"tool_calls": [{"id": f"c{i}", "function": c} for i, c in enumerate(calls)]})  # type: ignore[arg-type]
                self._line(
                    {},
                    done=True,
                    done_reason=reply.get("done_reason", "stop"),
                    prompt_eval_count=reply.get("tokens", 100),
                    eval_count=10,
                    eval_duration=10**9,
                )

        self.disconnects = 0
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()
