import json
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any, Optional


class OllamaError(RuntimeError):
    pass


@dataclass(frozen=True)
class ChatReply:
    message: dict
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int
    latency_seconds: float
    done_reason: Optional[str]


class OllamaClient:
    """Talks to Ollama's native /api/chat endpoint so num_ctx, num_predict,
    and KV-cache options are passed explicitly per request. Normalises tool_calls
    into the OpenAI shape the harness expects."""

    def __init__(
        self,
        base_url: str,
        model: str,
        context_window: int,
        max_output_tokens: int,
        temperature: float,
        timeout_seconds: int,
        keep_alive: int | str = -1,
    ):
        self._base = base_url.rstrip("/")
        self._model = model
        self._num_ctx = context_window
        self._num_predict = max_output_tokens
        self._temperature = temperature
        self._timeout = timeout_seconds
        # Ollama accepts int seconds (-1 = keep forever) or duration string with a
        # unit ("5m", "-1m"). A bare "-1" string is rejected with HTTP 400.
        if isinstance(keep_alive, str):
            if keep_alive.lstrip("-").isdigit():
                keep_alive = int(keep_alive)
            elif not any(keep_alive.endswith(unit) for unit in ("ns", "us", "µs", "ms", "s", "m", "h")):
                raise ValueError(f"keep_alive string must carry a unit (got {keep_alive!r})")
        self._keep_alive = keep_alive

    def chat(
        self,
        messages: list[dict],
        tools: Optional[list[dict]],
        response_format: Optional[dict] = None,
    ) -> ChatReply:
        body: dict[str, Any] = {
            "model": self._model,
            "messages": _to_ollama_messages(messages),
            "stream": False,
            "keep_alive": self._keep_alive,
            "options": {
                "num_ctx": self._num_ctx,
                "num_predict": self._num_predict,
                "temperature": self._temperature,
            },
        }
        if tools:
            body["tools"] = tools
        if response_format and response_format.get("type") == "json_object":
            body["format"] = "json"
        elif response_format and response_format.get("type") == "json_schema":
            body["format"] = response_format.get("schema") or response_format.get("json_schema")

        request = urllib.request.Request(
            f"{self._base}/api/chat",
            data=json.dumps(body).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        started = time.monotonic()
        try:
            with urllib.request.urlopen(request, timeout=self._timeout) as response:
                data = json.load(response)
        except urllib.error.HTTPError as error:
            payload = error.read().decode("utf-8", errors="replace")
            raise OllamaError(f"ollama HTTP {error.code}: {payload}") from error
        except urllib.error.URLError as error:
            raise OllamaError(f"ollama unreachable at {self._base}: {error.reason}") from error
        latency = time.monotonic() - started

        raw_message = data.get("message") or {}
        message = _normalise_message(raw_message)
        prompt_tokens = int(data.get("prompt_eval_count") or 0)
        completion_tokens = int(data.get("eval_count") or 0)
        return ChatReply(
            message=message,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            total_tokens=prompt_tokens + completion_tokens,
            latency_seconds=latency,
            done_reason=data.get("done_reason"),
        )


def _to_ollama_messages(messages: list[dict]) -> list[dict]:
    """Ollama's native /api/chat expects tool_calls[*].function.arguments to be an
    object, not a JSON string. The harness stores the OpenAI shape (string args
    + ids) so the dispatcher can consume it; convert back to Ollama's shape on
    the wire or Ollama returns HTTP 400 with "Value looks like object…"."""
    rewritten: list[dict] = []
    for message in messages:
        calls = message.get("tool_calls")
        if not calls:
            rewritten.append(message)
            continue
        new_calls: list[dict] = []
        for call in calls:
            function = dict(call.get("function") or {})
            arguments = function.get("arguments")
            if isinstance(arguments, str):
                try:
                    function["arguments"] = json.loads(arguments) if arguments else {}
                except json.JSONDecodeError:
                    function["arguments"] = {}
            new_calls.append({**{k: v for k, v in call.items() if k != "function"}, "function": function})
        rewritten.append({**message, "tool_calls": new_calls})
    return rewritten


def _normalise_message(raw: dict) -> dict:
    """Ollama returns tool_calls as [{function:{name, arguments:dict}}] with no id.
    The harness's tool dispatcher expects OpenAI-style strings and ids, so normalise."""
    out: dict[str, Any] = {"role": raw.get("role", "assistant"), "content": raw.get("content") or ""}
    calls = raw.get("tool_calls")
    if not calls:
        return out
    normalised = []
    for index, call in enumerate(calls):
        function = call.get("function") or {}
        arguments = function.get("arguments")
        if isinstance(arguments, dict):
            arguments_text = json.dumps(arguments, sort_keys=True)
        elif arguments is None:
            arguments_text = "{}"
        else:
            arguments_text = str(arguments)
        normalised.append(
            {
                "id": call.get("id") or f"call_{index}",
                "type": "function",
                "function": {
                    "name": function.get("name", ""),
                    "arguments": arguments_text,
                },
            }
        )
    out["tool_calls"] = normalised
    return out
