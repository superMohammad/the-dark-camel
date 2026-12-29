"""One immutable record per run of the configuration and environment that produced it.

Written once when a run is created and never changed, so two runs with the same job can be told apart
when their results differ. Best-effort: anything that cannot be determined is recorded as null rather than
guessed, and nothing reads the process environment, so secrets (tokens, cookies, env vars) cannot leak in.
"""

import hashlib
import json
import logging
import platform
import subprocess
from collections.abc import Mapping
from pathlib import Path
from typing import cast
from urllib.error import URLError
from urllib.request import urlopen

from qwen_harness import state
from qwen_harness.config import DEFAULT_SPEC, JobSpec, spec_to_json
from qwen_harness.jsontypes import Json, JsonObject

log = logging.getLogger(__name__)

MANIFEST_VERSION = 1
MANIFEST_NAME = "manifest.json"


def _git(project: Path, *args: str) -> str | None:
    try:
        done = subprocess.run(["git", "-C", str(project), *args], capture_output=True, text=True, timeout=5, check=True)
    except (OSError, subprocess.SubprocessError):
        return None
    return done.stdout.strip()


def _sha256_file(path: Path) -> str | None:
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return None


def _source_control(project: Path) -> JsonObject:
    status = _git(project, "status", "--porcelain")
    diff = _git(project, "diff", "HEAD")
    return {
        "commit": _git(project, "rev-parse", "HEAD"),
        "branch": _git(project, "rev-parse", "--abbrev-ref", "HEAD"),
        "dirty": None if status is None else bool(status),
        # A fingerprint of tracked, uncommitted changes, so two dirty trees are distinguishable. Untracked
        # files are not included; the porcelain status above still reveals that some exist.
        "uncommitted_fingerprint": hashlib.sha256(diff.encode()).hexdigest() if diff else None,
    }


def _config(spec: JobSpec, raw: Mapping[str, Json], agent_settings: Mapping[str, Json]) -> JsonObject:
    def source(key: str) -> str:
        if key in raw:
            return "user"
        if key in agent_settings:
            return "agent"
        return "default"

    return {"effective": spec_to_json(spec), "source": {key: source(key) for key in DEFAULT_SPEC}}


def _model(base_url: str, name: str) -> JsonObject:
    try:
        with urlopen(f"{base_url}/api/tags", timeout=3) as stream:
            models = json.load(stream).get("models", [])
    except (URLError, TimeoutError, OSError, ValueError) as error:
        log.info("Model identity unavailable for the manifest", extra={"reason": str(error)})
        return {"configured": name, "installed": None, "digest": None}
    selected = next((m for m in models if m.get("name") == name), None)
    return {
        "configured": name,
        "installed": selected is not None,
        "digest": selected.get("digest") if selected else None,
        "quantization": (selected.get("details") or {}).get("quantization_level") if selected else None,
    }


def _ollama_version(base_url: str) -> str | None:
    try:
        with urlopen(f"{base_url}/api/version", timeout=3) as stream:
            return str(json.load(stream).get("version"))
    except (URLError, TimeoutError, OSError, ValueError):
        return None


def _gpu() -> JsonObject | None:
    try:
        done = subprocess.run(
            ["nvidia-smi", "--query-gpu=name,driver_version", "--format=csv,noheader"],
            capture_output=True, text=True, timeout=3, check=True,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    lines = [line.strip() for line in done.stdout.splitlines() if line.strip()]
    if not lines:
        return None
    name, _, driver = lines[0].partition(",")
    return {"name": name.strip(), "driver_version": driver.strip() or None}


def _evaluation(project: Path, agent: str, checks: tuple[str, ...]) -> JsonObject:
    parts: list[bytes] = []
    for name in sorted(checks):
        for candidate in (f"{name}.py", f"{name}.sh", f"{name}.md"):
            path = project / "checks" / candidate
            if path.is_file():
                parts.append(name.encode() + b"\0" + path.read_bytes())
    review = project / "prompts" / "review.md"
    if review.is_file():
        parts.append(b"review\0" + review.read_bytes())
    fingerprint = hashlib.sha256(b"\0".join(parts)).hexdigest() if parts else None
    return {"agent": agent, "checks": list(checks), "criteria_fingerprint": fingerprint}


def build(
    project: Path, run_id: str, created: float, spec: JobSpec, raw: Mapping[str, Json],
    agent_settings: Mapping[str, Json], agent_checks: tuple[str, ...],
) -> JsonObject:
    return {
        "manifest_version": MANIFEST_VERSION,
        "experiment": {"run_id": run_id, "created": created},
        "source_control": _source_control(project),
        "configuration": _config(spec, raw, agent_settings),
        "model": _model(spec.base_url, spec.model),
        "runtime": {
            "python": platform.python_version(),
            "platform": platform.platform(),
            "ollama": _ollama_version(spec.base_url),
        },
        "dependencies": {
            "uv_lock_sha256": _sha256_file(project / "uv.lock"),
            "pyproject_sha256": _sha256_file(project / "pyproject.toml"),
        },
        "hardware": {"gpu": _gpu()},
        "database": {"schema_version": state.SCHEMA_VERSION},
        "evaluation": _evaluation(project, spec.agent, agent_checks),
    }


def write(
    folder: Path, project: Path, run_id: str, created: float, spec: JobSpec, raw: Mapping[str, Json],
    agent_settings: Mapping[str, Json], agent_checks: tuple[str, ...],
) -> None:
    """Write the manifest once. It is never rewritten, so a resume keeps the original environment record."""
    path = folder / MANIFEST_NAME
    if path.exists():
        return
    manifest = build(project, run_id, created, spec, raw, agent_settings, agent_checks)
    path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")


# Environment fields that, if they change between a run starting and resuming, mean the continued run no
# longer matches the one the manifest describes. Each is (label, path-into-the-manifest).
_DRIFT_FIELDS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("the source-control commit", ("source_control", "commit")),
    ("uncommitted code changes", ("source_control", "uncommitted_fingerprint")),
    ("the model digest", ("model", "digest")),
    ("the dependencies (uv.lock)", ("dependencies", "uv_lock_sha256")),
    ("the checks or review criteria", ("evaluation", "criteria_fingerprint")),
)


def _dig(manifest: Mapping[str, Json], path: tuple[str, ...]) -> Json:
    value: Json = cast(Json, manifest)
    for key in path:
        if not isinstance(value, dict):
            return None
        value = value.get(key)
    return value


def drift(stored: Mapping[str, Json], current: Mapping[str, Json]) -> list[str]:
    """What changed between the stored manifest and a fresh one. A value that is unknown on either side is
    not counted as drift, so Ollama being briefly unreachable at resume does not look like a changed model."""
    changes: list[str] = []
    for label, path in _DRIFT_FIELDS:
        was, now = _dig(stored, path), _dig(current, path)
        if was is not None and now is not None and was != now:
            changes.append(label)
    return changes


def read(folder: Path) -> JsonObject | None:
    try:
        return cast(JsonObject, json.loads((folder / MANIFEST_NAME).read_text(encoding="utf-8")))
    except (OSError, ValueError):
        return None
