import json
from dataclasses import asdict, dataclass
from typing import cast

from qwen_harness.jsontypes import JsonObject


@dataclass(frozen=True)
class ToolCall:
    id: str
    name: str
    arguments: JsonObject


@dataclass(frozen=True)
class Message:
    role: str
    content: str
    thinking: str
    tool_calls: tuple[ToolCall, ...]
    tool_name: str
    call_id: str


def text_message(role: str, content: str) -> Message:
    return Message(role=role, content=content, thinking="", tool_calls=(), tool_name="", call_id="")


def tool_message(call: ToolCall, content: str) -> Message:
    return Message(role="tool", content=content, thinking="", tool_calls=(), tool_name=call.name, call_id=call.id)


def to_ollama(message: Message) -> JsonObject:
    wire: JsonObject = {"role": message.role, "content": message.content}
    if message.thinking:
        wire["thinking"] = message.thinking
    if message.tool_calls:
        wire["tool_calls"] = [
            {"id": call.id, "function": {"name": call.name, "arguments": call.arguments}} for call in message.tool_calls
        ]
    if message.role == "tool":
        wire["tool_name"] = message.tool_name
        wire["tool_call_id"] = message.call_id
    return wire


def to_openai(message: Message) -> JsonObject:
    """OpenAI's /chat/completions shape: tool-call arguments are a JSON string, tool results carry tool_call_id."""
    if message.role == "tool":
        return {"role": "tool", "tool_call_id": message.call_id, "content": message.content}
    wire: JsonObject = {"role": message.role, "content": message.content}
    if message.tool_calls:
        wire["tool_calls"] = [
            {
                "id": call.id,
                "type": "function",
                "function": {"name": call.name, "arguments": json.dumps(call.arguments, ensure_ascii=False)},
            }
            for call in message.tool_calls
        ]
    return wire


def to_json(message: Message) -> JsonObject:
    return cast(JsonObject, {**asdict(message), "tool_calls": [asdict(call) for call in message.tool_calls]})


def from_json(raw: JsonObject) -> Message:
    calls = tuple(
        ToolCall(id=str(call["id"]), name=str(call["name"]), arguments=cast(JsonObject, call["arguments"]))
        for call in cast(list[JsonObject], raw["tool_calls"])
    )
    return Message(
        role=str(raw["role"]),
        content=str(raw["content"]),
        thinking=str(raw["thinking"]),
        tool_calls=calls,
        tool_name=str(raw["tool_name"]),
        call_id=str(raw["call_id"]),
    )
