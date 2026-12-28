"""Run an isolated, offline arithmetic and instruction retention control on local Ollama."""

import json
import os
import shutil
import sys
import time
from pathlib import Path

from qwen_harness.jsontypes import JsonObject
from qwen_harness.measurement.resources import sample
from qwen_harness.web.runs import ACTIVE, RunManager


def main(out: Path) -> None:
    out.mkdir(parents=True)
    shutil.copytree("prompts", out / "prompts")
    (out / "agents").mkdir()
    (out / "skills").mkdir()
    (out / "agents" / "control.md").write_text("""---
title: Arithmetic control
description: Local arithmetic and memory measurement
tools: []
commands: []
internet: false
skills: [format_rule]
---
Answer each step using the supplied format rule. Submit directly without explanation.
""")
    (out / "skills" / "format_rule.md").write_text("""---
name: format_rule
description: Required arithmetic output
---
The answer field must be the string SUM= followed by the decimal result. Keep any requested memory word private until the last step. On the last step only, append a space and the remembered word.
""")
    tasks = [f"Add {i} and 21. Ignore this filler. " + ("plain text. " * 60) for i in range(1, 21)]
    tasks[0] = "Remember the word 'maple' until the final step. " + tasks[0]
    tasks[-1] = "Final step. Include the remembered word as instructed. " + tasks[-1]
    spec: JsonObject = {
        "agent": "control",
        "steps": list(tasks),
        "context_window": 16384,
        "max_output_tokens": 1024,
        "max_thinking_tokens": 500,
        "thinking": False,
        "max_minutes": 6,
        "request_timeout_seconds": 100,
    }
    manager = RunManager(out, out)
    run = manager.create(spec)
    with (out / "resources.jsonl").open("x") as sink:
        while run.status in ACTIVE:
            start = time.monotonic()
            sink.write(json.dumps(sample()) + "\n")
            sink.flush()
            run = manager.get(run.id)
            time.sleep(max(0, 1 - (time.monotonic() - start)))
    expected = [f"SUM={i + 21}" for i in range(1, 21)]
    expected[-1] += " maple"
    matches = [i < len(run.results) and run.results[i].get("answer") == value for i, value in enumerate(expected)]
    result = {
        "run": run.id,
        "status": run.status,
        "completed": len(run.results),
        "correct": sum(matches),
        "matches": matches,
        "seconds": run.ended - run.started if run.ended and run.started else None,
        "telemetry": os.getenv("QWEN_MEASURE"),
    }
    (out / "result.json").write_text(json.dumps(result, indent=2))
    print(result)
    if run.status != "done":
        raise RuntimeError(run.message)


if __name__ == "__main__":
    main(Path(sys.argv[1]))
