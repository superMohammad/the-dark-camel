"""Compare historical and current trace loading on identical synthetic data."""

import json
import statistics
import tempfile
import time
import tracemalloc
from collections.abc import Callable
from pathlib import Path

from qwen_harness.trace import NodeRecord, Trace


def historical(path: Path) -> int:
    content = path.read_bytes()
    path.write_bytes(content[: content.rfind(b"\n") + 1])
    nodes: dict[str, NodeRecord] = {}
    for line in path.read_text().splitlines(keepends=True):
        if line.endswith("\n"):
            raw = json.loads(line)
            nodes[raw["id"]] = NodeRecord(**{**raw, "parents": tuple(raw["parents"])})
    return len(nodes)


def current(path: Path) -> int:
    return len(Trace(path)._nodes)


def measure(path: Path, loader: Callable[[Path], int]) -> dict[str, float]:
    durations: list[float] = []
    for _ in range(7):
        start = time.perf_counter()
        if loader(path) != 500:
            raise ValueError("Trace node count changed")
        durations.append(time.perf_counter() - start)
    tracemalloc.start()
    loader(path)
    peak = tracemalloc.get_traced_memory()[1]
    tracemalloc.stop()
    return {"median_seconds": statistics.median(durations), "peak_python_bytes": peak}


def main() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "history"
        trace = Trace(path)
        for _ in range(500):
            trace.note("setup", "Fixture", (), "a" * 4096, "b" * 4096)
        print(
            json.dumps(
                {
                    "scope": "500 synthetic nodes, seven reopens, separate Python allocation sample",
                    "file_bytes": path.stat().st_size,
                    "historical": measure(path, historical),
                    "current": measure(path, current),
                },
                indent=2,
            )
        )


if __name__ == "__main__":
    main()
