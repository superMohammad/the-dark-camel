import csv
import json
import platform
import shutil
import sys
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import cast

from matplotlib.backends.backend_pdf import PdfPages
from matplotlib.figure import Figure
from matplotlib.image import imread

from qwen_harness.jsontypes import JsonObject
from qwen_harness.measurement.audit import audit, digest
from qwen_harness.measurement.control import control
from qwen_harness.measurement.dashboard import dashboard
from qwen_harness.measurement.evidence import provenance
from qwen_harness.measurement.profile import workload


def doctor() -> JsonObject:
    return {
        "platform": platform.platform(),
        "python": platform.python_version(),
        "python_supported": sys.version_info >= (3, 12),
        "free_bytes": shutil.disk_usage(".").free,
        "programs": {name: shutil.which(name) for name in ("uv", "bwrap", "ollama", "nvidia-smi")},
        "gpu_device_visible": Path("/dev/nvidia0").exists(),
        "model_readiness": "not tested",
    }


def save(path: Path, data: JsonObject) -> None:
    path.write_text(json.dumps(data, indent=2, sort_keys=True, allow_nan=False) + "\n", encoding="utf-8")


def quantity(value: object) -> str:
    return f"{value:,.2f}" if isinstance(value, (int, float)) else "N/A"


def pdf(path: Path, parts: dict[str, JsonObject]) -> None:
    a, t, s, c = (parts[k] for k in ("integrity_audit", "tool_reliability", "skill_audit", "context_profile"))
    overall = cast(JsonObject, parts["metrics"]["overall"])
    matrix = cast(JsonObject, overall["matrix"])
    pages = [
        (
            "Experimental integrity",
            [
                ("Original sample", f"{a['originally_scored']} scored out of {a['planned']} planned cases"),
                ("Evidence", f"{a['archived']} run folders in the archive"),
                ("Answer key", f"{a['citations']} submissions cite it. {a['key_files']} workspaces contain it."),
                ("Distinct flags", f"{a['flagged']} cases with a citation or a saved reference file"),
                ("Source mentions", f"{a['scored_source_mentions']} scored submissions mention Java files"),
                ("Recorded labels", "   /   ".join(f"{k.upper()}  {v}" for k, v in matrix.items())),
                ("Interpretation", "These counts describe the pilot. Independent accuracy is unknown."),
            ],
            ["Scored", "Archived", "Flagged"],
            [a["originally_scored"], a["archived"], a["flagged"]],
        ),
        (
            "Tool and skill evidence",
            [
                ("Tool history", f"{t['nodes']} recorded nodes, including {t['problems']} problems"),
                ("Job outcomes", f"{t['affected_done']} of {t['affected']} affected jobs reached completion"),
                ("Scope", "The archive can omit skipped calls. A problem can precede success."),
                (
                    "Skill access",
                    f"{s['reads']} successful reads, {s['already_supplied']} already in the system message",
                ),
                ("No explicit read", f"{s['without_reads']} archived runs"),
                ("Interpretation", "Delivery alone cannot show that a model followed instructions."),
                ("Population", "This page covers all archived jobs, including late completions."),
            ],
            ["Tool nodes", "Problems"],
            [t["nodes"], t["problems"]],
        ),
        (
            "Context and timing",
            [
                ("Report cutoff", str(c["cutoff"])),
                ("System text", f"Saved system messages in bytes   {c['system_bytes']}"),
                ("Prompt count", f"{c['prompt']:,} reported tokens"),
                ("Output count", f"{c['output']:,} reported tokens"),
                ("Partial responses", f"{c['estimated_chunks']:,} chunks excluded from measured output"),
                ("Timing", f"{c['ended_run_seconds']:.1f} seconds across finished and failed jobs at cutoff"),
                ("Cache reuse", "Unavailable. Repeated text alone cannot establish wasted compute."),
            ],
            ["Measured output", "Estimated chunks"],
            [c["output"], c["estimated_chunks"]],
        ),
    ]
    rates = [
        (key, cast(JsonObject, overall[key]))
        for key in ("precision", "recall", "specificity", "accuracy", "fpr", "fnr")
    ]

    def display(row: JsonObject) -> str:
        if row["value"] is None:
            return "N/A"
        return (
            f"{row['numerator']} / {row['denominator']}      {row['value']:.1%}      "
            f"Wilson 95% interval   {row['lower95']:.1%} to {row['upper95']:.1%}"
        )

    pages.append(
        (
            "Descriptive rates",
            [(name.upper(), display(r)) for name, r in rates]
            + [("Limitations", "Intervals cannot account for exposed answers or missing cases.")],
            ["Predicted positive", "Predicted negative"],
            [int(str(matrix["tp"])) + int(str(matrix["fp"])), int(str(matrix["tn"])) + int(str(matrix["fn"]))],
        )
    )
    if "control" in parts:
        info = parts["control"]
        res = cast(JsonObject, info["result"])
        trim = cast(JsonObject, info["compaction_seconds"])
        conf = cast(JsonObject, info["settings"])
        cache = info["cached_fraction"]
        pages.append(
            (
                "Live arithmetic control",
                [
                    ("Exact answers", f"{res['correct']} of 20 planned steps, including a delayed word recall test"),
                    (
                        "Configuration",
                        f"{conf['context_window']} tokens, thinking {conf['thinking']}, isolated test agent",
                    ),
                    ("Elapsed", f"{res['seconds']:.1f} seconds including model load"),
                    (
                        "Cached prompts",
                        f"{cache:.1%} of recorded prompt tokens" if cache is not None else "Unavailable",
                    ),
                    ("Compaction", f"{trim['count']} summaries over {quantity(trim['total'])} seconds"),
                    (
                        "Whole device",
                        f"Peak {info['device0_peak_mib']} MiB. Sampled energy {quantity(info['device0_sampled_wh'])} Wh.",
                    ),
                    ("Scope", "A single engineering control cannot establish independent accuracy."),
                ],
                ["Run seconds", "Compaction seconds"],
                [res["seconds"], trim["total"] or 0],
            )
        )
    with PdfPages(path) as out:
        for i, (title, rows, labels, values) in enumerate(pages, 1):
            fig = Figure(figsize=(8.27, 11.69), facecolor="#f7f9fb")
            fig.text(
                0.08,
                0.93,
                f"QWEN    /    PILOT AUDIT                                      {i:02}    /    {len(pages) + int('control' in parts):02}",
                size=11,
                color="#126659",
            )
            fig.text(0.08, 0.855, title, size=24, weight="bold", color="#133045")
            fig.text(
                0.08,
                0.81,
                "Isolated live test    |    Separate from pilot"
                if title == "Live arithmetic control"
                else "Historical evidence    |    Independent performance unverified",
                size=12,
                color="#963a12",
            )
            for j, (heading, line) in enumerate(rows):
                fig.text(0.08, 0.74 - 0.075 * j, heading, size=11, weight="bold", color="#126659")
                fig.text(0.08, 0.715 - 0.075 * j, line, size=10.5, color="#133045")
            ax = fig.add_axes((0.28, 0.09, 0.59, 0.14))
            bars = ax.barh(labels, [float(str(v)) for v in values], color="#19796a")
            ax.bar_label(bars, padding=4)
            ax.set_xlim(0, max(1.0, ax.get_xlim()[1]) * 1.24)
            ax.set_xticks([])
            ax.spines[:].set_visible(False)
            ax.set_facecolor("#f7f9fb")
            out.savefig(fig)
        if "control" in parts:
            chart = Figure(figsize=(8.27, 11.69))
            chart.text(0.07, 0.925, "Control measurements", size=21, weight="bold", color="#133045")
            area = chart.add_axes((0.055, 0.13, 0.89, 0.76))
            area.imshow(imread(path.parent / "control.png"))
            area.axis("off")
            chart.text(
                0.07,
                0.085,
                "Whole-device readings include other applications. Each vertical line marks a summary.",
                size=10,
            )
            out.savefig(chart)


