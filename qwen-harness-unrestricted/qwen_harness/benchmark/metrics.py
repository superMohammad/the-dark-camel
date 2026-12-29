"""Detection metrics from a confusion matrix. All pure; undefined rates are missing."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Confusion:
    tp: int  # real vuln, correctly flagged
    fp: int  # safe decoy, wrongly flagged
    tn: int  # safe decoy, correctly passed
    fn: int  # real vuln, missed


def _ratio(numerator: float, denominator: float) -> float | None:
    return numerator / denominator if denominator else None


def precision(confusion: Confusion) -> float | None:
    return _ratio(confusion.tp, confusion.tp + confusion.fp)


def recall(confusion: Confusion) -> float | None:
    """True positive rate (TPR)."""
    return _ratio(confusion.tp, confusion.tp + confusion.fn)


def false_positive_rate(confusion: Confusion) -> float | None:
    """FPR."""
    return _ratio(confusion.fp, confusion.fp + confusion.tn)


def f1(confusion: Confusion) -> float | None:
    return _ratio(2 * confusion.tp, 2 * confusion.tp + confusion.fp + confusion.fn)


def display(value: float | None, scale: int, digits: int) -> str:
    return "N/A" if value is None else f"{value * scale:.{digits}f}"


def benchmark_score(confusion: Confusion) -> float | None:
    """The OWASP Benchmark score: true-positive rate minus false-positive rate, in [-1, 1]."""
    tpr, fpr = recall(confusion), false_positive_rate(confusion)
    return tpr - fpr if tpr is not None and fpr is not None else None


def total(confusions: list[Confusion]) -> Confusion:
    return Confusion(
        tp=sum(confusion.tp for confusion in confusions),
        fp=sum(confusion.fp for confusion in confusions),
        tn=sum(confusion.tn for confusion in confusions),
        fn=sum(confusion.fn for confusion in confusions),
    )
