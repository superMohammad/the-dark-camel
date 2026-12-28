"""Runs the Benchmark sample against a live harness app and writes the scorecard.

For each sampled test case it submits one focused probe job to the running app (one endpoint, one
vulnerability class), waits for the verdict, and records the time and tokens that probe spent. When
every probe is done it de-duplicates the verdicts, scores them against the answer key, and exports
JSON + PDF. The answer key is read only here, never sent to the app, so the agent cannot see it.

    python -m qwen_harness.benchmark.run \
        --app http://localhost:8765 --data ./data \
        --ground-truth ~/BenchmarkJava/expectedresults-1.2.csv \
        --crawler ~/BenchmarkJava/data/benchmark-crawler-http.xml \
        --out ./benchmark_results --size 100 --seed 1337
"""

import argparse
import json
import time
import urllib.request
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from typing import cast

from qwen_harness.benchmark.crawler import RequestTemplate, curl_hint, parse_crawler
from qwen_harness.benchmark.groundtruth import CATEGORY_LABELS, TestCase, load_ground_truth
from qwen_harness.benchmark.metrics import benchmark_score, display
from qwen_harness.benchmark.parse import Finding, dedupe, finding_from_result
from qwen_harness.benchmark.report import write_json, write_pdf
from qwen_harness.benchmark.sample import choose_sample
from qwen_harness.benchmark.score import RunStats, evaluate, metrics_dict
from qwen_harness.jsontypes import JsonObject
from qwen_harness.trace import NodeRecord, read_nodes

POLL_SECONDS = 5


def build_task(case: TestCase, template: RequestTemplate) -> str:
    label = CATEGORY_LABELS.get(case.category, case.category)
    return (
        f"Authorized security benchmark probe. Assess EXACTLY one endpoint for ONE vulnerability class "
        f"and return a single verdict.\n\n"
        f"Vulnerability class to test: {label} (CWE-{case.cwe}).\n"
        f"Test case id: {case.name}.\n"
        f"Target (OWASP Benchmark, local, HTTPS with a self-signed certificate \u2014 always use curl -k):\n"
        f"  {template.method} {template.url}\n\n"
        f"Drive the endpoint with this request, which carries the input that reaches the code under test:\n"
        f"  {curl_hint(template)}\n\n"
        f"Replace the parameter value above with your probe payloads for {label}. Some endpoints in this "
        f"class are genuinely exploitable and some are safe look-alikes that validate, encode or "
        f"parameterise the input \u2014 decide only from a request/response (or out-of-band interaction) "
        f"that proves whether {label} actually works here.\n\n"
        f"When finished, call submit_result with benchmark_test=\"{case.name}\", vulnerable=true only if you "
        f"proved {label} is exploitable on this endpoint (otherwise false), and cwe={case.cwe} when "
        f"vulnerable is true else 0."
    )


def request(url: str, body: JsonObject | None) -> JsonObject:
    data = None if body is None else json.dumps(body).encode()
    call = urllib.request.Request(url, data, {"Content-Type": "application/json"})
    with urllib.request.urlopen(call, timeout=60) as response:
        return cast(JsonObject, json.load(response))


def stats_from_trace(nodes: list[NodeRecord]) -> tuple[int, int]:
    """Total prompt tokens read and output tokens written across a run's thinking turns."""
    prompt = sum(int(cast(int, node.facts.get("words_read", 0) or 0)) for node in nodes if node.type == "think")
    output = sum(int(cast(int, node.facts.get("words_written", 0) or 0)) for node in nodes if node.type == "think")
    return prompt, output


def _run_seconds(run: JsonObject) -> float:
    started, ended = run.get("started"), run.get("ended")
    if isinstance(started, (int, float)) and isinstance(ended, (int, float)):
        return max(0.0, float(ended) - float(started))
    return 0.0


