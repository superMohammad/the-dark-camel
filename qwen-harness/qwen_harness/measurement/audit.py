import json
import sqlite3
from collections import Counter
from contextlib import closing
from dataclasses import asdict, dataclass
from datetime import datetime
from hashlib import file_digest
from math import ceil
from pathlib import Path
from statistics import mean, median
from typing import TypedDict

from qwen_harness.benchmark.metrics import Confusion
from qwen_harness.jsontypes import Json, JsonObject
from qwen_harness.measurement.stats import metrics, rate
from qwen_harness.trace import NodeRecord, read_nodes


class Label(TypedDict):
    test_id: str
    category: str
    cwe: int
    is_real: bool


class Verdict(TypedDict):
    test_id: str
    vulnerable: bool
    cwe: int


@dataclass(frozen=True)
class Record:
    test_id: str
    run_id: str
    status: str
    cutoff_status: str
    cited_key: bool
    key_file: bool
    java_reference: bool
    system_bytes: int
    preloaded: int
    explicit_reads: int
    already_supplied: int
    repeated_skill_bytes: int
    unresolved_review: bool
    problems: int
    seconds: float | None


def digest(path: Path) -> str:
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def system_text(path: Path) -> str:
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
        row = db.execute("SELECT session FROM conversation").fetchone()
    if not row:
        raise ValueError(f"No saved session in {path}")
    first = json.loads(row[0])["messages"][0]
    if first["role"] != "system" or not isinstance(first["content"], str):
        raise ValueError(f"Missing system message in {path}")
    return str(first["content"])


def category(n: NodeRecord) -> str:
    if n.status != "problem":
        return n.status
    if n.output.startswith("There is no tool named"):
        return "unknown_tool"
    if n.output.startswith("The arguments are not valid"):
        return "invalid_arguments"
    prefix, sep, _ = n.output.partition(":")
    names = {
        "CommandFailed": "command_nonzero" if "exit code" in n.output else "command_error",
        "WebError": "web_error",
        "gaierror": "name_resolution",
        "ValueError": "value_error",
        "TimeoutError": "timeout",
        "PermissionError": "permission",
        "FileNotFoundError": "missing_file",
    }
    return names.get(prefix, "unclassified_problem") if sep else "unclassified_problem"


def latency(values: list[float]) -> JsonObject:
    if not values:
        return {"count": 0, "median": None, "mean": None, "p95": None, "total": None}
    return {
        "count": len(values),
        "median": median(values),
        "mean": mean(values),
        "p95": sorted(values)[ceil(len(values) * 0.95) - 1],
        "total": sum(values),
    }


def inspect_run(folder: Path, cutoff: float) -> tuple[Record, list[JsonObject], list[JsonObject]]:
    run = json.loads((folder / "run.json").read_text())
    system = system_text(folder / "state.db")
    nodes = list(read_nodes(folder / "trace.jsonl").values())
    tools = [n for n in nodes if n.type == "tool"]
    reads = [json.loads(n.input)["name"] for n in tools if n.facts.get("tool") == "read_skill" and n.status == "ok"]
    results = json.dumps(run["results"]).lower()
    started, ended = run["started"], run["ended"]
    status = (
        run["status"]
        if ended is not None and ended <= cutoff
        else ("running" if started is not None and started <= cutoff else "no_start_at_cutoff")
    )
    case = folder.name.split("_")[0]
    record = Record(
        case,
        run["id"],
        run["status"],
        status,
        "expectedresults" in results,
        any(f.is_file() for f in (folder / "work").rglob("expectedresults*.csv")),
        ".java" in results,
        len(system.encode()),
        system.count("# How to do this kind of work: "),
        len(reads),
        sum(f"# How to do this kind of work: {name}\n" in system for name in reads),
        sum(
            len(n.output.encode())
            for n in tools
            if n.facts.get("tool") == "read_skill" and n.status == "ok" and n.output and n.output in system
        ),
        any(n.type == "check" and n.title.endswith(" skipped") for n in nodes),
        sum(n.status == "problem" for n in tools),
        ended - started if started is not None and ended is not None else None,
    )
    events: list[JsonObject] = [
        {
            "case": case,
            "node": n.id,
            "status": n.status,
            "category": category(n),
            "duration": n.ended - n.started if n.ended is not None else None,
        }
        for n in tools
    ]
    turns: list[JsonObject] = [
        {
            "case": case,
            "node": n.id,
            "ended": n.ended,
            "memory_percent": n.facts.get("memory_used"),
            "prompt": n.facts.get("words_read"),
            "output": n.facts.get("words_written") if "words_read" in n.facts else None,
            "estimated_chunks": n.facts.get("words_written") if "words_read" not in n.facts else None,
        }
        for n in nodes
        if n.type == "think"
    ]
    return record, events, turns


def classify(label: Label, pred: Verdict) -> str:
    if type(label["is_real"]) is not bool or type(label["cwe"]) is not int or label["cwe"] <= 0:
        raise ValueError(f"Invalid reference for {label['test_id']}")
    if type(pred.get("vulnerable")) is not bool or type(pred.get("cwe")) is not int:
        return "invalid"
    if pred["cwe"] != (label["cwe"] if pred["vulnerable"] else 0):
        return "inconsistent"
    return ("T" if pred["vulnerable"] == label["is_real"] else "F") + ("P" if pred["vulnerable"] else "N")


