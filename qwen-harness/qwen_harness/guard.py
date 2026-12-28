"""Notices when the model is stuck. Pure functions over what it wrote and did. What it is told then is in prompts/."""

import hashlib
import json
import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

from qwen_harness.jsontypes import JsonObject

type Halt = Literal["circling", "overthinking"]

LOOK_BACK_CHARS = 12_000
TAIL_CHARS = 80
TAIL_REPEATS = 4
LINES_COMPARED = 40
MIN_LINE_CHARS = 25
CALLS_REMEMBERED = 15
SAME_RESULT_LIMIT = 3
SAME_ERROR_LIMIT = 4
STUCK_LIMIT = 3
STUCK_WINDOW_TURNS = 40
_NO_MESSAGE = re.compile(r"^(\w+: )?exit code \d+$|^(stdout|stderr):$|^\(no output\)$")
_ERROR_LINE = re.compile(r"error|fail|exception|denied|refused|not found|undefined|assert|cannot|invalid", re.IGNORECASE)


@dataclass(frozen=True)
class Action:
    tool: str
    signature: str
    error: str


def _words(text: str) -> set[str]:
    return set(re.findall(r"[^\W\d_]{2,}", text))


def is_circling(text: str) -> bool:
    """True when the end of the text keeps coming back. Tables and code brackets do not count as words."""
    recent = text[-LOOK_BACK_CHARS:]
    tail = recent[-TAIL_CHARS:]
    if len(tail) == TAIL_CHARS and len(_words(tail)) >= 4 and recent.count(tail) >= TAIL_REPEATS:
        return True
    lines = [line.strip() for line in recent.splitlines() if len(line.strip()) >= MIN_LINE_CHARS][-LINES_COMPARED:]
    return len(lines) == LINES_COMPARED and len(set(lines)) <= LINES_COMPARED // TAIL_REPEATS


def without_loop(text: str) -> str:
    """Everything up to the end of the first round of a loop."""
    start = max(len(text) - LOOK_BACK_CHARS, 0)
    first = text.find(text[-TAIL_CHARS:], start)
    return text[: first + TAIL_CHARS]


def action(tool: str, arguments: JsonObject, output: str, succeeded: bool, files: str) -> Action:
    """files is a fingerprint of the job folder: the same command after an edit is not a repetition."""
    raw = json.dumps([tool, arguments, output, files], sort_keys=True)
    return Action(
        tool=tool,
        signature=hashlib.sha256(raw.encode()).hexdigest()[:16],
        error="" if succeeded else error_key(output),
    )


def error_key(output: str) -> str:
    """The same mistake gives the same key, although line numbers, addresses and times differ.

    A bare exit code says nothing about the cause: grep ends with 1 whenever it finds nothing.
    """
    lines = [line.strip() for line in output.splitlines() if line.strip()]
    if all(_NO_MESSAGE.search(line) for line in lines):
        return ""
    telling = [line for line in lines[1:] if _ERROR_LINE.search(line)] or lines[-3:]
    return re.sub(r"0x[0-9a-f]+|\d+", "#", " / ".join(telling[:3]).lower())[:400]


def stuck_reason(actions: Sequence[Action], same_result_limit: int, same_error_limit: int) -> str | None:
    """The limits are per agent (config defaults to SAME_RESULT_LIMIT / SAME_ERROR_LIMIT); a pentest raises
    the error limit because one target happily returns the same error page to many different payloads."""
    if not actions:
        return None
    last = actions[-1]
    same = sum(item.signature == last.signature for item in actions)
    if same >= same_result_limit:
        return f"{last.tool} was called {same} times with the same input and the same result, and no file changed in between"
    errors = sum(bool(last.error) and item.error == last.error for item in actions)
    if errors >= same_error_limit:
        return f"the same error came back {errors} times although you tried different things: {last.error[:200]}"
    return None


def should_stop(warned_at: Sequence[int], turn: int, stuck_limit: int) -> bool:
    return sum(turn - warned <= STUCK_WINDOW_TURNS for warned in warned_at) >= stuck_limit
