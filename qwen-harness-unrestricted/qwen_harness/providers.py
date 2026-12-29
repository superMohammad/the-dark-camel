"""Talk to any OpenAI-compatible provider, so the model can be switched without changing the harness.

The native Ollama endpoint stays the default (llm.OllamaClient). Selecting the "openai" provider routes the same
chat loop through /chat/completions instead, which almost every hosted provider speaks (OpenAI, Groq, Together,
OpenRouter, DeepSeek, Mistral, Fireworks, local vLLM/llama.cpp, Ollama's own compatibility port, ...). A provider is
reached by its base URL plus a key, so a new one needs no code, only its address.
"""

import http.client
import json
import socket
import threading
import time
import urllib.parse
from collections.abc import Sequence
from typing import Protocol, cast

from qwen_harness.cancel import CancelToken
from qwen_harness.guard import Halt
from qwen_harness.jsontypes import JsonObject
from qwen_harness.llm import (
    RETRY_DELAYS_SECONDS,
    ChatOptions,
    HaltWhen,
    ModelHealth,
    OllamaClient,
    OllamaError,
    OnProgress,
    OnRetry,
    Progress,
    Reply,
    model_health,
    model_info,
)
from qwen_harness.measurement import telemetry
from qwen_harness.messages import Message, ToolCall, to_openai


class ChatClient(Protocol):
    """What the session needs from a model backend. Both OllamaClient and OpenAIClient satisfy it."""

    def chat(
        self,
        options: ChatOptions,
        messages: Sequence[Message],
        tools: Sequence[JsonObject],
        output_schema: JsonObject | None,
        thinking: bool,
        cancel: CancelToken,
        on_progress: OnProgress,
        on_retry: OnRetry,
        halt_when: HaltWhen,
    ) -> Reply: ...


