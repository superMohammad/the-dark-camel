"""Everything that can be added, changed or removed as a file. The next job sees the change:

agents/*.md      a kind of job in one file: its settings and system prompt
skills/*.md      know-how, with `name` and `description` in the front matter
checks/*         decides whether a result is good enough: .py, .sh or plain-language .md
plugins/*.py     extra tools, TOOLS = (Tool(...),)
prompts/*.md     what the model is told while it works, see prompts/README.md

A broken file is reported on the page and everything else keeps working. Names starting with _ are ignored.
"""

import importlib
import importlib.util
import sys
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType
from typing import cast

from qwen_harness.agents import Agent, parse_agent
from qwen_harness.cancel import CancelToken
from qwen_harness.checks import Check, load_check
from qwen_harness.jsontypes import JsonObject
from qwen_harness.prompts import WORKFLOW_PROMPTS, prompt_problem
from qwen_harness.workspace import Workspace

BUILTIN_TOOL_MODULES = ("files", "shell", "python")


@dataclass(frozen=True)
class ToolContext:
    workspace: Workspace
    cancel: CancelToken
    room: int  # characters the model will see, the rest is only saved to a file


@dataclass(frozen=True)
class Tool:
    name: str
    title: str
    description: str
    parameters: JsonObject
    run: Callable[[JsonObject, ToolContext], str]


@dataclass(frozen=True)
class Skill:
    name: str
    description: str
    body: str


@dataclass(frozen=True)
class Catalog:
    tools: Mapping[str, Tool]
    checks: Mapping[str, Check]
    prompts: Mapping[str, str]
    skills: Mapping[str, Skill]
    agents: Mapping[str, Agent]
    problems: tuple[str, ...]


class PluginError(ValueError):
    pass


def parse_skill(path: Path) -> Skill:
    text = path.read_text(encoding="utf-8")
    pieces = text.split("---\n", 2)
    if len(pieces) != 3 or pieces[0].strip():
        raise PluginError("a skill must start with a front matter block between two --- lines")
    meta = {key.strip(): value.strip() for key, _, value in (line.partition(":") for line in pieces[1].splitlines())}
    if not meta.get("name") or not meta.get("description"):
        raise PluginError("the front matter needs both name and description")
    return Skill(name=meta["name"], description=meta["description"], body=pieces[2].strip())


def _load_module(path: Path) -> ModuleType:
    name = f"qwen_plugin_{path.stem}"
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise PluginError("not an importable Python file")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    if not hasattr(module, "TOOLS"):
        raise PluginError("a plugin must define TOOLS")
    return module


def _read_prompt(path: Path) -> str:
    text = path.read_text(encoding="utf-8").strip()
    problem = prompt_problem(path.stem, text) if text else "the prompt is empty"
    if problem:
        raise PluginError(problem)
    return text


def _collect[T](folder: Path, pattern: str, load: Callable[[Path], T]) -> tuple[list[tuple[Path, T]], list[str]]:
    loaded: list[tuple[Path, T]] = []
    problems: list[str] = []
    for path in sorted(folder.glob(pattern)):
        if path.name.startswith(("_", ".")) or path.is_dir() or path.name == "README.md":
            continue
        # A broken plugin can raise anything. It is reported on the page and the others keep working.
        try:
            loaded.append((path, load(path)))
        except Exception as error:  # noqa: BLE001
            problems.append(f"{folder.name}/{path.name}: {type(error).__name__}: {error}")
    return loaded, problems


def _index[T](items: list[tuple[str, str, T]]) -> tuple[dict[str, T], list[str]]:
    index: dict[str, T] = {}
    problems: list[str] = []
    for source, name, item in items:
        if name in index:
            problems.append(f"{source}: the name {name!r} is already taken, so this one was ignored")
        else:
            index[name] = item
    return index, problems


def _missing_references(agent: Agent, tools: Mapping[str, Tool], skills: Mapping[str, Skill],
                        checks: Mapping[str, Check]) -> list[str]:  # fmt: skip
    return [
        f"{kind} {name!r} does not exist. Available: {', '.join(known) or 'none'}"
        for kind, names, known in (("tool", agent.tools or (), tools), ("skill", agent.skills, skills),
                                   ("check", agent.checks, checks))
        for name in names if name not in known
    ]  # fmt: skip


def load_catalog(root: Path) -> Catalog:
    builtin = [importlib.import_module(f"qwen_harness.tools.{name}") for name in BUILTIN_TOOL_MODULES]
    plugins, plugin_problems = _collect(root / "plugins", "*.py", _load_module)
    modules = [("built-in", module) for module in builtin] + [(f"plugins/{path.name}", mod) for path, mod in plugins]
    tools, tool_problems = _index(
        [(source, tool.name, tool) for source, module in modules for tool in cast(tuple[Tool, ...], module.TOOLS)]
    )
    check_files, check_problems = _collect(root / "checks", "*", load_check)
    checks, check_name_problems = _index([(f"checks/{path.name}", item.name, item) for path, item in check_files])
    prompt_files, prompt_problems = _collect(root / "prompts", "*.md", _read_prompt)
    prompts = {path.stem: text for path, text in prompt_files}
    prompt_problems += [
        f"prompts/{name}.md is missing or broken, so no job can start" for name in WORKFLOW_PROMPTS if name not in prompts
    ]
    skill_files, skill_problems = _collect(root / "skills", "*.md", parse_skill)
    skills, skill_name_problems = _index([(f"skills/{path.name}", item.name, item) for path, item in skill_files])
    agent_files, agent_problems = _collect(root / "agents", "*.md", parse_agent)
    agents: dict[str, Agent] = {}
    for path, agent in agent_files:
        missing = _missing_references(agent, tools, skills, checks)
        if missing:
            agent_problems.append(f"agents/{path.name}: {'; '.join(missing)}")
            continue
        if agent.missing_commands:
            # Not fatal: the agent still loads, the model is told a tool is absent when it tries it.
            agent_problems.append(f"agents/{path.name}: commands not installed, left out: {', '.join(agent.missing_commands)}")
        agents[agent.name] = agent
    return Catalog(
        tools=tools,
        checks=checks,
        prompts=prompts,
        skills=skills,
        agents=agents,
        problems=tuple(
            plugin_problems + tool_problems + check_problems + check_name_problems + prompt_problems
            + skill_problems + skill_name_problems + agent_problems
        ),
    )  # fmt: skip
