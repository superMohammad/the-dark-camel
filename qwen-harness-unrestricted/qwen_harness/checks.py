"""Checks decide whether a result is good enough. Drop a file in checks/ and name it in an agent:

NAME.py   def check(result, workspace) -> list of problems, empty when all is well
NAME.sh   runs in the job folder, $1 is a file with the result as JSON. Exit code 0 passes, else its output is the problem
NAME.md   plain-language criteria. A second look by the model, which sees only the task, the result and its files
"""

import importlib.util
import json
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from qwen_harness.cancel import CancelToken
from qwen_harness.jsontypes import JsonObject
from qwen_harness.workspace import Workspace

SCRIPT_TIMEOUT_SECONDS = 900
SHOWN = 3000
RESULT_FILE = ".outputs/result.json"

type Review = Callable[[str], list[str]]


class CheckError(ValueError):
    pass


@dataclass(frozen=True)
class CheckContext:
    workspace: Workspace
    cancel: CancelToken
    review: Review


@dataclass(frozen=True)
class Check:
    name: str
    by_model: bool
    run: Callable[[JsonObject, CheckContext], list[str]]


def _from_python(path: Path) -> Check:
    name = f"qwen_check_{path.stem}"
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise CheckError("not an importable Python file")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    function = getattr(module, "check", None)
    if not callable(function):
        raise CheckError("the file must define check(result, workspace)")

    def run(result: JsonObject, context: CheckContext) -> list[str]:
        problems = function(result, context.workspace)
        if not isinstance(problems, list) or not all(isinstance(item, str) for item in problems):
            raise CheckError(f"check() must return a list of texts, not {problems!r}")
        return problems

    return Check(name=path.stem, by_model=False, run=run)


def _from_shell(path: Path) -> Check:
    script = path.read_text(encoding="utf-8")

    def run(result: JsonObject, context: CheckContext) -> list[str]:
        target = context.workspace.resolve(RESULT_FILE)
        target.parent.mkdir(exist_ok=True)
        target.write_text(json.dumps(result), encoding="utf-8")
        command = ["/bin/bash", "-c", script, path.name, f"/work/{RESULT_FILE}"]
        outcome = context.workspace.run(command, SCRIPT_TIMEOUT_SECONDS, context.cancel)
        output = f"{outcome.stdout}\n{outcome.stderr}".strip()[-SHOWN:]
        if outcome.timed_out:
            return [f"{path.name} did not finish within {SCRIPT_TIMEOUT_SECONDS} seconds.\n{output}"]
        return [] if outcome.exit_code == 0 else [output or f"{path.name} ended with exit code {outcome.exit_code}"]

    return Check(name=path.stem, by_model=False, run=run)


def _from_text(path: Path) -> Check:
    criteria = path.read_text(encoding="utf-8").strip()
    if not criteria:
        raise CheckError("the criteria are empty")
    return Check(name=path.stem, by_model=True, run=lambda result, context: context.review(criteria))


LOADERS: dict[str, Callable[[Path], Check]] = {".py": _from_python, ".sh": _from_shell, ".md": _from_text}


def load_check(path: Path) -> Check:
    if path.suffix not in LOADERS:
        raise CheckError(f"a check must be a {', '.join(LOADERS)} file")
    return LOADERS[path.suffix](path)
