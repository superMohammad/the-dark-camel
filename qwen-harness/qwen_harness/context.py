"""Keeping the conversation inside the model's memory window without losing the task or its rules."""

import json
from collections.abc import Callable, Sequence
from dataclasses import replace

from qwen_harness.messages import Message, text_message, to_json

HEAD = 2
KEEP_TURNS = (6, 2)
CROWDED = 0.8
WORTHWHILE = 0.6
MASK_ABOVE = 400
CHARS_PER_TOKEN = 3

type Summarise = Callable[[Sequence[Message]], str]


def characters(messages: Sequence[Message]) -> int:
    return sum(
        len(message.content) + len(message.thinking) + sum(len(json.dumps(c.arguments)) for c in message.tool_calls)
        for message in messages
    )


def estimate_tokens(messages: Sequence[Message]) -> int:
    return characters(messages) // CHARS_PER_TOKEN


def output_limit(context_window: int, calls_in_turn: int) -> int:
    """Characters of tool output to show, shared by all calls in one turn so a big turn cannot overflow."""
    return max(min(context_window // 4, 30_000) // calls_in_turn, 400)


def recent_start(messages: Sequence[Message], keep: int) -> int:
    turns = [index for index, message in enumerate(messages) if message.role == "assistant"]
    return turns[-keep] if len(turns) > keep else HEAD


def transcript(messages: Sequence[Message]) -> str:
    return "\n".join(json.dumps(to_json(message)) for message in messages) + "\n"


def mask(messages: Sequence[Message], archive: str, keep: int) -> list[Message]:
    recent = recent_start(messages, keep)
    return [
        replace(message, content=f"[{len(message.content)} characters removed. Full text: line {index + 1} of {archive}]")
        if index < recent and message.role == "tool" and len(message.content) > MASK_ABOVE
        else replace(message, thinking="")
        if index < recent and message.role == "assistant"
        else message
        for index, message in enumerate(messages)
    ]


def compact(messages: Sequence[Message], brief: str, archive: str, summary: str, keep: int) -> list[Message]:
    """The rules and the current task stay word for word, older work becomes the summary, the latest turns stay as is."""
    started = max((i for i, message in enumerate(messages) if message.content.startswith(brief)), default=HEAD - 1) + 1
    recent = max(recent_start(messages, keep), started) if keep else len(messages)
    note = f"\n\n# Progress so far (older conversation was compacted, full text: {archive})\n{summary}"
    return [messages[0], text_message("user", brief + note), *messages[recent:]]


def shrink(messages: Sequence[Message], brief: str, archive: str, summarise: Summarise) -> list[Message]:
    """Always write down what was learned first: dropping old tool output unread makes the model read it all again."""
    enough = WORTHWHILE * characters(messages)
    summary = summarise(messages)
    options = (compact(messages, brief, archive, summary, keep) for keep in KEEP_TURNS)
    return next((option for option in options if characters(option) <= enough), compact(messages, brief, archive, summary, 0))
