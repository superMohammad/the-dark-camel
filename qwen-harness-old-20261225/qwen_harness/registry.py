from dataclasses import dataclass
from typing import Any, Callable, Optional


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    parameters: dict
    run: Callable[..., Any]
    returns_json: bool = False


@dataclass(frozen=True)
class Skill:
    name: str
    content: str
    tags: tuple[str, ...] = ()
    source: Optional[str] = None


class Registry:
    """Hot-swappable plugin registry. Adding and removing tools or skills
    between sessions is the plugin surface; inside a session the prompt prefix
    stays stable so the KV cache survives."""

    def __init__(self) -> None:
        self._tools: dict[str, Tool] = {}
        self._skills: dict[str, Skill] = {}
        self._system_blocks: list[tuple[str, str]] = []

    def add_tool(self, tool: Tool) -> None:
        self._tools[tool.name] = tool

    def add_tools(self, tools: list[Tool]) -> None:
        for tool in tools:
            self.add_tool(tool)

    def remove_tool(self, name: str) -> None:
        self._tools.pop(name, None)

    def tools(self, names: Optional[list[str]] = None) -> dict[str, Tool]:
        if names is None:
            return dict(self._tools)
        return {name: self._tools[name] for name in names if name in self._tools}

    def tool_specs(self, names: Optional[list[str]] = None) -> list[dict]:
        active = self.tools(names)
        return [
            {
                "type": "function",
                "function": {
                    "name": name,
                    "description": tool.description,
                    "parameters": tool.parameters,
                },
            }
            for name, tool in sorted(active.items())
        ]

    def add_skill(self, skill: Skill) -> None:
        self._skills[skill.name] = skill

    def remove_skill(self, name: str) -> None:
        self._skills.pop(name, None)

    def skills(self) -> dict[str, Skill]:
        return dict(self._skills)

    def add_system_block(self, name: str, content: str) -> None:
        self._system_blocks = [(key, value) for key, value in self._system_blocks if key != name]
        self._system_blocks.append((name, content))

    def remove_system_block(self, name: str) -> None:
        self._system_blocks = [(key, value) for key, value in self._system_blocks if key != name]

    def compose_system_prompt(self, base: str, use_skills: Optional[list[str]] = None) -> str:
        parts: list[str] = [base.strip()] if base and base.strip() else []
        for name, content in self._system_blocks:
            parts.append(f"## {name}\n{content.strip()}")
        selected = list(self._skills.keys()) if use_skills is None else use_skills
        for name in selected:
            skill = self._skills.get(name)
            if skill is None:
                continue
            parts.append(f"## Skill: {skill.name}\n{skill.content.strip()}")
        return "\n\n".join(parts)
