import json
from typing import Any, Callable, Optional

from qwen_harness.registry import Tool


def make_submit_result_tool(
    schema: Optional[dict] = None,
    on_submit: Optional[Callable[[dict], None]] = None,
) -> Tool:
    """A terminal tool that forces the model to end with structured JSON.
    When the agent is confident, it calls submit_result({...}) and the harness
    stops; the tool's return is the canonical final answer. Give a JSON schema
    to validate shape."""

    def submit_result(**payload: Any) -> str:
        if schema is not None:
            missing = [key for key in schema.get("required", []) if key not in payload]
            if missing:
                raise ValueError(f"missing required keys: {missing}")
        if on_submit is not None:
            on_submit(payload)
        return json.dumps({"ok": True, "result": payload}, default=str)

    parameters = schema if schema is not None else {
        "type": "object",
        "properties": {},
        "additionalProperties": True,
    }
    return Tool(
        name="submit_result",
        description=(
            "Submit the final structured answer as JSON. Call this ONCE when the work is complete. "
            "The arguments ARE the result; the harness returns them verbatim."
        ),
        parameters=parameters,
        run=submit_result,
        returns_json=True,
    )