class OpenAIClient:
    def __init__(self, base_url: str, api_key: str) -> None:
        self._base_url = base_url
        self._api_key = api_key
        parts = urllib.parse.urlsplit(base_url)
        self._secure = parts.scheme == "https"
        self._host = parts.hostname or ""
        self._port = parts.port or (443 if self._secure else 80)
        self._prefix = parts.path.rstrip("/")  # e.g. "/v1"

    def _connect(self, timeout: float) -> http.client.HTTPConnection:
        if self._secure:
            return http.client.HTTPSConnection(self._host, self._port, timeout=timeout)
        return http.client.HTTPConnection(self._host, self._port, timeout=timeout)

    def _headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json", "Accept": "application/json"}
        if self._api_key:
            headers["Authorization"] = f"Bearer {self._api_key}"
        return headers

    def chat(
        self,
        options: ChatOptions,
        messages: Sequence[Message],
        tools: Sequence[JsonObject],
        output_schema: JsonObject | None,
        thinking: bool,
        cancel: CancelToken,
        on_progress: OnProgress,
        on_retry: OnRetry,
        halt_when: HaltWhen,
    ) -> Reply:
        serialization_started = time.monotonic()
        body: JsonObject = {
            "model": options.model,
            "messages": [to_openai(message) for message in messages],
            "stream": True,
            "stream_options": {"include_usage": True},
            "temperature": options.temperature,
            "max_tokens": options.max_output_tokens,
        }
        if options.seed is not None:
            body["seed"] = options.seed
        if tools:
            body["tools"] = list(tools)
        # response_format and tool-calling conflict on some providers, so only ask for a schema when no tools are offered.
        if output_schema is not None and not tools:
            body["response_format"] = {"type": "json_schema", "json_schema": {"name": "result", "schema": output_schema}}
        payload = json.dumps(body, ensure_ascii=False).encode("utf-8", errors="replace")

        telemetry.request(messages, len(payload), time.monotonic() - serialization_started)
        for attempt in range(len(RETRY_DELAYS_SECONDS) + 1):
            try:
                return self._stream(payload, options.timeout_seconds, cancel, on_progress, halt_when)
            except OllamaError as error:
                cancel.check()
                if not error.retryable or attempt == len(RETRY_DELAYS_SECONDS):
                    raise
                on_retry(str(error))
                cancel.wait(RETRY_DELAYS_SECONDS[attempt])
        raise AssertionError("unreachable")

    def _stream(
        self, payload: bytes, timeout_seconds: int, cancel: CancelToken, on_progress: OnProgress, halt_when: HaltWhen
    ) -> Reply:
        started = time.monotonic()
        expired = threading.Event()
        connection = self._connect(timeout_seconds)
        try:
            connection.connect()
            sock = connection.sock

            def abort() -> None:
                try:
                    if sock is not None:
                        sock.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass

            def expire() -> None:
                expired.set()
                abort()

            timer = threading.Timer(timeout_seconds, expire)
            timer.daemon = True
            timer.start()
            try:
                with cancel.aborting(abort):
                    connection.request("POST", f"{self._prefix}/chat/completions", payload, self._headers())
                    response = connection.getresponse()
                    if response.status != 200:
                        detail = response.read().decode("utf-8", errors="replace")[:2000]
                        raise OllamaError(
                            f"The provider at {self._base_url} answered HTTP {response.status}: {detail}",
                            retryable=response.status >= 500,
                        )
                    return _collect(response, started, cancel, on_progress, halt_when)
            finally:
                timer.cancel()
        except (OSError, http.client.HTTPException, json.JSONDecodeError) as error:
            cancel.check()
            if expired.is_set():
                raise OllamaError(f"no complete answer within {timeout_seconds} seconds", retryable=False) from error
            raise OllamaError(
                f"lost the connection to the provider at {self._base_url} ({type(error).__name__}: {error})",
                retryable=True,
            ) from error
        finally:
            connection.close()

    def models(self) -> list[JsonObject]:
        connection = self._connect(10)
        try:
            connection.request("GET", f"{self._prefix}/models", None, self._headers())
            response = connection.getresponse()
            data = response.read()
            if response.status != 200:
                raise OllamaError(
                    f"The provider at {self._base_url} answered HTTP {response.status} for /models: {data[:400]!r}",
                    retryable=response.status >= 500,
                )
            parsed = cast(JsonObject, json.loads(data))
            rows = parsed.get("data") if isinstance(parsed, dict) else None
            return [row for row in cast(list[JsonObject], rows or []) if isinstance(row, dict)]
        except (OSError, http.client.HTTPException, json.JSONDecodeError) as error:
            raise OllamaError(f"cannot reach the provider at {self._base_url}: {error}", retryable=True) from error
        finally:
            connection.close()


def _parse_arguments(raw: str) -> JsonObject:
    try:
        value = json.loads(raw or "{}")
    except json.JSONDecodeError:
        return {}
    return cast(JsonObject, value) if isinstance(value, dict) else {}


def _collect(
    response: http.client.HTTPResponse,
    started: float,
    cancel: CancelToken,
    on_progress: OnProgress,
    halt_when: HaltWhen,
) -> Reply:
    thinking: list[str] = []
    content: list[str] = []
    slots: dict[int, dict[str, str]] = {}
    usage: JsonObject = {}
    finish_reason = ""
    completed = False
    chunks = 0
    for raw in response:
        cancel.check()
        line = raw.strip()
        if not line.startswith(b"data:"):
            continue
        data = line[len(b"data:"):].strip()
        if data == b"[DONE]":
            completed = True
            break
        chunk = cast(JsonObject, json.loads(data))
        if chunk.get("error"):
            raise OllamaError(f"The provider failed while answering: {chunk['error']}", retryable=True)
        choices = cast(list[JsonObject], chunk.get("choices") or [])
        if choices:
            choice = choices[0]
            delta = cast(JsonObject, choice.get("delta") or {})
            if delta.get("content"):
                content.append(str(delta["content"]))
            reasoning = delta.get("reasoning_content") or delta.get("reasoning")
            if reasoning:
                thinking.append(str(reasoning))
            for call in cast(list[JsonObject], delta.get("tool_calls") or []):
                slot = slots.setdefault(int(cast(int, call.get("index") or 0)), {"id": "", "name": "", "args": ""})
                if call.get("id"):
                    slot["id"] = str(call["id"])
                function = cast(JsonObject, call.get("function") or {})
                if function.get("name"):
                    slot["name"] = str(function["name"])
                if function.get("arguments"):
                    slot["args"] += str(function["arguments"])
            if choice.get("finish_reason"):
                finish_reason = str(choice["finish_reason"])
                completed = True
        if chunk.get("usage"):
            usage = cast(JsonObject, chunk["usage"])
        chunks += 1
        progress = Progress(thinking="".join(thinking), content="".join(content), chunks=chunks)
        on_progress(progress)
        halted = None if (slots or finish_reason) else halt_when(progress)
        if halted is not None:
            telemetry.event("interrupted", {"estimated_chunks": chunks})
            return _interrupted(progress, halted, time.monotonic() - started)
    cancel.check()
    if not completed:
        raise OllamaError("the provider closed the connection before finishing its answer", retryable=True)
    return _finish(
        usage, "".join(thinking), "".join(content), slots, finish_reason, chunks, time.monotonic() - started
    )


