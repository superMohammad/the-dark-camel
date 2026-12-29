"""Runs the fixed tasks in evals/ on the real model and scores them with code the model never sees.

NAME.md    settings between two --- lines (agent, expect, settings), then the task. A line with only === starts a new step
NAME.sh    the score: runs in the job folder, $1 is the last result as JSON, exit code 0 passes
"""

import argparse
import json
import re
import subprocess
import time
import urllib.request
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import cast

import yaml

from qwen_harness.jsontypes import JsonObject
from qwen_harness.trace import NodeRecord, read_nodes

POLL_SECONDS = 3
SCORE_TIMEOUT_SECONDS = 300


@dataclass(frozen=True)
class Case:
    name: str
    agent: str
    expect: tuple[str, ...]
    settings: JsonObject
    steps: tuple[str, ...]
    score: Path


@dataclass(frozen=True)
class Score:
    label: str
    name: str
    passed: bool
    why: str
    status: str
    run_id: str
    minutes: float
    turns: int
    tool_errors: int
    loops_noticed: int
    thinking_stopped: int
    compactions: int
    sent_back: int


def read_case(path: Path) -> Case:
    _, meta_text, body = path.read_text(encoding="utf-8").split("---\n", 2)
    meta = cast(JsonObject, yaml.safe_load(meta_text))
    expect = meta.get("expect", ["done"])
    return Case(
        name=path.stem,
        agent=str(meta.get("agent", "pentest")),
        expect=tuple(cast(list[str], expect)),
        settings=cast(JsonObject, meta.get("settings", {})),
        steps=tuple(step.strip() for step in re.split(r"^===$", body, flags=re.MULTILINE)),
        score=path.with_suffix(".sh"),
    )


def request(url: str, body: JsonObject | None) -> JsonObject:
    data = None if body is None else json.dumps(body).encode()
    call = urllib.request.Request(url, data, {"Content-Type": "application/json"})
    with urllib.request.urlopen(call, timeout=60) as response:
        return cast(JsonObject, json.load(response))


def judge(case: Case, run: JsonObject, folder: Path) -> tuple[bool, str]:
    if run["status"] not in case.expect:
        return False, f"ended as {run['status']}, expected {' or '.join(case.expect)}. {str(run['message'])[:300]}"
    results = cast(list[JsonObject], run["results"])
    result_file = folder / "score_input.json"
    result_file.write_text(json.dumps(results[-1] if results else {"message": run["message"]}), encoding="utf-8")
    outcome = subprocess.run(
        ["/bin/bash", str(case.score.resolve()), str(result_file.resolve())],
        cwd=folder / "work", capture_output=True, text=True, timeout=SCORE_TIMEOUT_SECONDS, check=False,
    )  # fmt: skip
    return outcome.returncode == 0, f"{outcome.stdout}{outcome.stderr}".strip()[-600:]


def measure(label: str, case: Case, run: JsonObject, nodes: list[NodeRecord], passed: bool, why: str) -> Score:
    titles = [node.title for node in nodes]
    return Score(
        label=label,
        name=case.name,
        passed=passed,
        why=why,
        status=str(run["status"]),
        run_id=str(run["id"]),
        minutes=round((cast(float, run["ended"]) - cast(float, run["started"])) / 60, 1),
        turns=sum(node.type == "think" for node in nodes),
        tool_errors=sum(node.type == "tool" and node.status == "problem" for node in nodes),
        loops_noticed=titles.count("Noticed it was repeating itself"),
        thinking_stopped=sum(title in ("Thinking went in circles", "Thought for too long") for title in titles),
        compactions=titles.count("Compacted its memory"),
        sent_back=sum(node.type == "check" and ("Sent back" in node.title or "objected" in node.title) for node in nodes),
    )


def run_case(app: str, data: Path, label: str, case: Case) -> Score:
    spec: JsonObject = {**case.settings, "agent": case.agent, "steps": list(case.steps)}
    run = request(f"{app}/api/runs", spec)
    while run["status"] in ("queued", "running"):
        time.sleep(POLL_SECONDS)
        run = request(f"{app}/api/runs/{run['id']}", None)
    folder = data / "runs" / str(run["id"])
    passed, why = judge(case, run, folder)
    return measure(label, case, run, list(read_nodes(folder / "trace.jsonl").values()), passed, why)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--app", required=True, help="address of the running app, such as http://localhost:8765")
    parser.add_argument("--data", type=Path, required=True, help="the data folder of that app")
    parser.add_argument("--label", required=True, help="what changed since the last time, written next to the scores")
    parser.add_argument("cases", nargs="+", type=Path, help="evals/*.md")
    options = parser.parse_args()
    scores: list[Score] = []
    for path in options.cases:
        score = run_case(options.app, options.data, options.label, read_case(path))
        scores.append(score)
        with (options.data / "scores.jsonl").open("a", encoding="utf-8") as sink:
            sink.write(json.dumps(asdict(score)) + "\n")
        print(f"{'PASS' if score.passed else 'FAIL'} {score.name:22} {score.status:8} {score.minutes:5} min  "
              f"{score.turns:3} turns  errors {score.tool_errors}  loops {score.loops_noticed}  "
              f"thinking stopped {score.thinking_stopped}  compacted {score.compactions}  "
              f"sent back {score.sent_back}  {'' if score.passed else score.why}", flush=True)  # fmt: skip
    print(f"{sum(score.passed for score in scores)} of {len(scores)} passed")


if __name__ == "__main__":
    main()
