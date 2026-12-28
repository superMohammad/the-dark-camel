import importlib.util
import re
import sys
from pathlib import Path
from typing import Optional

from qwen_harness.registry import Registry, Skill


def load_plugins_from_dir(registry: Registry, directory: str | Path) -> list[str]:
    """Discover python plugins in a directory. Each file must expose
    `def register(registry): ...` which installs its tools, skills or system blocks."""
    root = Path(directory)
    if not root.is_dir():
        return []
    loaded: list[str] = []
    for file in sorted(root.glob("*.py")):
        if file.name.startswith("_"):
            continue
        module_name = f"qwen_plugin_{file.stem}"
        spec = importlib.util.spec_from_file_location(module_name, file)
        if spec is None or spec.loader is None:
            raise ImportError(f"could not load plugin {file}")
        module = importlib.util.module_from_spec(spec)
        sys.modules[module_name] = module
        spec.loader.exec_module(module)
        register = getattr(module, "register", None)
        if not callable(register):
            raise ImportError(f"plugin {file} must define register(registry)")
        register(registry)
        loaded.append(file.stem)
    return loaded


_FRONTMATTER = re.compile(r"\A---\s*\n(.*?)\n---\s*\n?(.*)\Z", re.DOTALL)


def _parse_frontmatter(text: str) -> tuple[dict, str]:
    match = _FRONTMATTER.match(text)
    if not match:
        return {}, text
    header_text, body = match.group(1), match.group(2)
    meta: dict[str, str | list[str]] = {}
    for line in header_text.splitlines():
        if ":" not in line:
            continue
        key, _, value = line.partition(":")
        key = key.strip()
        value = value.strip()
        if value.startswith("[") and value.endswith("]"):
            meta[key] = [piece.strip().strip('"').strip("'") for piece in value[1:-1].split(",") if piece.strip()]
        else:
            meta[key] = value.strip('"').strip("'")
    return meta, body


def load_skills_from_dir(registry: Registry, directory: str | Path) -> list[str]:
    """A skill is a markdown file. Optional frontmatter: `name`, `tags`.
    The filename is used as the default name."""
    root = Path(directory)
    if not root.is_dir():
        return []
    loaded: list[str] = []
    for file in sorted(root.glob("*.md")):
        meta, body = _parse_frontmatter(file.read_text(encoding="utf-8"))
        raw_tags = meta.get("tags", ())
        tags = tuple(raw_tags) if isinstance(raw_tags, list) else (() if not raw_tags else (str(raw_tags),))
        skill = Skill(
            name=str(meta.get("name", file.stem)),
            content=body.strip(),
            tags=tags,
            source=str(file),
        )
        registry.add_skill(skill)
        loaded.append(skill.name)
    return loaded


def load_all(registry: Registry, plugins_dir: Optional[Path], skills_dir: Optional[Path]) -> dict[str, list[str]]:
    report: dict[str, list[str]] = {"plugins": [], "skills": []}
    if plugins_dir is not None:
        report["plugins"] = load_plugins_from_dir(registry, plugins_dir)
    if skills_dir is not None:
        report["skills"] = load_skills_from_dir(registry, skills_dir)
    return report