def export(root: Path, out: Path, control_folder: Path | None) -> None:
    """Build independently in a new directory so a failed export can be repeated safely."""
    if out.exists():
        raise FileExistsError(f"Choose a new experiment directory. Already exists: {out}")
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out.parent, prefix=".audit-") as temp:
        stage = Path(temp) / "report"
        stage.mkdir()
        build(root, stage, control_folder)
        verify(root, stage, control_folder)
        stage.rename(out)


def build(root: Path, stage: Path, control_folder: Path | None) -> None:
    parts = audit(root)
    if control_folder is not None:
        parts["control"] = control(control_folder, stage)
    save(stage / "provenance.json", provenance())
    for name, data in parts.items():
        save(stage / f"{name}.json", data)
    save(stage / "environment.json", doctor())
    profile = workload()
    save(stage / "synthetic_profile.json", profile)
    (stage / "dashboard.html").write_text(dashboard(parts, profile), encoding="utf-8")
    rows = cast(list[JsonObject], parts["integrity_audit"]["cases"])
    for name, section, field in (("tool_events", "tool_reliability", "events"), ("turns", "context_profile", "turns")):
        with (stage / f"{name}.jsonl").open("w", encoding="utf-8") as stream:
            for item in cast(list[JsonObject], parts[section][field]):
                stream.write(json.dumps(item, allow_nan=False) + "\n")
    with (stage / "case_results.csv").open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=sorted(set().union(*(row.keys() for row in rows))))
        writer.writeheader()
        writer.writerows(rows)
    pdf(stage / "evaluation_report.pdf", parts)
    files = [
        root / "benchmark_results.json",
        root / "predictions.json",
        *(
            f
            for p in (root / "runs").iterdir()
            if p.is_dir()
            for f in (p / "run.json", p / "state.db", p / "trace.jsonl", *p.rglob("expectedresults*.csv"))
        ),
    ]
    save(
        stage / "manifest.json",
        {
            "version": 2,
            "created": datetime.now(UTC).isoformat(),
            "inputs": {str(f.relative_to(root)): digest(f) for f in sorted(files)},
            "outputs": {p.name: digest(p) for p in stage.iterdir()},
        },
    )


def verify(root: Path, out: Path, control_folder: Path | None) -> None:
    manifest = json.loads((out / "manifest.json").read_text())
    for key, base in (("inputs", root), ("outputs", out)):
        if not manifest[key]:
            raise ValueError(f"Empty {key} in manifest")
        for name, expected in manifest[key].items():
            path = (base / name).resolve()
            if not path.is_relative_to(base.resolve()) or digest(path) != expected:
                raise ValueError(f"Evidence mismatch for {name}")
    if manifest["version"] == 1:
        print("Legacy hashes match. Version 1 has no comparable version 2 audit fields.")
        return
    if manifest["version"] != 2:
        raise ValueError("Unknown measurement version")
    if set(manifest["outputs"]) != {p.name for p in out.iterdir() if p.name != "manifest.json"}:
        raise ValueError("Report directory differs from manifest")
    if "control.json" in manifest["outputs"]:
        if control_folder is None:
            raise ValueError("Verification needs --control pointing to the original control directory")
        with tempfile.TemporaryDirectory() as tmp:
            if control(control_folder, Path(tmp)) != json.loads((out / "control.json").read_text()):
                raise ValueError("Live test evidence differs from control summary")
    for section, data in audit(root).items():
        if json.loads((out / f"{section}.json").read_text()) != data:
            raise ValueError(f"Reconstructed {section} differs from report")
