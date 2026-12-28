"""Paired local app timings with a scripted model and no external tools."""

import json
import os
import shutil
import statistics
import tempfile
from pathlib import Path
from time import perf_counter
from unittest.mock import patch

from fake_ollama import MODEL, FakeOllama, submit

from qwen_harness.web.runs import RunManager


def main() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        shutil.copytree("prompts", root / "prompts")
        (root / "agents").mkdir()
        (root / "agents/control.md").write_text(
            "---\ntitle: Arithmetic\ndescription: Timing\ntools: []\ninternet: false\n---\nAnswer with the sum."
        )
        manager = RunManager(root, root)
        fake = FakeOllama(lambda body, n: submit(answer="2"))
        samples: dict[str, list[float]] = {"0": [], "1": []}
        try:
            for pair in range(13):
                for flag in ("0", "1") if pair % 2 else ("1", "0"):
                    with patch.dict(os.environ, {"QWEN_MEASURE": flag}):
                        begin = perf_counter()
                        job = manager.create(
                            {"agent": "control", "model": MODEL, "base_url": fake.url, "steps": ["1+1"] * 5}
                        )
                        manager._queue.join()
                        elapsed = perf_counter() - begin
                        if manager.get(job.id).status != "done":
                            raise RuntimeError(manager.get(job.id).message)
                        if pair:
                            samples[flag].append(elapsed)
            delta = [100 * (b / a - 1) for a, b in zip(samples["0"], samples["1"], strict=True)]
            print(
                json.dumps(
                    {
                        "scope": "Scripted local application, 5 steps, one discarded warm-up pair",
                        "seconds": samples,
                        "median_paired_overhead_percent": statistics.median(delta),
                        "min_percent": min(delta),
                        "max_percent": max(delta),
                    },
                    indent=2,
                )
            )
        finally:
            fake.close()
            manager._lock_file.close()


if __name__ == "__main__":
    main()
