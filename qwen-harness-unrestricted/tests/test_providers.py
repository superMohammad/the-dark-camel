"""The OpenAI-compatible provider client, exercised against a scripted fake provider."""

import json
import threading
import unittest
from collections.abc import Callable, Sequence
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock

from qwen_harness import llm, providers
from qwen_harness.cancel import CancelToken
from qwen_harness.llm import ChatOptions, OllamaError, Progress
from qwen_harness.messages import Message, ToolCall, text_message, to_openai

OPTIONS = ChatOptions(
    model="demo-model", context_window=8192, max_output_tokens=512,
    whole_model_on_gpu=False, temperature=0.3, seed=7, timeout_seconds=30,
)


class FakeProvider:
    """`script` gets the request body and returns the SSE chunks to stream, or an HTTP status code to fail with."""

    def __init__(self, script: Callable[[dict[str, object]], list[dict[str, object]] | int], models: list[str]) -> None:
        self.requests: list[dict[str, object]] = []
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args: object) -> None:
                pass

            def _send(self, code: int, body: bytes, kind: str = "application/json") -> None:
                self.send_response(code)
                self.send_header("Content-Type", kind)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self) -> None:
                if self.path.endswith("/models"):
                    data = {"data": [{"id": name, "context_length": 4096, "owned_by": "demo"} for name in models]}
                    self._send(200, json.dumps(data).encode())
                else:
                    self._send(404, b"{}")

            def do_POST(self) -> None:
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                self.auth = self.headers.get("Authorization")
                fake.requests.append(body)
                fake.last_auth = self.headers.get("Authorization")
                reply = script(body)
                if isinstance(reply, int):
                    self._send(reply, b'{"error":{"message":"scripted failure"}}')
                    return
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                for chunk in reply:
                    self.wfile.write(b"data: " + json.dumps(chunk).encode() + b"\n\n")
                    self.wfile.flush()
                self.wfile.write(b"data: [DONE]\n\n")
                self.wfile.flush()

        self.last_auth: str | None = None
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}/v1"

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


def _delta(**fields: object) -> dict[str, object]:
    return {"choices": [{"index": 0, "delta": fields, "finish_reason": None}]}


def _finish(reason: str = "stop", **usage: object) -> dict[str, object]:
    done: dict[str, object] = {"choices": [{"index": 0, "delta": {}, "finish_reason": reason}]}
    if usage:
        done["usage"] = usage
    return done


def _chat(client: providers.OpenAIClient, messages: Sequence[Message], tools: Sequence[dict[str, object]] = ()):
    seen: list[Progress] = []
    return client.chat(
        OPTIONS, messages, tools, None, True, CancelToken(),
        seen.append, lambda _error: None, lambda _progress: None,
    ), seen


