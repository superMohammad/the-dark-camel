"""Validated job specification. Every field a user can set is checked here, once."""

from dataclasses import asdict, dataclass
from typing import cast

import jsonschema

from qwen_harness import guard
from qwen_harness.jsontypes import Json, JsonObject

DEFAULT_SPEC: JsonObject = {
    "agent": "pentest",
    "goal": "",
    "steps": [],
    "disabled_tools": [],
    "provider": "ollama",
    "model": "orcarouter/Qwen3.8-27B-Uncensored:latest",
    "base_url": "http://localhost:11434",
    "context_window": 114688,
    "max_output_tokens": 16384,
    "whole_model_on_gpu": True,
    "temperature": 0.6,
    "seed": None,
    "thinking": True,
    "request_timeout_seconds": 6 * 3600,
    "max_thinking_tokens": 6000,
    "max_minutes": None,
    "max_turns": None,
    "max_tool_calls_per_turn": None,
    "compact_at_percent": 65,
    "drift_policy": "warn",
    "max_attempts": 3,
    "finding_sweeps": 1,
    "same_result_limit": guard.SAME_RESULT_LIMIT,
    "same_error_limit": guard.SAME_ERROR_LIMIT,
    "stuck_limit": guard.STUCK_LIMIT,
}

_OPTIONAL_LIMIT: JsonObject = {"type": ["integer", "null"], "minimum": 1}
_GUARD_LIMIT: JsonObject = {"type": "integer", "minimum": 1, "maximum": guard.CALLS_REMEMBERED}

SPEC_SCHEMA: JsonObject = {
    "type": "object",
    "additionalProperties": False,
    "required": list(DEFAULT_SPEC),
    "properties": {
        "agent": {"type": "string", "minLength": 1},
        "goal": {"type": "string", "maxLength": 20_000},
        "steps": {
            "type": "array",
            "minItems": 1,
            "maxItems": 50,
            "items": {"type": "string", "pattern": r"\S", "maxLength": 100_000},
        },
        "disabled_tools": {"type": "array", "items": {"type": "string"}},
        "provider": {"enum": ["ollama", "openai"]},
        "model": {"type": "string", "minLength": 1},
        "base_url": {"type": "string", "minLength": 1},
        "context_window": {"type": "integer", "minimum": 8192, "maximum": 1_048_576},
        "max_output_tokens": {"type": "integer", "minimum": 256},
        "whole_model_on_gpu": {"type": "boolean"},
        "temperature": {"type": "number", "minimum": 0, "maximum": 2},
        "seed": {"type": ["integer", "null"], "minimum": 0},
        "thinking": {"type": "boolean"},
        "request_timeout_seconds": {"type": "integer", "minimum": 10},
        "max_thinking_tokens": {"type": ["integer", "null"], "minimum": 200},
        "max_minutes": _OPTIONAL_LIMIT,
        "max_turns": _OPTIONAL_LIMIT,
        "max_tool_calls_per_turn": _OPTIONAL_LIMIT,
        "compact_at_percent": {"type": "integer", "minimum": 30, "maximum": 80},
        "drift_policy": {"enum": ["warn", "strict"]},
        "max_attempts": {"type": "integer", "minimum": 1, "maximum": 100},
        "finding_sweeps": {"type": "integer", "minimum": 1, "maximum": 20},
        "same_result_limit": _GUARD_LIMIT,
        "same_error_limit": _GUARD_LIMIT,
        "stuck_limit": _GUARD_LIMIT,
    },
}


class SpecError(ValueError):
    pass


@dataclass(frozen=True)
class JobSpec:
    """None in a max_* field means unlimited.

    The job has four distinct time limits, each with its own meaning:
    - request_timeout_seconds: one model attempt; a stall past it fails that attempt (llm.py).
    - the retry window: request_timeout_seconds plus the fixed retry delays, the whole model operation (llm.py).
    - the stall/stuck guard: turns without progress, not a clock (guard.py).
    - max_minutes: the overall job deadline, measured on a monotonic clock (cancel.Budget, session.run_session).
    """

    agent: str
    goal: str
    steps: tuple[str, ...]
    disabled_tools: tuple[str, ...]
    provider: str  # "ollama" for the native Ollama endpoint, "openai" for any OpenAI-compatible provider
    model: str
    base_url: str
    context_window: int
    max_output_tokens: int
    whole_model_on_gpu: bool
    temperature: float
    seed: int | None  # a fixed seed aids repeatability but does not alone make generation deterministic
    thinking: bool
    request_timeout_seconds: int
    max_thinking_tokens: int | None
    max_minutes: int | None
    max_turns: int | None
    max_tool_calls_per_turn: int | None
    compact_at_percent: int
    drift_policy: str  # "warn": note a changed environment on resume and continue; "strict": refuse to resume
    max_attempts: int
    finding_sweeps: int  # total hunting passes before the final combined report; 1 means a single pass, no change
    same_result_limit: int
    same_error_limit: int
    stuck_limit: int


def schema_problems(value: Json, schema: JsonObject) -> list[str]:
    validator = jsonschema.Draft202012Validator(schema)
    return [
        f"{'.'.join(str(part) for part in error.absolute_path) or 'input'}: {error.message[:300]}"
        for error in sorted(validator.iter_errors(value), key=lambda error: [str(part) for part in error.absolute_path])
    ]


def parse_spec(raw: Json, agent_settings: JsonObject) -> JobSpec:
    """What the user chose wins over the agent's settings, which win over the defaults."""
    if not isinstance(raw, dict):
        raise SpecError("the request body must be a JSON object")
    merged = {**DEFAULT_SPEC, **agent_settings, **raw}
    if not merged["steps"]:
        raise SpecError("Write what you want done first.")
    problems = schema_problems(merged, SPEC_SCHEMA)
    if problems:
        raise SpecError("; ".join(problems))
    if cast(int, merged["max_output_tokens"]) > cast(int, merged["context_window"]) // 4:
        raise SpecError("The longest answer can be at most a quarter of the memory window, otherwise replies do not fit.")
    return JobSpec(
        **{
            **merged,
            "steps": tuple(step.strip() for step in cast(list[str], merged["steps"])),
            "disabled_tools": tuple(cast(list[str], merged["disabled_tools"])),
        }  # type: ignore[arg-type]
    )


def spec_to_json(spec: JobSpec) -> JsonObject:
    return {**asdict(spec), "steps": list(spec.steps), "disabled_tools": list(spec.disabled_tools)}