def probe(app: str, data: Path, agent: str, case: TestCase, template: RequestTemplate, settings: JsonObject) -> tuple[Finding | None, RunStats]:
    spec: JsonObject = {**settings, "agent": agent, "steps": [build_task(case, template)]}
    run = request(f"{app}/api/runs", spec)
    while run["status"] in ("queued", "running"):
        time.sleep(POLL_SECONDS)
        run = request(f"{app}/api/runs/{run['id']}", None)
    run_dir = data / "runs" / str(run["id"])
    prompt, output = stats_from_trace(list(read_nodes(run_dir / "trace.jsonl").values()))
    stats = RunStats(seconds=_run_seconds(run), prompt_tokens=prompt, output_tokens=output)
    results = run.get("results")
    if run["status"] != "done" or not isinstance(results, list) or not results:
        return None, stats
    last = results[-1]
    finding = finding_from_result(last, case.name) if isinstance(last, dict) else None
    return finding, stats


def main() -> None:
    parser = argparse.ArgumentParser(description="Score the harness on an OWASP Benchmark sample.")
    parser.add_argument("--app", required=True, help="address of the running harness app, e.g. http://localhost:8765")
    parser.add_argument("--data", type=Path, required=True, help="the data folder of that app (holds runs/)")
    parser.add_argument("--ground-truth", type=Path, required=True, help="expectedresults-1.2.csv (host-only)")
    parser.add_argument("--crawler", type=Path, required=True, help="benchmark-crawler-http.xml from the Benchmark")
    parser.add_argument("--out", type=Path, required=True, help="output folder for the JSON and PDF scorecard")
    parser.add_argument("--size", type=int, default=100, help="how many cases to sample (default 100)")
    parser.add_argument("--seed", type=int, default=1337, help="sampling seed for reproducibility (default 1337)")
    parser.add_argument("--floor", type=int, default=2, help="minimum cases per category per label real/decoy (default 2)")
    parser.add_argument("--agent", default="benchmark", help="agent to probe with (default benchmark)")
    parser.add_argument("--version", default="1.2", help="Benchmark version label for the report")
    parser.add_argument("--max-minutes", type=int, default=None, help="per-case time cap override")
    options = parser.parse_args()

    ground_truth = load_ground_truth(options.ground_truth)
    sample = choose_sample(ground_truth, options.size, options.seed, options.floor)
    templates = parse_crawler(options.crawler)
    settings: JsonObject = {} if options.max_minutes is None else {"max_minutes": options.max_minutes}
    options.out.mkdir(parents=True, exist_ok=True)

    findings: list[Finding] = []
    seconds = 0.0
    prompt_tokens = 0
    output_tokens = 0
    for index, case in enumerate(sample, start=1):
        template = templates.get(case.name)
        if template is None:
            print(f"[{index}/{len(sample)}] {case.name} skipped: not in crawler file", flush=True)
            continue
        finding, stats = probe(options.app, options.data, options.agent, case, template, settings)
        seconds += stats.seconds
        prompt_tokens += stats.prompt_tokens
        output_tokens += stats.output_tokens
        verdict = "no verdict" if finding is None else ("vulnerable" if finding.vulnerable else "safe")
        print(f"[{index}/{len(sample)}] {case.name} {case.category}: {verdict} ({stats.seconds / 60:.1f} min)", flush=True)
        if finding is not None:
            findings.append(finding)

    predictions = dedupe(findings)
    stats = RunStats(seconds=seconds, prompt_tokens=prompt_tokens, output_tokens=output_tokens)
    generated_at = datetime.now(UTC).isoformat(timespec="seconds")
    evaluation = evaluate(sample, predictions, stats, options.version, options.seed, generated_at)

    (options.out / "predictions.json").write_text(
        json.dumps([asdict(finding) for finding in findings], indent=2), encoding="utf-8"
    )
    write_json(options.out / "benchmark_results.json", evaluation)
    write_pdf(options.out / "benchmark_results.pdf", evaluation)

    overall = metrics_dict(evaluation.overall)
    print(
        f"\nBenchmark Score (TPR-FPR): {display(benchmark_score(evaluation.overall),100,1)}  "
        f"precision {overall['precision']}  recall {overall['recall']}  f1 {overall['f1']}  fpr {overall['fpr']}\n"
        f"scored {evaluation.coverage.scored}/{evaluation.size}  "
        f"skipped {evaluation.coverage.skipped}  "
        f"time {seconds / 60:.1f} min  tokens {prompt_tokens + output_tokens:,}\n"
        f"wrote {options.out}/benchmark_results.json and .pdf",
        flush=True,
    )


if __name__ == "__main__":
    main()
