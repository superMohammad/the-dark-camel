"""Streaming client for Ollama's native /api/chat, which is the only endpoint that accepts num_ctx."""

import http.client
import json
import logging
import socket
import threading
import time
import urllib.parse
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import cast

from qwen_harness.cancel import CancelToken
from qwen_harness.guard import Halt
from qwen_harness.jsontypes import JsonObject
from qwen_harness.measurement import telemetry
from qwen_harness.messages import Message, ToolCall, to_ollama

log = logging.getLogger(__name__)
RETRY_DELAYS_SECONDS = (2.0, 8.0, 20.0)
# Ollama's own estimate leaves a few layers on the processor even when they fit, which more than halves the speed.
ALL_LAYERS = 999
GPU_FULL = (
    "The graphics card does not have enough free memory for the whole model. Close other programs that use it and press "
    "Continue, or start the job again with “Whole model on the graphics card” switched off in Settings."
)


class OllamaError(RuntimeError):
    def __init__(self, message: str, retryable: bool) -> None:
        super().__init__(message)
        self.retryable = retryable


@dataclass(frozen=True)
class ChatOptions:
    model: str
    context_window: int
    max_output_tokens: int
    whole_model_on_gpu: bool
    temperature: float
    seed: int | None
    timeout_seconds: int


@dataclass(frozen=True)
class Progress:
    thinking: str
    content: str
    chunks: int


@dataclass(frozen=True)
class Reply:
    message: Message
    prompt_tokens: int
    cached_tokens: int
    output_tokens: int
    seconds: float
    tokens_per_second: float
    cut_off: bool
    halted: Halt | None


type OnProgress = Callable[[Progress], None]
type OnRetry = Callable[[str], None]
type HaltWhen = Callable[[Progress], Halt | None]


@dataclass(frozen=True)
class ModelHealth:
    reachable: bool
    installed: tuple[str, ...]
    problems: tuple[str, ...]
    facts: tuple[str, ...]


class OllamaClient:
    def __init__(self, base_url: str) -> None:
        self._base_url = base_url
        parts = urllib.parse.urlsplit(base_url)
        self._host = parts.hostname or ""
        self._port = parts.port or 80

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
            "messages": [to_ollama(message) for message in messages],
            "stream": True,
            "think": thinking,
            "keep_alive": -1,
            "options": {
                "num_ctx": options.context_window,
                "num_predict": options.max_output_tokens,
                "temperature": options.temperature,
                **({"seed": options.seed} if options.seed is not None else {}),
                **({"num_gpu": ALL_LAYERS} if options.whole_model_on_gpu else {}),
            },
        }
        if tools:
            body["tools"] = list(tools)
        if output_schema is not None:
            body["format"] = output_schema
        payload = json.dumps(body, ensure_ascii=False).encode("utf-8", errors="replace")

        telemetry.request(messages, len(payload), time.monotonic() - serialization_started)
        for attempt in range(len(RETRY_DELAYS_SECONDS) + 1):
            try:
                return self._stream_chat(payload, options.timeout_seconds, cancel, on_progress, halt_when)
            except OllamaError as error:
                cancel.check()
                if not error.retryable or attempt == len(RETRY_DELAYS_SECONDS):
                    raise
                log.warning("ollama call failed, retrying", extra={"attempt": attempt + 1, "error": str(error)})
                on_retry(str(error))
                cancel.wait(RETRY_DELAYS_SECONDS[attempt])
        raise AssertionError("unreachable")

    def _stream_chat(
        self, payload: bytes, timeout_seconds: int, cancel: CancelToken, on_progress: OnProgress, halt_when: HaltWhen
    ) -> Reply:
        started = time.monotonic()
        expired = threading.Event()
        connection = http.client.HTTPConnection(self._host, self._port, timeout=timeout_seconds)
        try:
            connection.connect()
            # http.client drops its socket reference once the response starts, so keep our own to abort with.
            sock = connection.sock

            def abort() -> None:
                try:
                    sock.shutdown(socket.SHUT_RDWR)
                except OSError as error:
                    log.info("socket already closed", extra={"error": str(error)})

            def expire() -> None:
                expired.set()
                abort()

            timer = threading.Timer(timeout_seconds, expire)
            timer.daemon = True
            timer.start()
            try:
                with cancel.aborting(abort):
                    connection.request("POST", "/api/chat", payload, {"Content-Type": "application/json"})
                    response = connection.getresponse()
                    if response.status != 200:
                        detail = response.read().decode("utf-8", errors="replace")[:2000]
                        advice = f"{GPU_FULL} " if "out of memory" in detail else ""
                        raise OllamaError(
                            f"{advice}Ollama answered HTTP {response.status}: {detail}", retryable=response.status >= 500
                        )
                    return _collect(response, started, cancel, on_progress, halt_when)
            finally:
                timer.cancel()
        except (OSError, http.client.HTTPException, json.JSONDecodeError) as error:
            cancel.check()
            if expired.is_set():
                raise OllamaError(f"no complete answer within {timeout_seconds} seconds", retryable=False) from error
            raise OllamaError(
                f"lost the connection to Ollama at {self._base_url} ({type(error).__name__}: {error})", retryable=True
            ) from error
        finally:
            connection.close()

    def get(self, path: str) -> JsonObject:
        return self._metadata("GET", path, None)

    def show(self, model: str) -> JsonObject:
        return self._metadata("POST", "/api/show", json.dumps({"model": model}).encode())

    def _metadata(self, method: str, path: str, payload: bytes | None) -> JsonObject:
        connection = http.client.HTTPConnection(self._host, self._port, timeout=10)
        try:
            connection.request(method, path, payload, {"Content-Type": "application/json"})
            response = connection.getresponse()
            body = response.read()
            if response.status != 200:
                raise OllamaError(f"Ollama answered HTTP {response.status} for {path}: {body[:500]!r}", retryable=response.status >= 500)
            result = cast(JsonObject, json.loads(body))
            if not isinstance(result, dict):
                raise OllamaError(f"Expected an object from {path}", retryable=False)
            return result
        except (OSError, http.client.HTTPException, json.JSONDecodeError) as error:
            raise OllamaError(f"cannot reach Ollama at {self._base_url}: {error}", retryable=True) from error
        finally:
            connection.close()


