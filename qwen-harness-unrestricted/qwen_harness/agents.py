"""An agent is one file in agents/: settings between two --- lines, then its system prompt."""

import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import cast

import yaml

from qwen_harness.config import SPEC_SCHEMA, schema_problems
from qwen_harness.jsontypes import Json, JsonObject

# Shorthand for the commands: list.
COMMAND_GROUPS: dict[str, tuple[str, ...]] = {
    "basics": (
        "awk", "basename", "cat", "chmod", "cmp", "column", "cp", "cut", "date", "diff", "dirname", "echo", "env",
        "expr", "file", "find", "grep", "gunzip", "gzip", "head", "ls", "mkdir", "mktemp", "mv", "printf", "pwd",
        "readlink", "rev", "rm", "rmdir", "sed", "seq", "sha256sum", "sleep", "sort", "stat", "tail", "tar", "tee",
        "test", "timeout", "touch", "tput", "tr", "uniq", "wc", "which", "xargs",
    ),
    "c_tools": ("ar", "as", "cc", "gcc", "gdb", "ld", "ld.bfd", "make", "nm", "nproc", "objdump", "strace"),
}  # fmt: skip
FIELD_TYPES: dict[str, JsonObject] = {
    "text": {"type": "string", "minLength": 1},
    "number": {"type": "number"},
    "yes/no": {"type": "boolean"},
    "date": {"type": "string", "pattern": r"^\d{4}-\d{2}-\d{2}$"},
    "list": {"type": "array", "items": {"type": "string"}},
}
BASE_FIELDS: JsonObject = {
    "answer": {"type": "string", "minLength": 1, "description": "The full answer in plain language. Markdown is allowed."},
    "files": {"type": "array", "items": {"type": "string"}, "description": "Files under /work the person should receive. May be empty."},
    "sources": {"type": "array", "items": {"type": "string"}, "description": "Web addresses you really used. Empty if none."},
    "confidence": {"type": "number", "minimum": 0, "maximum": 1},
    "open_questions": {"type": "array", "items": {"type": "string"}, "description": "What is uncertain, missing or known to fail. May be empty."},
}  # fmt: skip
_FIXED = ("agent", "goal", "steps", "disabled_tools")
_NAMES: JsonObject = {"type": "array", "items": {"type": "string"}}
AGENT_SCHEMA: JsonObject = {
    "type": "object",
    "additionalProperties": False,
    "required": ["title", "description"],
    "properties": {
        "title": {"type": "string", "minLength": 1},
        "description": {"type": "string", "minLength": 1},
        "example": {"type": "string"},
        "tools": _NAMES,
        "commands": _NAMES,
        "readonly_paths": _NAMES,
        "internet": {"type": "boolean"},
        "skills": _NAMES,
        "checks": _NAMES,
        "result": {"type": "object"},
        "settings": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                name: rule for name, rule in cast(JsonObject, SPEC_SCHEMA["properties"]).items() if name not in _FIXED
            },
        },
    },
}


class AgentError(ValueError):
    pass


@dataclass(frozen=True)
class Agent:
    """None for tools or commands means all of them."""

    name: str
    title: str
    description: str
    example: str
    prompt: str
    tools: tuple[str, ...] | None
    commands: tuple[str, ...] | None
    missing_commands: tuple[str, ...]
    readonly_paths: tuple[str, ...]
    internet: bool
    skills: tuple[str, ...]
    checks: tuple[str, ...]
    result_schema: JsonObject
    settings: JsonObject


def _field(name: str, rule: Json) -> JsonObject:
    if isinstance(rule, list):
        return {"enum": rule}
    kind, _, description = str(rule).partition(",")
    if kind.strip() not in FIELD_TYPES:
        raise AgentError(f"result field {name}: {kind.strip()!r} is not one of {', '.join(FIELD_TYPES)}, or a list of choices")
    return {**FIELD_TYPES[kind.strip()], **({"description": description.strip()} if description.strip() else {})}


def result_schema(fields: JsonObject) -> JsonObject:
    taken = sorted(set(fields) & set(BASE_FIELDS))
    if taken:
        raise AgentError(f"result fields {', '.join(taken)} always exist, so leave them out")
    properties: JsonObject = {**BASE_FIELDS, **{name: _field(name, rule) for name, rule in fields.items()}}
    return {"type": "object", "additionalProperties": False, "required": list(properties), "properties": properties}


def _commands(names: list[str]) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """Return the installed commands and the ones that are missing. A missing optional tool is
    reported but never removes the agent: the model is told the tool is absent when it tries it."""
    expanded = sorted({command for name in names for command in COMMAND_GROUPS.get(name, (name,))})
    installed = tuple(name for name in expanded if shutil.which(name, path="/usr/bin:/usr/sbin"))
    missing = tuple(name for name in expanded if name not in installed)
    return installed, missing


def parse_agent(path: Path) -> Agent:
    pieces = path.read_text(encoding="utf-8").split("---\n", 2)
    if len(pieces) != 3 or pieces[0].strip():
        raise AgentError("the file must start with its settings between two --- lines")
    raw = cast(Json, yaml.safe_load(pieces[1]))
    problems = schema_problems(raw, AGENT_SCHEMA)
    if problems:
        raise AgentError("; ".join(problems))
    meta = cast(JsonObject, raw)
    if not pieces[2].strip():
        raise AgentError("the system prompt below the settings is empty")
    commands = cast(list[str] | None, meta.get("commands"))
    tools = cast(list[str] | None, meta.get("tools"))
    readonly_paths = tuple(cast(list[str], meta.get("readonly_paths", [])))
    relative = [path for path in readonly_paths if not path.startswith("/")]
    if relative:
        raise AgentError(f"readonly_paths must be absolute paths: {', '.join(relative)}")
    installed, missing = (None, ()) if commands is None else _commands(commands)
    return Agent(
        name=path.stem,
        title=str(meta["title"]),
        description=str(meta["description"]),
        example=str(meta.get("example", "")),
        prompt=pieces[2].strip(),
        tools=None if tools is None else tuple(tools),
        commands=installed,
        missing_commands=missing,
        readonly_paths=readonly_paths,
        internet=bool(meta.get("internet", True)),
        skills=tuple(cast(list[str], meta.get("skills", []))),
        checks=tuple(cast(list[str], meta.get("checks", []))),
        result_schema=result_schema(cast(JsonObject, meta.get("result", {}))),
        settings=cast(JsonObject, meta.get("settings", {})),
    )
