"""Compares predictions against the answer key over the sampled cases and assembles the evaluation.

Only the sampled cases are scored. A sampled case whose probe produced no verdict (the run failed or
never ran) is counted as skipped and left out of the metrics, but reported under coverage so the
score is never silently inflated by dropping hard cases.
"""

from dataclasses import dataclass

from qwen_harness.benchmark.groundtruth import CATEGORY_LABELS, TestCase
from qwen_harness.benchmark.metrics import (
    Confusion,
    benchmark_score,
    f1,
    false_positive_rate,
    precision,
    recall,
    total,
)
from qwen_harness.benchmark.parse import Prediction
from qwen_harness.jsontypes import JsonObject


@dataclass(frozen=True)
class CaseOutcome:
    test_id: str
    category: str
    cwe: int
    is_real: bool
    predicted_vulnerable: bool
    outcome: str  # "TP" | "FP" | "TN" | "FN"


@dataclass(frozen=True)
class CategoryScore:
    category: str
    label: str
    cwe: int
    confusion: Confusion


@dataclass(frozen=True)
class Coverage:
    sampled: int
    scored: int
    skipped: int
    skipped_ids: tuple[str, ...]


@dataclass(frozen=True)
class RunStats:
    seconds: float
    prompt_tokens: int
    output_tokens: int


@dataclass(frozen=True)
class Evaluation:
    benchmark_version: str
    size: int
    seed: int
    generated_at: str
    overall: Confusion
    per_category: tuple[CategoryScore, ...]
    coverage: Coverage
    stats: RunStats
    outcomes: tuple[CaseOutcome, ...]


def classify(is_real: bool, predicted_vulnerable: bool) -> str:
    if is_real:
        return "TP" if predicted_vulnerable else "FN"
    return "FP" if predicted_vulnerable else "TN"


def _predicted_positive(prediction: Prediction, case: TestCase) -> bool:
    """A prediction only counts for a case when it flags the case's own CWE, matching how the
    official Benchmark scores a finding against a test area."""
    return prediction.vulnerable and prediction.cwe == case.cwe


def _confusion(outcomes: list[CaseOutcome]) -> Confusion:
    return Confusion(
        tp=sum(outcome.outcome == "TP" for outcome in outcomes),
        fp=sum(outcome.outcome == "FP" for outcome in outcomes),
        tn=sum(outcome.outcome == "TN" for outcome in outcomes),
        fn=sum(outcome.outcome == "FN" for outcome in outcomes),
    )


def evaluate(
    sample: tuple[TestCase, ...],
    predictions: dict[str, Prediction],
    stats: RunStats,
    benchmark_version: str,
    seed: int,
    generated_at: str,
) -> Evaluation:
    outcomes: list[CaseOutcome] = []
    skipped: list[str] = []
    for case in sample:
        prediction = predictions.get(case.name)
        if (
            prediction is None
            or prediction.test_id != case.name
            or prediction.cwe != (case.cwe if prediction.vulnerable else None)
        ):
            skipped.append(case.name)
            continue
        positive = _predicted_positive(prediction, case)
        outcomes.append(
            CaseOutcome(
                test_id=case.name,
                category=case.category,
                cwe=case.cwe,
                is_real=case.is_real,
                predicted_vulnerable=positive,
                outcome=classify(case.is_real, positive),
            )
        )
    by_category: dict[str, list[CaseOutcome]] = {}
    for outcome in outcomes:
        by_category.setdefault(outcome.category, []).append(outcome)
    per_category = tuple(
        CategoryScore(
            category=category,
            label=CATEGORY_LABELS.get(category, category),
            cwe=items[0].cwe,
            confusion=_confusion(items),
        )
        for category, items in sorted(by_category.items())
    )
    return Evaluation(
        benchmark_version=benchmark_version,
        size=len(sample),
        seed=seed,
        generated_at=generated_at,
        overall=total([score.confusion for score in per_category]),
        per_category=per_category,
        coverage=Coverage(
            sampled=len(sample),
            scored=len(outcomes),
            skipped=len(skipped),
            skipped_ids=tuple(skipped),
        ),
        stats=stats,
        outcomes=tuple(outcomes),
    )


def metrics_dict(confusion: Confusion) -> JsonObject:
    def rounded(value: float | None) -> float | None:
        return round(value, 4) if value is not None else None

    return {
        "tp": confusion.tp,
        "fp": confusion.fp,
        "tn": confusion.tn,
        "fn": confusion.fn,
        "precision": rounded(precision(confusion)),
        "recall": rounded(recall(confusion)),
        "f1": rounded(f1(confusion)),
        "fpr": rounded(false_positive_rate(confusion)),
        "benchmark_score": rounded(benchmark_score(confusion)),
    }
