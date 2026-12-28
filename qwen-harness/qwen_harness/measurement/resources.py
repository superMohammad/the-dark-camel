"""Independent host measurements. Device counters include other applications."""

import json
import logging
import shutil
import subprocess
import time
from pathlib import Path

from qwen_harness.jsontypes import Json, JsonObject

log = logging.getLogger(__name__)


def gpu() -> list[Json] | None:
    binary = shutil.which("nvidia-smi")
    if not binary or not Path("/dev/nvidia0").exists():
        return None
    fields = ("index", "utilization.gpu", "memory.used", "power.draw")
    try:
        data = subprocess.run(
            [binary, "--query-gpu=" + ",".join(fields), "--format=csv,noheader,nounits"],
            capture_output=True,
            text=True,
            timeout=2,
            check=True,
        )
        return [
            dict(
                zip(
                    fields,
                    (float(x) if x.strip().replace(".", "", 1).isdigit() else None for x in line.split(",")),
                    strict=True,
                )
            )
            for line in data.stdout.splitlines()
        ]
    except (subprocess.SubprocessError, OSError, ValueError) as error:
        log.warning("Device metrics unavailable", extra={"reason": str(error)})
        return None


def sample() -> JsonObject:
    memory = {
        line.split(":")[0]: int(line.split()[1])
        for line in Path("/proc/meminfo").read_text().splitlines()
        if line.startswith(("MemTotal:", "MemAvailable:"))
    }
    ticks = [int(x) for x in Path("/proc/stat").read_text().splitlines()[0].split()[1:9]]
    return {
        "utc_seconds": time.time(),
        "cpu_ticks": sum(ticks),
        "idle_ticks": ticks[3] + ticks[4],
        "ram_used_kib": memory["MemTotal"] - memory["MemAvailable"],
        "disk_free_bytes": shutil.disk_usage(".").free,
        "gpu": gpu(),
    }


def monitor(path: Path, seconds: int) -> None:
    if seconds < 1:
        raise ValueError("The recording duration must be positive")
    previous: JsonObject | None = None
    with path.open("x", encoding="utf-8") as stream:
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            start = time.monotonic()
            row = sample()
            row["cpu_percent"] = None
            if previous:
                total = int(str(row["cpu_ticks"])) - int(str(previous["cpu_ticks"]))
                idle = int(str(row["idle_ticks"])) - int(str(previous["idle_ticks"]))
                if total > 0:
                    row["cpu_percent"] = 100 * (total - idle) / total
            previous = row
            stream.write(json.dumps(row) + "\n")
            stream.flush()
            time.sleep(max(0, min(start + 1, deadline) - time.monotonic()))