def model_info(client: OllamaClient, model: str) -> JsonObject:
    """Keep the model's advertised limits separate from its current runner allocation."""
    for attempt in range(len(RETRY_DELAYS_SECONDS) + 1):
        try:
            shown = client.show(model)
            loaded = client.get("/api/ps").get("models")
            break
        except OllamaError as error:
            if not error.retryable or attempt == len(RETRY_DELAYS_SECONDS):
                raise
            log.warning("retrying model info", extra={"model": model, "attempt": attempt + 1, "error": str(error)})
            time.sleep(RETRY_DELAYS_SECONDS[attempt])
    if not isinstance(loaded, list):
        raise OllamaError("Missing model list in /api/ps", retryable=False)
    runtime = next((row for row in loaded if isinstance(row, dict)
                    and row.get("name") in (model, f"{model}:latest")), None)
    details = shown.get("details")
    metadata = shown.get("model_info")
    if not isinstance(details, dict) or not isinstance(metadata, dict):
        raise OllamaError(f"Missing model details for {model} in /api/show", retryable=False)
    architecture = metadata.get("general.architecture")
    return {
        "model": model,
        "family": details.get("family"),
        "size": details.get("parameter_size"),
        "quantization": details.get("quantization_level"),
        "capabilities": shown.get("capabilities"),
        "parameters": shown.get("parameters"),
        "model_context": metadata.get(f"{architecture}.context_length"),
        "loaded": runtime is not None,
        "active_context": runtime.get("context_length") if runtime else None,
    }


