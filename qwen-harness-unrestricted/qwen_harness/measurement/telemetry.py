"""Opt-in application counters. Never store model content, arguments or output."""

import json
import logging
import os
import resource
import time
from collections import Counter
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from typing import TextIO

from qwen_harness.jsontypes import JsonObject
from qwen_harness.messages import Message

log = logging.getLogger(__name__)
_sink: ContextVar[TextIO | None] = ContextVar("measurement_file", default=None)
_FIELDS = (
    "prompt_eval_count",
    "prompt_eval_cached_count",
    "prompt_eval_duration",
    "eval_count",
    "eval_duration",
    "load_duration",
    "total_duration",
)


@contextmanager
def recording(folder: Path) -> Iterator[None]:
    if os.environ.get("QWEN_MEASURE") != "1":
        yield
        return
    target = folder / "measurements.jsonl"
    try:
        stream = target.open("a", encoding="utf-8", buffering=1)
    except OSError:
        log.exception("Measurements unavailable", extra={"destination": str(target)})
        yield
        return
    token = _sink.set(stream)
    try:
        yield
    finally:
        _sink.reset(token)
        try:
            stream.close()
        except OSError:
            log.exception("Cannot flush measurements", extra={"destination": str(target)})


def event(kind: str, data: JsonObject) -> None:
    stream = _sink.get()
    if stream is None:
        return
    usage = resource.getrusage(resource.RUSAGE_SELF)
    record = {
        "event": kind,
        "time": time.time(),
        "app_cpu_seconds": usage.ru_utime + usage.ru_stime,
        "app_peak_rss_native": usage.ru_maxrss,
        **data,
    }
    try:
        stream.write(json.dumps(record, allow_nan=False) + "\n")
    except (OSError, ValueError) as error:
        log.warning("Measurement write failed", extra={"reason": str(error), "destination": stream.name})


def request(messages: Sequence[Message], size: int, elapsed: float) -> None:
    if _sink.get() is None:
        return
    sizes: Counter[str] = Counter()
    for m in messages:
        sizes[m.role] += len(m.content.encode(errors="replace"))
        sizes["thinking"] += len(m.thinking.encode(errors="replace"))
    event("request", {"payload_bytes": size, "content_bytes": dict(sizes), "serialization_seconds": elapsed})


def response(last: JsonObject) -> None:
    if _sink.get() is None:
        return
    fields: JsonObject = {k: v if type(v) is int and v >= 0 else None for k in _FIELDS for v in [last.get(k)]}
    total, cached = fields["prompt_eval_count"], fields["prompt_eval_cached_count"]
    fields["uncached"] = (
        total - cached if isinstance(total, int) and isinstance(cached, int) and cached <= total else None
    )
    event("response", fields)


def summarize(path: Path) -> JsonObject:
    """Summarize one opt-in application log without treating unavailable counters as zero."""
    counts: Counter[str] = Counter()
    totals: Counter[str] = Counter()
    support: Counter[str] = Counter()
    ids: set[str] = set()
    controls: set[str] = set()
    starts: dict[str, float] = {}
    durations: list[float] = []
    finished: set[str] = set()
    fields = (*_FIELDS, "uncached", "payload_bytes", "estimated_chunks")
    terminal = {"call_unknown", "call_invalid", "call_cancelled", "call_failed", "call_completed", "call_skipped"}
    with path.open(encoding="utf-8") as source:
        for index, line in enumerate(source, 1):
            record = json.loads(line)
            kind = record["event"]
            counts[kind] += 1
            if kind == "call_requested":
                if record["key"] in ids:
                    raise ValueError(f"Repeated request identifier in {path} line {index}")
                ids.add(record["key"])
                if record["control"]:
                    controls.add(record["key"])
            if kind == "call_started" and (
                record["key"] not in ids or record["key"] in starts or record["key"] in finished
            ):
                raise ValueError(f"Unmatched start in {path} line {index}")
            if kind == "call_started":
                starts[record["key"]] = record["time"]
            if kind in terminal:
                if record["key"] in starts:
                    durations.append(record["time"] - starts[record["key"]])
                if record["key"] not in ids or record["key"] in finished:
                    raise ValueError(f"Unmatched outcome in {path} line {index}")
                finished.add(record["key"])
            for k in fields:
                if type(record.get(k)) is int:
                    totals[k] += record[k]
                    support[k] += 1
    return {
        "events": dict(counts),
        "execution_durations_seconds": list(durations),
        "skipped": counts["call_skipped"],
        "cancelled": counts["call_cancelled"],
        "truncated": counts["result_truncated"],
        "failed": counts["call_failed"],
        "ordinary_requested": len(ids - controls),
        "ordinary_unresolved": len(ids - controls - finished),
        "control_requests": len(controls),
        "measured": {k: {"sum": totals[k] if support[k] else None, "observations": support[k]} for k in fields},
    }
