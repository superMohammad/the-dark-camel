import argparse
import json
import random
from collections import defaultdict
from statistics import mean

METRICS = ("tokens", "steps", "seconds")


def load(path):
    runs = defaultdict(lambda: defaultdict(list))
    with open(path) as lines:
        for line in filter(str.strip, lines):
            row = json.loads(line)
            runs[row["variant"]][row["task"]].append(row)
    return runs


def describe(tasks):
    rows = [row for trials in tasks.values() for row in trials]
    result = {
        "tasks": len(tasks),
        "trials": len(rows),
        "pass_rate": mean(row["passed"] for row in rows),
        "all_trials_pass": mean(all(row["passed"] for row in trials) for trials in tasks.values()),
    }
    for metric in METRICS:
        values = [row[metric] for row in rows if metric in row]
        if values:
            result[metric] = mean(values)
    return result


def paired_interval(base, other, samples=10_000):
    shared = sorted(base.keys() & other.keys())
    gaps = [mean(r["passed"] for r in other[t]) - mean(r["passed"] for r in base[t]) for t in shared]
    rng = random.Random(0)
    draws = sorted(mean(rng.choices(gaps, k=len(gaps))) for _ in range(samples))
    return mean(gaps), draws[int(samples * 0.025)], draws[int(samples * 0.975)]


def main():
    parser = argparse.ArgumentParser(description="Compare harness variants from a JSONL run log.")
    parser.add_argument("log", help="rows with variant, task, passed and optional tokens, steps, seconds")
    parser.add_argument("base")
    parser.add_argument("other")
    args = parser.parse_args()
    runs = load(args.log)
    for name in (args.base, args.other):
        if name not in runs:
            parser.error(f"variant {name!r} not in log, found: {', '.join(sorted(runs))}")
    base, other = runs[args.base], runs[args.other]
    if base.keys() != other.keys():
        parser.error(f"variants cover different tasks: {sorted(base.keys() ^ other.keys())}")
    for name, tasks in ((args.base, base), (args.other, other)):
        print(name, " ".join(f"{key}={value:.3g}" if value < 1000 else f"{key}={value:.0f}" for key, value in describe(tasks).items()))
    gap, low, high = paired_interval(base, other)
    verdict = "better" if low > 0 else "worse" if high < 0 else "no clear difference"
    print(f"{args.other} vs {args.base}: {gap:+.1%} pass rate, 95% interval {low:+.1%} to {high:+.1%}: {verdict}")
    if min(len(trials) for tasks in (base, other) for trials in tasks.values()) < 3:
        print("warning: some tasks have fewer than 3 trials")
    if len(base) < 20:
        print("warning: fewer than 20 tasks, treat the interval as rough")


if __name__ == "__main__":
    main()
