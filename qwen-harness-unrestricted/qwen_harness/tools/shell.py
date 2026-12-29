from typing import cast

from qwen_harness.catalog import Tool, ToolContext
from qwen_harness.jsontypes import JsonObject
from qwen_harness.tools._command import DEFAULT_TIMEOUT_SECONDS, describe


def _run_shell(arguments: JsonObject, context: ToolContext) -> str:
    timeout = cast(int, arguments.get("timeout_seconds", DEFAULT_TIMEOUT_SECONDS))
    command = ["/bin/bash", "-o", "pipefail", "-c", str(arguments["command"])]
    return describe(context.workspace.run(command, timeout, context.cancel), timeout)


TOOLS = (
    Tool(
        name="run_shell",
        title="Command line",
        description=(
            "Run a bash command in /work. Pipes and redirects work. Only /work is writable and nothing is asked "
            "interactively. For calculations and data, use run_python."
        ),
        parameters={
            "type": "object",
            "additionalProperties": False,
            "required": ["command"],
            "properties": {
                "command": {"type": "string", "minLength": 1},
                "timeout_seconds": {"type": "integer", "minimum": 1, "description": "Default 600"},
            },
        },
        run=_run_shell,
    ),
)
