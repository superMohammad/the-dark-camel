import json
import os
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator


class Tracer:
    """Append-only JSONL trace of every event: llm calls, tool calls, shrinks,
    checkpoints, reflections, verdicts. One trace per job directory."""

    def __init__(self, path: str | Path, run_id: str):
        self._path = Path(path)
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._run_id = run_id
        self._pid = os.getpid()
        self._sequence = 0

    @property
    def path(self) -> Path:
        return self._path

    def event(self, kind: str, **fields: Any) -> None:
        self._sequence += 1
        record = {
            "ts": time.time(),
            "run_id": self._run_id,
            "pid": self._pid,
            "seq": self._sequence,
            "kind": kind,
            **fields,
        }
        with self._path.open("a", encoding="utf-8") as sink:
            sink.write(json.dumps(record, default=str) + "\n")

    @contextmanager
    def span(self, kind: str, **fields: Any) -> Iterator[dict]:
        started = time.monotonic()
        record: dict[str, Any] = {}
        self.event(f"{kind}.start", **fields)
        try:
            yield record
        except Exception as error:
            self.event(
                f"{kind}.error",
                error=f"{type(error).__name__}: {error}",
                seconds=time.monotonic() - started,
                **fields,
            )
            raise
        else:
            self.event(
                f"{kind}.end",
                seconds=time.monotonic() - started,
                **{**fields, **record},
            )


def summarise(path: str | Path) -> dict[str, int]:
    counts: dict[str, int] = {}
    with Path(path).open(encoding="utf-8") as source:
        for line in source:
            try:
                record = json.loads(line)
            except json.JSONDecodeError:
                continue
            kind = record.get("kind", "unknown")
            counts[kind] = counts.get(kind, 0) + 1
    return counts
