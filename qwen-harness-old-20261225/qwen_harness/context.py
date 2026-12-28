import json
from pathlib import Path
from typing import Callable, Optional

HEAD = 2
SHRINK = 0.6
SUMMARY = (
    "Stop calling tools. Summarize only the work done after the last progress summary, for yourself. "
    "Use these headings: Confirmed results (with evidence paths), Decisions and reasons, "
    "Failed attempts and causes, Files and identifiers in use, Open problems, Next action. "
    "Copy names, paths, numbers and error messages exactly. "
    "The task and rules are kept separately, so do not restate them."
)


def size(messages: list[dict]) -> int:
    return len(json.dumps(messages, default=str))


def recent_start(messages: list[dict], keep: int) -> int:
    turns = [index for index, message in enumerate(messages) if message["role"] == "assistant"]
    return turns[-keep] if len(turns) > keep else HEAD


def archive(messages: list[dict], path: Path) -> None:
    path.write_text("\n".join(json.dumps(message, default=str) for message in messages))


def reset(chat: Callable, messages: list[dict], specs: list[dict], path: Path) -> Optional[list[dict]]:
    archive(messages, path)
    return None


def mask(chat: Callable, messages: list[dict], specs: list[dict], path: Path, keep: int = 5) -> list[dict]:
    archive(messages, path)
    recent = recent_start(messages, keep)
    return [
        {
            **message,
            "content": f"[{len(message.get('content') or '')} characters removed, see line {line} of {path}]",
        }
        if message.get("role") == "tool"
        and line <= recent
        and len(message.get("content") or "") > 300
        else message
        for line, message in enumerate(messages, 1)
    ]


def compact(chat: Callable, messages: list[dict], specs: list[dict], path: Path, keep: int = 5) -> Optional[list[dict]]:
    recent = recent_start(messages, keep)
    if size(messages[:HEAD] + messages[recent:]) > SHRINK * size(messages):
        return None
    archive(messages, path)
    reply = chat([*messages, {"role": "user", "content": SUMMARY}], specs)
    summary = (reply.message.get("content") or "").strip()
    if not summary:
        return None
    system, brief = messages[:HEAD]
    note = f"\n\nProgress summary (full transcript: {path}):\n{summary}"
    return [system, {**brief, "content": brief["content"] + note}, *messages[recent:]]


def mask_then_compact(chat: Callable, messages: list[dict], specs: list[dict], path: Path) -> Optional[list[dict]]:
    masked = mask(chat, messages, specs, path)
    if size(masked) <= SHRINK * size(messages):
        return masked
    return compact(chat, messages, specs, path)