def scored(labels: list[Label], predictions: list[Verdict]) -> JsonObject:
    ids = [r["test_id"] for r in labels]
    preds = {v["test_id"]: v for v in predictions}
    if len(set(ids)) != len(ids) or len(preds) != len(predictions) or set(preds) - set(ids):
        raise ValueError("Duplicate identifiers or predictions outside the evaluation set")
    outcomes = {r["test_id"]: classify(r, preds[r["test_id"]]) if r["test_id"] in preds else "missing" for r in labels}

    def group(rows: list[Label]) -> JsonObject:
        counts = Counter(outcomes[r["test_id"]] for r in rows)
        return metrics(Confusion(counts["TP"], counts["FP"], counts["TN"], counts["FN"]))

    return {
        "overall": group(labels),
        "outcomes": dict(outcomes),
        "categories": {
            k: group([r for r in labels if r["category"] == k]) for k in sorted({r["category"] for r in labels})
        },
    }


def audit(root: Path) -> dict[str, JsonObject]:
    source = json.loads((root / "benchmark_results.json").read_text())
    cutoff = datetime.fromisoformat(source["benchmark"]["generated_at"]).timestamp()
    labels: list[Label] = source["cases"]
    predictions: list[Verdict] = json.loads((root / "predictions.json").read_text())
    scored_ids = {r["test_id"] for r in labels}
    planned = scored_ids.union(source["sample"]["skipped_ids"])
    if len(planned) != source["sample"]["size"]:
        raise ValueError("Sample size disagrees with the evidence")
    items = [inspect_run(p.parent, cutoff) for p in sorted((root / "runs").glob("*/run.json"))]
    rows = [r for r, _, _ in items]
    by_id = {r.test_id: r for r in rows}
    if len(by_id) != len(rows) or set(by_id) - planned:
        raise ValueError("Duplicate or out-of-sample archived run")
    events = [e for _, es, _ in items for e in es]
    turns = [t for _, _, ts in items for t in ts]
    before = [t for t in turns if isinstance(t["ended"], (int, float)) and t["ended"] <= cutoff]
    issues = sum(r.problems for r in rows)
    scores = scored(labels, predictions)
    outcomes = scores["outcomes"]
    if not isinstance(outcomes, dict):
        raise TypeError("Expected case outcomes")
    cases: list[JsonObject] = []
    for name in sorted(planned):
        row = by_id.get(name)
        entry: JsonObject = asdict(row) if row else {"test_id": name, "status": "no_archive"}
        entry["outcome"] = outcomes.get(name, "unscored")
        entry["originally_scored"] = name in scored_ids
        entry["integrity"] = (
            "cited_key" if row and row.cited_key else "key_present" if row and row.key_file else "unverified"
        )
        cases.append(entry)
    return {
        "integrity_audit": {
            "planned": len(planned),
            "originally_scored": len(scored_ids),
            "coverage": asdict(rate(len(scored_ids), len(planned))),
            "archived": len(rows),
            "statuses": dict(Counter(r.status for r in rows)),
            "at_cutoff": dict(Counter(r.cutoff_status for r in rows)),
            "citations": sum(r.cited_key for r in rows),
            "key_files": sum(r.key_file for r in rows),
            "flagged": sum(r.cited_key or r.key_file for r in rows),
            "source_mentions": sum(r.java_reference for r in rows),
            "scored_source_mentions": sum(r.java_reference and r.test_id in scored_ids for r in rows),
            "independent_performance": "unverified",
            "cases": list[Json](cases),
        },
        "metrics": scores,
        "tool_reliability": {
            "elapsed_seconds": latency([v for e in events if isinstance(v := e["duration"], float)]),
            "problem_seconds": latency(
                [v for e in events if e["status"] == "problem" and isinstance(v := e["duration"], float)]
            ),
            "nodes": len(events),
            "problems": issues,
            "problem_rate": asdict(rate(issues, len(events))),
            "affected": sum(r.problems > 0 for r in rows),
            "affected_done": sum(r.problems > 0 and r.status == "done" for r in rows),
            "categories": dict(Counter(str(e["category"]) for e in events)),
            "events": list[Json](events),
        },
        "skill_audit": {
            "verified_repeated_output_bytes": sum(r.repeated_skill_bytes for r in rows),
            "reads": sum(r.explicit_reads for r in rows),
            "already_supplied": sum(r.already_supplied for r in rows),
            "without_reads": sum(not r.explicit_reads for r in rows),
            "preloaded_per_run": list[Json](sorted({r.preloaded for r in rows})),
        },
        "context_profile": {
            "system_bytes": list[Json](sorted({r.system_bytes for r in rows})),
            "turns": list[Json](turns),
            "cutoff": source["benchmark"]["generated_at"],
            "cached_tokens": None,
            "ended_run_seconds": sum(
                r.seconds for r in rows if r.seconds is not None and r.cutoff_status in ("failed", "done")
            ),
            **{
                k: sum(int(str(t[k])) for t in before if t[k] is not None)
                for k in ("prompt", "output", "estimated_chunks")
            },
        },
    }
