from pathlib import Path
from typing import Optional

from qwen_harness.registry import Tool


def _inside(root: Path, target: Path) -> bool:
    try:
        target.resolve().relative_to(root.resolve())
    except ValueError:
        return False
    return True


def make_file_tools(root: str | Path, max_write_bytes: int = 5_000_000) -> list[Tool]:
    """Sandboxed read/write/list rooted at `root`. Keeps the agent off the
    rest of the filesystem."""
    root_path = Path(root).resolve()
    root_path.mkdir(parents=True, exist_ok=True)

    def read_file(path: str, start: int = 1, lines: int = 200) -> str:
        target = (root_path / path).resolve() if not Path(path).is_absolute() else Path(path).resolve()
        if not _inside(root_path, target):
            raise ValueError(f"path must be inside {root_path}")
        if not target.exists():
            raise FileNotFoundError(f"no file at {target}")
        text = target.read_text(encoding="utf-8", errors="replace").splitlines()
        start = max(start, 1)
        lines = max(min(lines, 2000), 1)
        return "\n".join(text[start - 1 : start - 1 + lines])

    def write_file(path: str, content: str, append: bool = False) -> str:
        target = (root_path / path).resolve() if not Path(path).is_absolute() else Path(path).resolve()
        if not _inside(root_path, target):
            raise ValueError(f"path must be inside {root_path}")
        if len(content.encode("utf-8")) > max_write_bytes:
            raise ValueError(f"content too large (>{max_write_bytes} bytes)")
        target.parent.mkdir(parents=True, exist_ok=True)
        mode = "a" if append else "w"
        with target.open(mode, encoding="utf-8") as sink:
            sink.write(content)
        return f"wrote {len(content)} chars to {target}"

    def list_dir(path: str = ".", depth: int = 1) -> str:
        target = (root_path / path).resolve() if not Path(path).is_absolute() else Path(path).resolve()
        if not _inside(root_path, target):
            raise ValueError(f"path must be inside {root_path}")
        depth = max(min(depth, 5), 1)
        entries: list[str] = []
        base_depth = len(target.parts)
        for entry in sorted(target.rglob("*")):
            if len(entry.parts) - base_depth > depth:
                continue
            marker = "/" if entry.is_dir() else ""
            entries.append(f"{entry.relative_to(target)}{marker}")
        return "\n".join(entries) if entries else "(empty)"

    return [
        Tool(
            name="read_file",
            description="Read a UTF-8 text file from the sandbox. Returns a line range.",
            parameters={
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Path relative to the sandbox root."},
                    "start": {"type": "integer", "description": "1-indexed first line to return.", "minimum": 1},
                    "lines": {"type": "integer", "description": "How many lines to return (max 2000).", "minimum": 1},
                },
                "required": ["path"],
            },
            run=read_file,
        ),
        Tool(
            name="write_file",
            description="Write or append UTF-8 text to a file inside the sandbox. Creates parent dirs.",
            parameters={
                "type": "object",
                "properties": {
                    "path": {"type": "string"},
                    "content": {"type": "string"},
                    "append": {"type": "boolean", "description": "Append instead of overwrite."},
                },
                "required": ["path", "content"],
            },
            run=write_file,
        ),
        Tool(
            name="list_dir",
            description="List files inside the sandbox, up to a given depth.",
            parameters={
                "type": "object",
                "properties": {
                    "path": {"type": "string"},
                    "depth": {"type": "integer", "minimum": 1, "maximum": 5},
                },
                "required": [],
            },
            run=list_dir,
        ),
    ]
