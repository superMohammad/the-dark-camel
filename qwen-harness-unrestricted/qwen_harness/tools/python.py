import hashlib
import sys
from typing import cast

from qwen_harness.catalog import Tool, ToolContext
from qwen_harness.jsontypes import JsonObject
from qwen_harness.tools._command import DEFAULT_TIMEOUT_SECONDS, describe


def _run_python(arguments: JsonObject, context: ToolContext) -> str:
    timeout = cast(int, arguments.get("timeout_seconds", DEFAULT_TIMEOUT_SECONDS))
    code = str(arguments["code"])
    script = context.workspace.resolve(f".scripts/{hashlib.sha256(code.encode(errors='replace')).hexdigest()[:12]}.py")
    script.parent.mkdir(exist_ok=True)
    script.write_text(code, encoding="utf-8", errors="replace")
    # -I keeps a file such as /work/json.py from replacing a standard module.
    command = [sys.executable, "-P", "-u", context.workspace.display(script)]
    return describe(context.workspace.run(command, timeout, context.cancel), timeout)


TOOLS = (
    Tool(
        name="run_python",
        title="Run Python",
        description=(
            "Run a complete Python 3 script in /work. numpy, pandas, matplotlib, yfinance (market prices) and "
            "requests are installed, and the internet is reachable. Nothing is kept between calls except files, "
            "so save data in /work. Print what you need to see."
        ),
        parameters={
            "type": "object",
            "additionalProperties": False,
            "required": ["code"],
            "properties": {
                "code": {"type": "string", "minLength": 1},
                "timeout_seconds": {"type": "integer", "minimum": 1, "description": "Default 600"},
            },
        },
        run=_run_python,
    ),
)
