"""Local synthetic serialization measurements. No model requests."""

import json
from statistics import median
from time import perf_counter_ns

from qwen_harness.jsontypes import Json, JsonObject
from qwen_harness.messages import text_message, to_ollama


def workload() -> JsonObject:
    """Measure a fixed conversation at five checkpoints, including all earlier serializations."""
    messages = [text_message("system", "Follow the requested format. ".ljust(46334, " "))]
    total = 0
    samples: list[Json] = []
    for turn in range(1, 201):
        messages.extend(
            [text_message("user", f"Count rows in table {turn}."), text_message("assistant", "Row. " * 200)]
        )
        timings: list[int] = []
        size = 0
        for _ in range(5):
            start = perf_counter_ns()
            size = len(json.dumps([to_ollama(m) for m in messages], ensure_ascii=False).encode())
            timings.append(perf_counter_ns() - start)
        total += size
        if turn in (5, 20, 50, 100, 200):
            samples.append(
                {
                    "turn": turn,
                    "message_array_bytes": size,
                    "cumulative_bytes": total,
                    "median_serialization_ms": median(timings) / 1e6,
                }
            )
    return {"scope": "Synthetic JSON messages only. No inference, cache, tools or compaction.", "samples": samples}
