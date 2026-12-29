import argparse
import json
from pathlib import Path

from qwen_harness.measurement.audit import audit, scored
from qwen_harness.measurement.evidence import duplicates, freeze, grade, model_identity, readiness, verified_bytes
from qwen_harness.measurement.judge import capture, evaluate
from qwen_harness.measurement.profile import workload
from qwen_harness.measurement.report import doctor, export, verify
from qwen_harness.measurement.resources import monitor
from qwen_harness.measurement.telemetry import summarize


def main() -> None:
    sections = {
        "audit": "integrity_audit",
        "tools": "tool_reliability",
        "skills": "skill_audit",
        "context": "context_profile",
        "score": "metrics",
    }
    parser = argparse.ArgumentParser(description="Offline evidence analysis. Never executes archived content.")
    parser.add_argument(
        "command",
        choices=[
            *sections,
            "doctor",
            "report",
            "verify",
            "events",
            "profile",
            "monitor",
            "storage",
            "freeze",
            "grade",
            "capture",
            "judge",
        ],
    )
    parser.add_argument("--source", type=Path, default=Path("benchmark_results"))
    parser.add_argument("--out", type=Path)
    parser.add_argument("--labels", type=Path)
    parser.add_argument("--predictions", "--evidence", type=Path)
    parser.add_argument("--mode", choices=["code", "llm", "both"])
    parser.add_argument("--judge-model", help="Installed local Ollama tag for llm or both")
    parser.add_argument("--run", type=Path, help="Completed run.json for capture")
    parser.add_argument("--artifact", type=Path, help="Explicit UTF-8 evidence file to include in capture")
    parser.add_argument("--test-id")
    parser.add_argument("--seconds", type=int)
    parser.add_argument("--control", type=Path)
    parser.add_argument("--receipt", type=Path)
    parser.add_argument("--held-hash")
    parser.add_argument("--data", type=Path, default=Path("data"))
    args = parser.parse_args()
    if args.artifact and args.command != "capture":
        parser.error("--artifact is only valid for capture. Freeze it before grading.")
    if args.command in ("report", "verify") and args.out is None:
        args.out = Path("experiments/pilot")
    if args.command == "capture":
        if not all((args.run, args.test_id, args.predictions, args.receipt)):
            parser.error("capture needs --run --test-id --evidence --receipt")
        if args.receipt.exists() or args.receipt.resolve() == args.predictions.resolve():
            parser.error("Choose a separate new receipt path")
        capture(args.run, args.test_id, args.artifact, args.predictions)
        print(freeze(args.predictions, args.receipt))
        return
    if args.command == "judge":
        if not all((args.mode, args.predictions, args.labels, args.receipt, args.held_hash)) or args.out is None:
            parser.error("judge needs --mode --evidence --labels --receipt --held-hash --out")
        if args.out.exists():
            parser.error("Choose a new output JSON file")
        args.out.parent.mkdir(parents=True, exist_ok=True)
        evidence = verified_bytes(args.predictions, args.receipt, args.held_hash)
        verdict = evaluate(evidence, args.labels.read_bytes(), args.mode, args.judge_model)
        verdict["receipt_sha256"] = args.held_hash
        with args.out.open("x", encoding="utf-8") as sink:
            json.dump(verdict, sink, indent=2, ensure_ascii=False, allow_nan=False)
        print(args.out)
        for name in ("code", "llm"):
            score = verdict.get(name)
            if isinstance(score, dict) and score.get("graded") != score.get("planned"):
                raise SystemExit("Incomplete grades. Inspect missing, invalid or error cases in the output.")
        return
    if args.command == "freeze":
        if not args.predictions or not args.receipt:
            parser.error("freeze needs --predictions and --receipt")
        print(freeze(args.predictions, args.receipt))
        return
    if args.command == "grade":
        if not all((args.predictions, args.labels, args.receipt, args.held_hash)):
            parser.error("grade needs --predictions --labels --receipt --held-hash")
        print(json.dumps(grade(args.predictions, args.labels, args.receipt, args.held_hash), indent=2))
        return
    if args.labels or args.predictions:
        if args.command != "score" or not (args.labels and args.predictions):
            parser.error("Use score with both --labels and --predictions")
        result = scored(json.loads(args.labels.read_text()), json.loads(args.predictions.read_text()))
    elif args.command == "monitor":
        if args.seconds is None or args.out is None:
            parser.error("monitor requires --seconds and a new --out file")
        monitor(args.out, args.seconds)
        return
    elif args.command == "profile":
        result = workload()
    elif args.command == "events":
        result = summarize(args.source)
    elif args.command == "doctor":
        result = {**doctor(), "storage": readiness(args.data), "model": model_identity()}
    elif args.command == "storage":
        result = duplicates(args.source, args.data)
    elif args.command == "report":
        export(args.source, args.out, args.control)
        print(args.out)
        return
    elif args.command == "verify":
        verify(args.source, args.out, args.control)
        print("Verification complete.")
        return
    else:
        result = audit(args.source)[sections[args.command]]
    print(json.dumps(result, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
