"""Picks a fair, reproducible subset of Benchmark cases spread across difficulty.

Difficulty has two axes here:

* Vulnerability type (the CWE category). Some types are easy for a web probe (XSS, SQL injection)
  and some are hard or rare (XPath/LDAP injection, trust-boundary, weak randomness). The sample
  covers every category, with the budget split in proportion to each category's size but with a
  floor so the rare types still appear.
* Real bug versus safe decoy. The budget is split exactly evenly between genuinely vulnerable cases
  and safe look-alikes - an exact 50/50 real-to-decoy split for an even sample size - so the
  false-alarm rate is measured on as many decoys as the catch rate is on real bugs. The decoys are
  the hard cases: a good detector must not raise a false alarm on them.

Each half (real, decoy) is then spread across categories in proportion to that half's size, with a
per-category floor so rare types still appear in both halves.

Selection runs on the host and only decides WHICH endpoints the agent visits. It never reveals the
label to the agent, so it is not ground-truth leakage. It is deterministic in (size, seed), so the
same subset is produced every run and the evaluation is reproducible.
"""

import hashlib
from collections import defaultdict

from qwen_harness.benchmark.groundtruth import TestCase


def _stable_key(seed: int, name: str) -> str:
    return hashlib.sha256(f"{seed}:{name}".encode()).hexdigest()


def _largest_remainder(weights: dict[str, int], total: int, caps: dict[str, int]) -> dict[str, int]:
    """Spread `total` units across keys in proportion to `weights`, never exceeding `caps`."""
    pool = sum(weights.values())
    if pool == 0 or total <= 0:
        return {key: 0 for key in weights}
    exact = {key: total * weight / pool for key, weight in weights.items()}
    alloc = {key: min(int(value), caps[key]) for key, value in exact.items()}
    leftover = total - sum(alloc.values())
    order = sorted(weights, key=lambda key: (-(exact[key] - int(exact[key])), _stable_key(0, key)))
    index = 0
    while leftover > 0 and index < len(order) * 1000:
        key = order[index % len(order)]
        if alloc[key] < caps[key]:
            alloc[key] += 1
            leftover -= 1
        index += 1
    return alloc


def _per_category_budget(sizes: dict[str, int], size: int, floor: int) -> dict[str, int]:
    if size >= sum(sizes.values()):
        return dict(sizes)
    base = {category: min(floor, count) for category, count in sizes.items()}
    if sum(base.values()) > size:
        base = {category: 0 for category in sizes}
    caps = {category: sizes[category] - base[category] for category in sizes}
    extra = _largest_remainder(caps, size - sum(base.values()), caps)
    return {category: base[category] + extra[category] for category in sizes}


def _choose_half(cases: list[TestCase], budget: int, seed: int, per_category_floor: int) -> list[TestCase]:
    """Pick `budget` cases of one label, spread across categories proportionally with a floor."""
    by_category: dict[str, list[TestCase]] = defaultdict(list)
    for case in cases:
        by_category[case.category].append(case)
    sizes = {category: len(items) for category, items in by_category.items()}
    allocation = _per_category_budget(sizes, budget, per_category_floor)
    picked: list[TestCase] = []
    for category, items in by_category.items():
        ordered = sorted(items, key=lambda case: _stable_key(seed, case.name))
        picked.extend(ordered[: allocation[category]])
    return picked


def choose_sample(cases: dict[str, TestCase], size: int, seed: int, per_category_floor: int) -> tuple[TestCase, ...]:
    """Return the chosen cases: an even split of real bugs and decoys, each half spread across
    categories. Ordered by test id so the live run order is stable too. `per_category_floor` is the
    minimum cases per category within each half (real, decoy), as far as availability allows."""
    if size <= 0:
        raise ValueError("sample size must be positive")
    if per_category_floor < 0:
        raise ValueError("per-category floor cannot be negative")
    reals = [case for case in cases.values() if case.is_real]
    decoys = [case for case in cases.values() if not case.is_real]
    size = min(size, len(cases))
    real_budget = min(len(reals), max(size // 2, size - len(decoys)))
    chosen = _choose_half(reals, real_budget, seed, per_category_floor)
    chosen += _choose_half(decoys, size - real_budget, seed, per_category_floor)
    return tuple(sorted(chosen, key=lambda case: case.name))
