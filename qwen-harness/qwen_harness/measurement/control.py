"""Summarize isolated local memory controls, keeping host samples separate from model counters."""

import json
from itertools import pairwise
from pathlib import Path
from statistics import mean

from matplotlib.figure import Figure

from qwen_harness.jsontypes import JsonObject
from qwen_harness.measurement.audit import digest, latency
from qwen_harness.measurement.telemetry import summarize
from qwen_harness.trace import read_nodes


def control(folder: Path, out: Path) -> JsonObject:
    result = json.loads((folder / "result.json").read_text())
    run = folder / "runs" / result["run"]
    if run.resolve().parent != (folder / "runs").resolve():
        raise ValueError("Unexpected control run identifier")
    metadata = json.loads((run / "run.json").read_text())
    log = run / "measurements.jsonl"
    resources = folder / "resources.jsonl"
    records = [json.loads(line) for line in log.read_text().splitlines()]
    responses = [r for r in records if r["event"] == "response"]
    pairs = [r for r in responses if r["uncached"] is not None]
    total = sum(r["prompt_eval_count"] for r in pairs)
    cached = sum(r["prompt_eval_cached_count"] for r in pairs)
    host = [json.loads(line) for line in resources.read_text().splitlines()]
    samples = [(r["utc_seconds"], r["gpu"][0]) for r in host if r["gpu"]]
    watts = [(ts, g["power.draw"]) for ts, g in samples if g["power.draw"] is not None]
    vram = [g["memory.used"] for _, g in samples if g["memory.used"] is not None]
    energy = sum((b - a) * (p + q) / 7200 for (a, p), (b, q) in pairwise(watts) if 0 < b - a < 3)
    nodes = read_nodes(run / "trace.jsonl")
    trims = [
        n for n in nodes.values() if n.type == "trim" and n.ended is not None and n.title == "Compacted its memory"
    ]
    latencies = [n.ended - n.started for n in trims if n.ended is not None]
    cutpoints = [i for i, r in enumerate(responses, 1) if any(n.started <= r["time"] <= (n.ended or 0) for n in trims)]
    correct = [
        i < len(metadata["results"])
        and metadata["results"][i].get("answer") == f"SUM={i + 22}" + (" maple" if i == 19 else "")
        for i in range(20)
    ]
    if correct != result["matches"] or sum(correct) != result["correct"]:
        raise ValueError("Control answers disagree with stored score")
    summary: JsonObject = {
        "scope": "Arithmetic and instruction retention only. Whole-device readings include other processes.",
        "result": result,
        "settings": {
            k: v
            for k, v in metadata["spec"].items()
            if k in ("model", "thinking", "context_window", "max_output_tokens", "compact_at_percent")
        },
        "input_hashes": {
            str(p.relative_to(folder)): digest(p)
            for p in (
                run / "run.json",
                log,
                resources,
                run / "trace.jsonl",
                folder / "result.json",
                folder / "agents/control.md",
                folder / "skills/format_rule.md",
            )
        },
        "telemetry": summarize(log),
        "responses": len(responses),
        "cache_observations": len(pairs),
        "cached_fraction": cached / total if total else None,
        "compaction_seconds": latency(latencies),
        "compaction_response_indices": list(cutpoints),
        "compaction_problems": sum(n.status != "ok" for n in trims),
        "host_peak_ram_kib": max((r["ram_used_kib"] for r in host), default=None),
        "device0_peak_mib": max(vram, default=None),
        "device0_mean_w": mean(p for _, p in watts) if watts else None,
        "device0_sampled_wh": energy if len(watts) > 1 else None,
    }
    fig = Figure(figsize=(10, 12), layout="constrained")
    axes = fig.subplots(5, 1)
    fig.suptitle(
        f"Arithmetic control   /   {sum(correct)} of 20 exact answers   /   {len(trims)} compactions", fontsize=16
    )
    for ax, fields, title in zip(
        axes[:2],
        [("prompt_eval_count", "prompt_eval_cached_count"), ("prompt_eval_duration", "eval_duration")],
        ["Tokens per response", "Provider time in seconds"],
        strict=True,
    ):
        for field, color in zip(fields, ["#0c6554", "#cd6521"], strict=True):
            ax.plot(
                range(1, len(responses) + 1),
                [
                    r[field] / (1e9 if field.endswith("duration") else 1) if r[field] is not None else None
                    for r in responses
                ],
                color=color,
                label=field,
            )
        for x in cutpoints:
            ax.axvline(x, color="#748996", ls=":", alpha=0.75)
        ax.set_title(title + "   /   dotted lines mark compaction")
        ax.legend(loc="upper left", fontsize=8)
    for ax, field, title in zip(
        axes[2:4], ["memory.used", "power.draw"], ["GPU 0 memory in MiB", "GPU 0 power in watts"], strict=True
    ):
        if samples:
            ax.plot([t - host[0]["utc_seconds"] for t, _ in samples], [g[field] for _, g in samples], color="#133e5a")
        else:
            ax.text(0.5, 0.5, "No device readings", ha="center")
        ax.set_title(title + "   /   elapsed seconds, whole device")
    axes[4].plot(
        [r["utc_seconds"] - host[0]["utc_seconds"] for r in host],
        [r["ram_used_kib"] / 1048576 for r in host],
        color="#19796a",
    )
    axes[4].set_title("RAM used in GiB   /   elapsed seconds, whole host")
    fig.savefig(out / "control.png", dpi=140)
    return summary
