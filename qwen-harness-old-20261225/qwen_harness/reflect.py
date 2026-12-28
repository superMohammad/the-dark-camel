import json
import sqlite3
from pathlib import Path
from typing import Callable, Optional

from qwen_harness import memory

REFLECT_PROMPT = (
    "Stop calling tools. Reflect only on this session's own work, as data for your future self.\n"
    "Return JSON with these keys and nothing else:\n"
    "  what_worked: short bullet strings, concrete decisions that paid off\n"
    "  what_failed: short bullet strings, mistakes to not repeat (quote the exact mistake)\n"
    "  lesson: one sentence, general enough to help the same scope later, specific enough to act on\n"
    "  confidence: float in [0, 1] for how trustworthy the lesson is\n"
    "  scope: a short tag naming where the lesson applies\n"
    "Return a single JSON object. No prose outside it."
)


def reflect(
    chat: Callable,
    messages: list[dict],
    specs: list[dict],
    memory_db: Optional[sqlite3.Connection],
    scope: str,
    session_source: str,
    min_confidence: float = 0.6,
) -> Optional[dict]:
    """Ask the model to reflect on the session, then write the lesson to memory
    as pending (not verified) so a future session can be the one to validate it."""
    reply = chat([*messages, {"role": "user", "content": REFLECT_PROMPT}], specs)
    text = (reply.message.get("content") or "").strip()
    if not text:
        return None
    parsed = _parse_json(text)
    if parsed is None:
        return None
    if memory_db is not None:
        confidence = float(parsed.get("confidence") or 0)
        lesson = str(parsed.get("lesson") or "").strip()
        if lesson and confidence >= min_confidence:
            memory.remember(
                memory_db,
                scope=str(parsed.get("scope") or scope),
                subject=lesson[:120],
                content=lesson,
                source=session_source,
                verified=False,
            )
    return parsed


def write_reflection_log(path: Path, task_id: int, step: int, reflection: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as sink:
        sink.write(json.dumps({"task_id": task_id, "step": step, **reflection}) + "\n")


def _parse_json(text: str) -> Optional[dict]:
    """Model may wrap JSON in ```json fences or extra prose. Pull out the first object."""
    opener = text.find("{")
    closer = text.rfind("}")
    if opener < 0 or closer <= opener:
        return None
    try:
        parsed = json.loads(text[opener : closer + 1])
    except json.JSONDecodeError:
        return None
    return parsed if isinstance(parsed, dict) else None
