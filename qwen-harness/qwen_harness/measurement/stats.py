from dataclasses import asdict, dataclass
from math import sqrt

from qwen_harness.benchmark.metrics import Confusion
from qwen_harness.jsontypes import JsonObject


@dataclass(frozen=True)
class Rate:
    numerator: int
    denominator: int
    value: float | None
    lower95: float | None
    upper95: float | None


def rate(n: int, d: int) -> Rate:
    """Wilson interval for proportions. Repeated or dependent trials require separate inference."""
    if not 0 <= n <= d:
        raise ValueError(f"Invalid proportion {n}/{d}")
    if not d:
        return Rate(n, d, None, None, None)
    z = 1.959963984540054
    p = n / d
    center = (n + z * z / 2) / (d + z * z)
    half = z * sqrt(n * (1 - p) + z * z / 4) / (d + z * z)
    return Rate(n, d, p, max(0.0, center - half), min(1.0, center + half))


def metrics(c: Confusion) -> JsonObject:
    a, b, t, f = c.tp, c.fp, c.tn, c.fn
    if min(a, b, t, f) < 0:
        raise ValueError(f"Invalid counts {c}")
    pos, neg = a + f, b + t
    product = (a + b) * pos * neg * (t + f)
    return {
        "matrix": asdict(c),
        "precision": asdict(rate(a, a + b)),
        "recall": asdict(rate(a, pos)),
        "specificity": asdict(rate(t, neg)),
        "fpr": asdict(rate(b, neg)),
        "fnr": asdict(rate(f, pos)),
        "accuracy": asdict(rate(a + t, pos + neg)),
        "balanced_accuracy": (a / pos + t / neg) / 2 if pos and neg else None,
        "score": a / pos - b / neg if pos and neg else None,
        "f1": 2 * a / (2 * a + b + f) if 2 * a + b + f else None,
        "mcc": (a * t - b * f) / sqrt(product) if product else None,
    }