def _finish(
    usage: JsonObject, thinking: str, content: str, slots: dict[int, dict[str, str]],
    finish_reason: str, chunks: int, seconds: float,
) -> Reply:
    calls = tuple(
        ToolCall(id=slot["id"] or f"call_{index}", name=slot["name"], arguments=_parse_arguments(slot["args"]))
        for index, slot in sorted(slots.items())
        if slot["name"]
    )
    details = cast(JsonObject, usage.get("prompt_tokens_details") or {})
    output_tokens = cast(int, usage.get("completion_tokens") or 0) or chunks
    generation_seconds = seconds
    return Reply(
        message=Message(role="assistant", content=content, thinking=thinking, tool_calls=calls, tool_name="", call_id=""),
        prompt_tokens=cast(int, usage.get("prompt_tokens") or 0),
        cached_tokens=cast(int, details.get("cached_tokens") or 0),
        output_tokens=output_tokens,
        seconds=seconds,
        tokens_per_second=output_tokens / generation_seconds if generation_seconds else 0.0,
        cut_off=finish_reason == "length",
        halted=None,
    )


def _interrupted(progress: Progress, halted: Halt, seconds: float) -> Reply:
    return Reply(
        message=Message(
            role="assistant", content=progress.content, thinking=progress.thinking, tool_calls=(), tool_name="", call_id=""
        ),
        prompt_tokens=0,
        cached_tokens=0,
        output_tokens=progress.chunks,
        seconds=seconds,
        tokens_per_second=progress.chunks / seconds if seconds else 0.0,
        cut_off=False,
        halted=halted,
    )


def make_chat_client(provider: str, base_url: str, api_key: str) -> ChatClient:
    if provider == "openai":
        return OpenAIClient(base_url, api_key)
    return OllamaClient(base_url)


def backend_health(provider: str, base_url: str, api_key: str, model: str) -> ModelHealth:
    if provider != "openai":
        return model_health(OllamaClient(base_url), model)
    try:
        rows = OpenAIClient(base_url, api_key).models()
    except OllamaError as error:
        return ModelHealth(reachable=False, installed=(), problems=(str(error),), facts=())
    names = tuple(str(row.get("id")) for row in rows if row.get("id"))
    problems = (
        () if (not names or model in names)
        else (f"The model “{model}” is not offered here. Available: {', '.join(sorted(names)[:40]) or 'none'}.",)
    )
    facts = (f"The provider at {base_url} is reachable and offers {len(names)} model(s).",)
    return ModelHealth(reachable=True, installed=names, problems=problems, facts=facts)


def backend_info(provider: str, base_url: str, api_key: str, model: str) -> JsonObject:
    if provider != "openai":
        return model_info(OllamaClient(base_url), model)
    rows = OpenAIClient(base_url, api_key).models()
    entry = next((row for row in rows if row.get("id") == model), None)
    context = entry.get("context_length") or entry.get("context_window") if isinstance(entry, dict) else None
    return {
        "model": model,
        "family": entry.get("owned_by") if isinstance(entry, dict) else None,
        "size": None,
        "quantization": None,
        "capabilities": None,
        "parameters": None,
        "model_context": context,
        "loaded": entry is not None,
        "active_context": None,
    }
