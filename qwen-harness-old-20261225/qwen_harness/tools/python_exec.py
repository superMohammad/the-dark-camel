import subprocess
import sys
import tempfile
from pathlib import Path

from qwen_harness.registry import Tool


def make_python_tool(cwd: str | Path, timeout_seconds: int = 600) -> Tool:
    """Run a python script in a fresh subprocess inside `cwd`. The script is
    written to a file and invoked with `python -I` so it doesn't import from
    the current directory, which stops a planted `json.py` next to downloaded
    data from hijacking imports."""
    cwd_path = Path(cwd).resolve()
    cwd_path.mkdir(parents=True, exist_ok=True)
    scripts_dir = cwd_path / "_scripts"
    scripts_dir.mkdir(exist_ok=True)

    def run_python(code: str, timeout: int = 0) -> str:
        with tempfile.NamedTemporaryFile(
            mode="w", suffix=".py", delete=False, dir=scripts_dir, encoding="utf-8"
        ) as sink:
            sink.write(code)
            script_path = Path(sink.name)
        effective_timeout = timeout if timeout else timeout_seconds
        try:
            result = subprocess.run(
                [sys.executable, "-I", str(script_path)],
                cwd=str(cwd_path),
                capture_output=True,
                text=True,
                timeout=effective_timeout,
                check=False,
            )
        except subprocess.TimeoutExpired as error:
            return (
                f"timeout after {effective_timeout}s\n"
                f"--- stdout (partial) ---\n{(error.stdout or '').decode(errors='replace') if isinstance(error.stdout, bytes) else (error.stdout or '')}\n"
                f"--- stderr (partial) ---\n{(error.stderr or '').decode(errors='replace') if isinstance(error.stderr, bytes) else (error.stderr or '')}"
            )
        return (
            f"exit_code: {result.returncode}\n"
            f"script: {script_path}\n"
            f"--- stdout ---\n{result.stdout}\n"
            f"--- stderr ---\n{result.stderr}"
        )

    return Tool(
        name="run_python",
        description=(
            "Run a Python 3 script in an isolated subprocess inside the work dir. "
            "Use this for data processing, plotting (matplotlib), network calls, computing numbers. "
            "Write the whole script in one call; it starts fresh each time (no state between calls). "
            "Save artifacts (charts, csv, json) to files and return the paths in your next message."
        ),
        parameters={
            "type": "object",
            "properties": {
                "code": {"type": "string", "description": "The full Python source to execute."},
                "timeout": {"type": "integer", "description": "Seconds; defaults to the tool's configured timeout.", "minimum": 1},
            },
            "required": ["code"],
        },
        run=run_python,
    )