def _collect(
    response: http.client.HTTPResponse,
    started: float,
    cancel: CancelToken,
    on_progress: OnProgress,
    halt_when: HaltWhen,
) -> Reply:
    thinking: list[str] = []
    content: list[str] = []
    calls: list[ToolCall] = []
    chunks = 0
    for line in response:
        cancel.check()
        if not line.strip():
            continue
        chunk = cast(JsonObject, json.loads(line))
        if chunk.get("error"):
            raise OllamaError(f"Ollama failed while answering: {chunk['error']}", retryable=True)
        part = cast(JsonObject, chunk.get("message") or {})
        thinking.append(str(part.get("thinking") or ""))
        content.append(str(part.get("content") or ""))
        for raw_call in cast(list[JsonObject], part.get("tool_calls") or []):
            function = cast(JsonObject, raw_call["function"])
            calls.append(
                ToolCall(
                    id=str(raw_call.get("id") or f"call_{len(calls)}"),
                    name=str(function["name"]),
                    arguments=cast(JsonObject, function.get("arguments") or {}),
                )
            )
        chunks += 1
        progress = Progress(thinking="".join(thinking), content="".join(content), chunks=chunks)
        on_progress(progress)
        halted = None if chunk.get("done") or calls else halt_when(progress)
        if halted is not None:
            telemetry.event("interrupted", {"estimated_chunks": chunks})
            return _interrupted(progress, halted, time.monotonic() - started)
        if chunk.get("done"):
            telemetry.response(chunk)
            return _finish(chunk, "".join(thinking), "".join(content), tuple(calls), time.monotonic() - started)
    cancel.check()
    raise OllamaError("Ollama closed the connection before finishing its answer", retryable=True)


def _finish(last: JsonObject, thinking: str, content: str, calls: tuple[ToolCall, ...], seconds: float) -> Reply:
    output_tokens = cast(int, last.get("eval_count") or 0)
    generation_seconds = cast(int, last.get("eval_duration") or 0) / 1e9
    return Reply(
        message=Message(
            role="assistant", content=content, thinking=thinking, tool_calls=calls, tool_name="", call_id=""
        ),
        prompt_tokens=cast(int, last.get("prompt_eval_count") or 0),
        cached_tokens=cast(int, last.get("prompt_eval_cached_count") or 0),
        output_tokens=output_tokens,
        seconds=seconds,
        tokens_per_second=output_tokens / generation_seconds if generation_seconds else 0.0,
        cut_off=last.get("done_reason") == "length",
        halted=None,
    )


def _interrupted(progress: Progress, halted: Halt, seconds: float) -> Reply:
    """Closing the connection makes Ollama stop writing. It then sends no counts, and one chunk is one token."""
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


def runner_commands(proc: Path) -> list[list[str]]:
    """Command lines of running llama-server processes. The only place Ollama exposes the real KV cache type."""
    commands: list[list[str]] = []
    for entry in proc.glob("[0-9]*/cmdline"):
        try:
            arguments = entry.read_bytes().decode("utf-8", errors="replace").split("\0")
        except (FileNotFoundError, ProcessLookupError, PermissionError):
            continue
        if arguments[0].endswith("llama-server"):
            commands.append(arguments)
    return commands


def kv_cache_types(commands: list[list[str]]) -> list[str]:
    return [
        command[command.index("--cache-type-k") + 1] if "--cache-type-k" in command else "f16" for command in commands
    ]


def model_health(client: OllamaClient, model: str) -> ModelHealth:
    try:
        installed = tuple(str(item["name"]) for item in cast(list[JsonObject], client.get("/api/tags")["models"]))
        loaded = cast(list[JsonObject], client.get("/api/ps")["models"])
    except OllamaError as error:
        return ModelHealth(reachable=False, installed=(), problems=(str(error),), facts=())
    problems: list[str] = []
    facts: list[str] = []
    if model not in installed and f"{model}:latest" not in installed:
        problems.append(f"The model “{model}” is not installed in Ollama. Installed: {', '.join(installed) or 'none'}.")
    kinds = kv_cache_types(runner_commands(Path("/proc")))
    for item in loaded:
        size, on_gpu = cast(int, item["size"]), cast(int, item["size_vram"])
        share = round(100 * on_gpu / size) if size else 0
        facts.append(f"{item['name']}: {share}% on the graphics card, memory window {item.get('context_length')}")
    if kinds:
        facts.append(f"KV cache: {', '.join(kinds)}")
    if loaded and "f16" in kinds:
        problems.append(
            "Ollama is running without the q8_0 memory setting, so answers are much slower than they could be. "
            "Restart it once to apply your saved settings: sudo systemctl restart ollama"
        )
    return ModelHealth(reachable=True, installed=installed, problems=tuple(problems), facts=tuple(facts))
