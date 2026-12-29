"""Exports an evaluation as JSON and as a PDF scorecard.

The JSON is the machine-readable record; the PDF is a readable scorecard with the headline score,
a per-CWE table and chart, and the coverage, time and token cost. Both are pure outputs of an
Evaluation and never touch the answer key beyond what the evaluation already contains.
"""

import json
from pathlib import Path
from typing import Any

import matplotlib

from qwen_harness.benchmark.metrics import benchmark_score, display, f1, false_positive_rate, precision, recall
from qwen_harness.benchmark.score import CategoryScore, Evaluation, metrics_dict
from qwen_harness.jsontypes import JsonObject

matplotlib.use("Agg")

import matplotlib.pyplot as plt
from matplotlib.backends.backend_pdf import PdfPages
from matplotlib.transforms import Bbox


def _category_case_count(score: CategoryScore) -> int:
    confusion = score.confusion
    return confusion.tp + confusion.fp + confusion.tn + confusion.fn


def to_dict(evaluation: Evaluation) -> JsonObject:
    return {
        "benchmark": {
            "name": "OWASP Benchmark Java",
            "version": evaluation.benchmark_version,
            "generated_at": evaluation.generated_at,
        },
        "sample": {
            "size": evaluation.size,
            "seed": evaluation.seed,
            "scored": evaluation.coverage.scored,
            "skipped": evaluation.coverage.skipped,
            "skipped_ids": list(evaluation.coverage.skipped_ids),
        },
        "overall": metrics_dict(evaluation.overall),
        "per_cwe": [
            {
                "category": score.category,
                "label": score.label,
                "cwe": score.cwe,
                "cases": _category_case_count(score),
                **metrics_dict(score.confusion),
            }
            for score in evaluation.per_category
        ],
        "execution": {
            "seconds": round(evaluation.stats.seconds, 1),
            "minutes": round(evaluation.stats.seconds / 60, 2),
        },
        "tokens": {
            "prompt": evaluation.stats.prompt_tokens,
            "output": evaluation.stats.output_tokens,
            "total": evaluation.stats.prompt_tokens + evaluation.stats.output_tokens,
        },
        "cases": [
            {
                "test_id": outcome.test_id,
                "category": outcome.category,
                "cwe": outcome.cwe,
                "is_real": outcome.is_real,
                "predicted_vulnerable": outcome.predicted_vulnerable,
                "outcome": outcome.outcome,
            }
            for outcome in evaluation.outcomes
        ],
    }


def write_json(path: Path, evaluation: Evaluation) -> None:
    path.write_text(json.dumps(to_dict(evaluation), indent=2), encoding="utf-8")


def _summary_page(pdf: Any, evaluation: Evaluation) -> None:
    overall = evaluation.overall
    figure, axis = plt.subplots(figsize=(8.27, 11.69))  # A4 portrait
    axis.axis("off")
    lines = [
        ("OWASP Benchmark Java", 0.96, 20, "bold"),
        (f"version {evaluation.benchmark_version}  ·  generated {evaluation.generated_at}", 0.925, 11, "normal"),
        (f"Sample: {evaluation.size} cases (seed {evaluation.seed}) spread across CWE type and real/decoy", 0.90, 11, "normal"),
        (f"Benchmark Score (TPR \u2212 FPR): {display(benchmark_score(overall),100,1)}", 0.83, 26, "bold"),
    ]
    for text, y, size, weight in lines:
        axis.text(0.5, y, text, ha="center", va="top", fontsize=size, fontweight=weight, transform=axis.transAxes)
    rows = [
        ["True positives (real bug caught)", str(overall.tp)],
        ["False positives (false alarm on decoy)", str(overall.fp)],
        ["True negatives (decoy passed)", str(overall.tn)],
        ["False negatives (real bug missed)", str(overall.fn)],
        ["Precision", f"{display(precision(overall),1,4)}"],
        ["Recall / TPR", f"{display(recall(overall),1,4)}"],
        ["F1-score", f"{display(f1(overall),1,4)}"],
        ["False positive rate (FPR)", f"{display(false_positive_rate(overall),1,4)}"],
    ]
    table = axis.table(cellText=rows, colLabels=["Metric", "Value"], loc="center", cellLoc="left", bbox=Bbox.from_bounds(0.12, 0.30, 0.76, 0.42))
    table.auto_set_font_size(False)
    table.set_fontsize(12)
    table.scale(1, 1.6)
    footer = (
        f"Coverage: {evaluation.coverage.scored} scored, {evaluation.coverage.skipped} skipped "
        f"(no verdict)  ·  Time: {evaluation.stats.seconds / 60:.1f} min  ·  "
        f"Tokens: {evaluation.stats.prompt_tokens + evaluation.stats.output_tokens:,} total"
    )
    axis.text(0.5, 0.06, footer, ha="center", fontsize=9, color="#555555", transform=axis.transAxes)
    pdf.savefig(figure)
    plt.close(figure)


def _per_cwe_page(pdf: Any, evaluation: Evaluation) -> None:
    scores = evaluation.per_category
    figure, (table_axis, chart_axis) = plt.subplots(2, 1, figsize=(8.27, 11.69), gridspec_kw={"height_ratios": [3, 2]})
    table_axis.axis("off")
    table_axis.set_title("Per-CWE performance", fontsize=15, fontweight="bold", pad=16)
    header = ["Category", "CWE", "n", "TP", "FP", "TN", "FN", "Recall", "FPR", "Score"]
    rows = [
        [
            score.label,
            str(score.cwe),
            str(_category_case_count(score)),
            str(score.confusion.tp),
            str(score.confusion.fp),
            str(score.confusion.tn),
            str(score.confusion.fn),
            f"{display(recall(score.confusion),1,2)}",
            f"{display(false_positive_rate(score.confusion),1,2)}",
            f"{display(benchmark_score(score.confusion),100,0)}",
        ]
        for score in scores
    ]
    if rows:
        table = table_axis.table(cellText=rows, colLabels=header, loc="center", cellLoc="center")
        table.auto_set_font_size(False)
        table.set_fontsize(9)
        table.scale(1, 1.5)
    labels = [score.category for score in scores]
    recalls = [float("nan") if v is None else v for v in (recall(s.confusion) for s in scores)]
    fprs = [float("nan") if v is None else v for v in (false_positive_rate(s.confusion) for s in scores)]
    positions = range(len(labels))
    chart_axis.bar([p - 0.2 for p in positions], recalls, width=0.4, label="Recall (higher better)", color="#2a7f62")
    chart_axis.bar([p + 0.2 for p in positions], fprs, width=0.4, label="FPR (lower better)", color="#c0562e")
    chart_axis.set_xticks(list(positions))
    chart_axis.set_xticklabels(labels, rotation=45, ha="right", fontsize=8)
    chart_axis.set_ylim(0, 1)
    chart_axis.set_ylabel("rate")
    chart_axis.legend(fontsize=8)
    chart_axis.set_title("Recall vs false-positive rate by category", fontsize=11)
    figure.tight_layout()
    pdf.savefig(figure)
    plt.close(figure)


def write_pdf(path: Path, evaluation: Evaluation) -> None:
    with PdfPages(str(path)) as pdf:
        _summary_page(pdf, evaluation)
        _per_cwe_page(pdf, evaluation)
