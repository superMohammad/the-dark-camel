import difflib

from qwen_harness.catalog import Tool, ToolContext
from qwen_harness.jsontypes import JsonObject

_MAX_LINES = 2000
_MAX_ENTRIES = 500
_HEADER_CHARS = 200
_CONTEXT_LINES = 3


def _list_files(arguments: JsonObject, context: ToolContext) -> str:
    target = context.workspace.resolve(str(arguments.get("path", ".")))
    if not target.is_dir():
        raise NotADirectoryError(f"{arguments.get('path')} is not a folder")
    files = [
        path
        for path in sorted(target.rglob("*"))
        if path.is_file() and not path.is_symlink()
        and not any(part.startswith(".") for part in path.relative_to(target).parts)
    ]  # fmt: skip
    lines = [f"{context.workspace.display(path)}  ({path.stat().st_size} bytes)" for path in files[:_MAX_ENTRIES]]
    if len(files) > _MAX_ENTRIES:
        lines.append(f"… and {len(files) - _MAX_ENTRIES} more. List a subfolder to narrow down.")
    return "\n".join(lines) or "The folder is empty."


def _read_file(arguments: JsonObject, context: ToolContext) -> str:
    start, count = arguments.get("start_line", 1), arguments.get("line_count", 400)
    assert isinstance(start, int) and isinstance(count, int)
    data = context.workspace.resolve(str(arguments["path"])).read_bytes()
    if b"\0" in data[:8192]:
        raise ValueError("this is a binary file. Open it with run_python instead")
    lines = data.decode("utf-8", errors="replace").split("\n")
    if start > len(lines):
        raise ValueError(f"the file has only {len(lines)} lines")
    room = context.room - _HEADER_CHARS
    shown: list[str] = []
    for line in lines[start - 1 : start - 1 + count]:
        if shown and room < len(line) + 1:
            break
        shown.append(line)
        room -= len(line) + 1
    last = start - 1 + len(shown)
    more = f". Go on with start_line {last + 1}" if last < len(lines) else ""
    if room < 0:
        more = f". Line {start} is {len(shown[0])} characters long and cut here, use run_python to slice it{more}"
        shown = [shown[0][: context.room - _HEADER_CHARS]]
    return f"[lines {start}-{last} of {len(lines)}{more}]\n" + "\n".join(shown)


def _write_file(arguments: JsonObject, context: ToolContext) -> str:
    target = context.workspace.resolve(str(arguments["path"]))
    target.parent.mkdir(parents=True, exist_ok=True)
    content = str(arguments["content"])
    with target.open("a" if arguments.get("append", False) else "w", encoding="utf-8", errors="replace") as sink:
        sink.write(content)
    return f"Wrote {len(content)} characters. {context.workspace.display(target)} is now {target.stat().st_size} bytes."


def _closest(text: str, old: str) -> str:
    """Where the model probably meant to edit, so it can correct itself in one try."""
    lines = text.split("\n")
    wanted = next((line.strip() for line in old.split("\n") if line.strip()), "")
    near = difflib.get_close_matches(wanted, [line.strip() for line in lines], n=1, cutoff=0.6)
    if not near:
        return "Nothing similar is in the file."
    index = next(number for number, line in enumerate(lines) if line.strip() == near[0])
    shown = "\n".join(lines[max(index - _CONTEXT_LINES, 0) : index + old.count("\n") + 1 + _CONTEXT_LINES])
    return f"The closest place is line {index + 1}:\n{shown}"


def _edit_file(arguments: JsonObject, context: ToolContext) -> str:
    target = context.workspace.resolve(str(arguments["path"]))
    old, new = str(arguments["old_text"]), str(arguments["new_text"])
    text = target.read_bytes().decode("utf-8")
    if old == new:
        raise ValueError("old_text and new_text are the same, nothing to change")
    found = text.count(old)
    if found == 0:
        raise ValueError(f"old_text is not in the file, nothing was changed. {_closest(text, old)}")
    if found > 1:
        raise ValueError(f"old_text is in the file {found} times, nothing was changed. Add the lines around it")
    start = text[: text.index(old)].count("\n")
    changed = text.replace(old, new)
    target.write_bytes(changed.encode("utf-8"))
    first, last = max(start - _CONTEXT_LINES, 0), start + new.count("\n") + 1 + _CONTEXT_LINES
    lines = changed.split("\n")
    removed = old.count("\n") + 1
    return f"Replaced {removed} lines. Lines {first + 1}-{min(last, len(lines))} are now:\n" + "\n".join(lines[first:last])


TOOLS = (
    Tool(
        name="list_files",
        title="List files",
        description="List every file in the job folder /work, with sizes.",
        parameters={
            "type": "object",
            "additionalProperties": False,
            "properties": {"path": {"type": "string", "description": "Folder to list. Default: /work"}},
        },
        run=_list_files,
    ),
    Tool(
        name="read_file",
        title="Read a file",
        description="Read a text file in /work. A long file comes in parts, the first line says where to go on.",
        parameters={
            "type": "object",
            "additionalProperties": False,
            "required": ["path"],
            "properties": {
                "path": {"type": "string"},
                "start_line": {"type": "integer", "minimum": 1, "description": "Default 1"},
                "line_count": {"type": "integer", "minimum": 1, "maximum": _MAX_LINES, "description": "Default 400"},
            },
        },
        run=_read_file,
    ),
    Tool(
        name="write_file",
        title="Write a file",
        description="Create or replace a text file in /work. Set append to add to the end, for long documents.",
        parameters={
            "type": "object",
            "additionalProperties": False,
            "required": ["path", "content"],
            "properties": {
                "path": {"type": "string"},
                "content": {"type": "string"},
                "append": {"type": "boolean", "description": "Default false"},
            },
        },
        run=_write_file,
    ),
    Tool(
        name="edit_file",
        title="Change a file",
        description="Replace one exact piece of a text file in /work. Fails without changing anything unless old_text is "
        "in the file exactly once. Always use this to change existing files.",
        parameters={
            "type": "object",
            "additionalProperties": False,
            "required": ["path", "old_text", "new_text"],
            "properties": {
                "path": {"type": "string"},
                "old_text": {"type": "string", "minLength": 1, "description": "Copied exactly, with its indentation"},
                "new_text": {"type": "string", "description": "Empty to delete the piece"},
            },
        },
        run=_edit_file,
    ),
)