class OpenAIChat(unittest.TestCase):
    def provider(self, script, models=("demo-model",)) -> FakeProvider:
        fake = FakeProvider(script, list(models))
        self.addCleanup(fake.close)
        return fake

    def test_streams_content_and_counts(self) -> None:
        fake = self.provider(lambda body: [
            _delta(content="Hel"), _delta(content="lo"),
            _finish("stop", prompt_tokens=42, completion_tokens=9),
        ])
        reply, seen = _chat(providers.OpenAIClient(fake.url, "k"), [text_message("user", "hi")])
        self.assertEqual(reply.message.content, "Hello")
        self.assertEqual(reply.prompt_tokens, 42)
        self.assertEqual(reply.output_tokens, 9)
        self.assertFalse(reply.cut_off)
        self.assertTrue(seen)  # progress was reported

    def test_sends_bearer_key_and_request_shape(self) -> None:
        fake = self.provider(lambda body: [_delta(content="ok"), _finish()])
        _chat(providers.OpenAIClient(fake.url, "sk-secret"), [text_message("user", "hi")])
        self.assertEqual(fake.last_auth, "Bearer sk-secret")
        sent = fake.requests[-1]
        self.assertEqual(sent["model"], "demo-model")
        self.assertTrue(sent["stream"])
        self.assertEqual(sent["max_tokens"], 512)
        self.assertEqual(sent["seed"], 7)

    def test_reasoning_becomes_thinking(self) -> None:
        fake = self.provider(lambda body: [
            _delta(reasoning_content="let me "), _delta(reasoning_content="think"),
            _delta(content="answer"), _finish(),
        ])
        reply, _ = _chat(providers.OpenAIClient(fake.url, "k"), [text_message("user", "hi")])
        self.assertEqual(reply.message.thinking, "let me think")
        self.assertEqual(reply.message.content, "answer")

    def test_tool_calls_assembled_from_fragments(self) -> None:
        fake = self.provider(lambda body: [
            _delta(tool_calls=[{"index": 0, "id": "call_1", "function": {"name": "run_shell", "arguments": '{"comm'}}]),
            _delta(tool_calls=[{"index": 0, "function": {"arguments": 'and": "id"}'}}]),
            _finish("tool_calls"),
        ])
        reply, _ = _chat(providers.OpenAIClient(fake.url, "k"), [text_message("user", "hi")])
        self.assertEqual(len(reply.message.tool_calls), 1)
        call = reply.message.tool_calls[0]
        self.assertEqual(call.id, "call_1")
        self.assertEqual(call.name, "run_shell")
        self.assertEqual(call.arguments, {"command": "id"})

    def test_length_finish_marks_cut_off(self) -> None:
        fake = self.provider(lambda body: [_delta(content="partial"), _finish("length", completion_tokens=512)])
        reply, _ = _chat(providers.OpenAIClient(fake.url, "k"), [text_message("user", "hi")])
        self.assertTrue(reply.cut_off)

    def test_output_tokens_fall_back_to_chunks_without_usage(self) -> None:
        fake = self.provider(lambda body: [_delta(content="a"), _delta(content="b"), _finish("stop")])
        reply, _ = _chat(providers.OpenAIClient(fake.url, "k"), [text_message("user", "hi")])
        self.assertGreaterEqual(reply.output_tokens, 1)

    def test_server_error_is_retried_then_raised(self) -> None:
        with mock.patch.object(llm, "RETRY_DELAYS_SECONDS", (0.01, 0.01)):
            fake = self.provider(lambda body: 500)
            with self.assertRaises(OllamaError) as caught:
                _chat(providers.OpenAIClient(fake.url, "k"), [text_message("user", "hi")])
            self.assertTrue(caught.exception.retryable)

    def test_auth_error_is_not_retried(self) -> None:
        with mock.patch.object(llm, "RETRY_DELAYS_SECONDS", (0.01, 0.01)):
            calls = {"n": 0}

            def script(body: dict[str, object]) -> int:
                calls["n"] += 1
                return 401

            fake = self.provider(script)
            with self.assertRaises(OllamaError):
                _chat(providers.OpenAIClient(fake.url, "k"), [text_message("user", "hi")])
            self.assertEqual(calls["n"], 1)  # a 4xx is not retried


class BackendHelpers(unittest.TestCase):
    def provider(self, models) -> FakeProvider:
        fake = FakeProvider(lambda body: [], list(models))
        self.addCleanup(fake.close)
        return fake

    def test_health_ok_when_model_listed(self) -> None:
        fake = self.provider(["demo-model", "other"])
        health = providers.backend_health("openai", fake.url, "k", "demo-model")
        self.assertTrue(health.reachable)
        self.assertEqual(health.problems, ())
        self.assertIn("demo-model", health.installed)

    def test_health_flags_missing_model(self) -> None:
        fake = self.provider(["other"])
        health = providers.backend_health("openai", fake.url, "k", "demo-model")
        self.assertTrue(health.reachable)
        self.assertTrue(health.problems)

    def test_info_reads_context(self) -> None:
        fake = self.provider(["demo-model"])
        info = providers.backend_info("openai", fake.url, "k", "demo-model")
        self.assertEqual(info["model"], "demo-model")
        self.assertEqual(info["model_context"], 4096)

    def test_make_chat_client_picks_the_right_type(self) -> None:
        self.assertIsInstance(providers.make_chat_client("ollama", "http://x", ""), llm.OllamaClient)
        self.assertIsInstance(providers.make_chat_client("openai", "http://x/v1", "k"), providers.OpenAIClient)


class MessageWire(unittest.TestCase):
    def test_assistant_tool_call_arguments_are_a_json_string(self) -> None:
        message = Message(role="assistant", content="", thinking="t",
                          tool_calls=(ToolCall(id="c1", name="run", arguments={"a": 1}),), tool_name="", call_id="")
        wire = to_openai(message)
        self.assertEqual(wire["tool_calls"][0]["function"]["arguments"], '{"a": 1}')
        self.assertEqual(wire["tool_calls"][0]["type"], "function")

    def test_tool_result_carries_tool_call_id(self) -> None:
        wire = to_openai(Message(role="tool", content="ok", thinking="", tool_calls=(), tool_name="run", call_id="c1"))
        self.assertEqual(wire, {"role": "tool", "tool_call_id": "c1", "content": "ok"})


if __name__ == "__main__":
    unittest.main()
