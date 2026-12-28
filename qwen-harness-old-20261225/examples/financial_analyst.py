"""Example: run the harness as a financial analyst.

Usage:
    bash run_qwen.sh                       # in one terminal
    python examples/financial_analyst.py AAPL   # in another
"""
import json
import sys
from pathlib import Path

from qwen_harness import Config, Limits, Registry, run_job
from qwen_harness.plugins import load_all
from qwen_harness.tools import (
    make_chart_tool,
    make_file_tools,
    make_python_tool,
    make_shell_tool,
    make_submit_result_tool,
    make_web_fetch_tool,
    make_web_search_tool,
)

HERE = Path(__file__).resolve().parent.parent
TRADE_SCHEMA = {
    "type": "object",
    "properties": {
        "ticker": {"type": "string"},
        "direction": {"type": "string", "enum": ["long", "short"]},
        "entry": {"type": "number"},
        "stop_loss": {"type": "number"},
        "take_profit": {"type": "number"},
        "r_multiple": {"type": "number"},
        "rationale": {"type": "string"},
        "evidence": {"type": "array", "items": {"type": "string"}},
        "confidence": {"type": "number", "minimum": 0, "maximum": 1},
        "risks": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["ticker", "direction", "entry", "stop_loss", "take_profit", "rationale", "evidence", "confidence", "risks"],
}


def verify(task, text: str) -> tuple[bool, str | None]:
    if '"ok": true' not in (text or ""):
        return False, None
    try:
        # the harness echoes submit_result as `{"ok": true, "result": {...}}`
        start = text.find("{")
        end = text.rfind("}")
        payload = json.loads(text[start : end + 1])
        result = payload.get("result", {})
        required = TRADE_SCHEMA["required"]
        if any(key not in result for key in required):
            return False, None
        if result["stop_loss"] == result["entry"] or result["take_profit"] == result["entry"]:
            return False, "stop_loss or take_profit equals entry"
        return True, json.dumps(result, default=str)
    except (json.JSONDecodeError, ValueError):
        return False, None


def main(ticker: str) -> None:
    work_dir = HERE / "runs" / f"fin-{ticker.lower()}"
    sandbox = work_dir / "sandbox"

    registry = Registry()
    registry.add_tools(make_file_tools(sandbox))
    registry.add_tool(make_shell_tool(sandbox, allow_list=["ls", "cat", "head", "tail", "wc"]))
    registry.add_tool(make_python_tool(sandbox))
    registry.add_tool(make_web_search_tool())
    registry.add_tool(make_web_fetch_tool())
    registry.add_tool(make_chart_tool(sandbox))
    registry.add_tool(make_submit_result_tool(schema=TRADE_SCHEMA))

    load_all(registry, plugins_dir=HERE / "plugins", skills_dir=HERE / "skills")

    config = Config(
        work_dir=work_dir,
        use_skills=("general", "financial_analyst"),
        structured_output=False,  # we use submit_result for shape; free prose in between is fine
        limits=Limits(request_timeout_seconds=6 * 3600),
    )
    report = run_job(
        config=config,
        registry=registry,
        system=(
            "You are a disciplined analyst. Use the skills loaded into this prompt. "
            "Never trade on fabricated data. End by calling submit_result."
        ),
        goal=f"Propose a trade idea for ticker {ticker} with entry, stop and take-profit, backed by evidence.",
        verify=verify,
        tasks=[f"Analyse {ticker} and submit the trade plan."],
        recall_scope=f"ticker:{ticker.upper()}",
    )
    print(json.dumps(report, indent=2, default=str))


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "AAPL")
