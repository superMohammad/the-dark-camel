import shlex
import subprocess
from pathlib import Path
from typing import Optional

from qwen_harness.registry import Tool


def make_shell_tool(
    cwd: str | Path,
    timeout_seconds: int = 300,
    allow_list: Optional[list[str]] = None,
    deny_list: Optional[list[str]] = None,
) -> Tool:
    """Run a shell command inside `cwd`. If `allow_list` is set, only commands
    whose first token matches one of its entries may run (least-privilege default).
    Pass `allow_list=None` to permit anything; use `deny_list` to block specific commands."""
    cwd_path = Path(cwd).resolve()
    cwd_path.mkdir(parents=True, exist_ok=True)
    allow = set(allow_list) if allow_list is not None else None
    deny = set(deny_list or [])

    def run_shell(command: str, timeout: Optional[int] = None) -> str:
        try:
            tokens = shlex.split(command)
        except ValueError as error:
            raise ValueError(f"could not parse command: {error}") from error
        if not tokens:
            raise ValueError("command is empty")
        head = tokens[0]
        if head in deny:
            raise PermissionError(f"command {head!r} is denied by policy")
        if allow is not None and head not in allow:
            raise PermissionError(
                f"command {head!r} not in allow_list={sorted(allow)}. Pick one of those or ask the user to permit it."
            )
        effective_timeout = int(timeout) if timeout else timeout_seconds
        result = subprocess.run(
            tokens,
            cwd=str(cwd_path),
            capture_output=True,
            text=True,
            timeout=effective_timeout,
            check=False,
        )
        return (
            f"exit_code: {result.returncode}\n"
            f"--- stdout ---\n{result.stdout}\n"
            f"--- stderr ---\n{result.stderr}"
        )

    return Tool(
        name="run_shell",
        description=(
            "Run a shell command in the project's work directory and return exit code, stdout and stderr. "
            "The command is parsed with shlex.split; only the single parsed command runs (no pipes). "
            "Use run_python for data processing."
        ),
        parameters={
            "type": "object",
            "properties": {
                "command": {"type": "string", "description": "A single shell command, e.g. 'ls -la data'."},
                "timeout": {"type": "integer", "description": "Seconds, defaults to the tool's configured timeout.", "minimum": 1},
            },
            "required": ["command"],
        },
        run=run_shell,
    )
