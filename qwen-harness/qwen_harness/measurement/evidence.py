"""Offline evidence custody, host identity and storage review."""

import json
import logging
import os
import sqlite3
import time
from contextlib import closing
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from urllib.error import URLError
from urllib.request import urlopen

from qwen_harness.config import DEFAULT_SPEC
from qwen_harness.jsontypes import Json, JsonObject
from qwen_harness.measurement.audit import digest, scored

log = logging.getLogger(__name__)


def model_identity() -> JsonObject:
    return local_model(str(DEFAULT_SPEC["model"]))


def local_model(name: str) -> JsonObject:
    """Look up the exact installed model tag and digest."""
    url = f"{DEFAULT_SPEC['base_url']}/api/tags"
    for attempt in range(3):
        try:
            with urlopen(url, timeout=3) as stream:
                models = json.load(stream)["models"]
            selected = next((m for m in models if m["name"] == name), None)
            return {
                "configured": name,
                "remote": bool(selected and (selected.get("remote_host") or selected.get("remote_model"))),
                "installed": selected is not None,
                "digest": selected["digest"] if selected else None,
            }
        except (URLError, TimeoutError) as error:
            if attempt == 2:
                raise
            log.warning(
                "Local model metadata unavailable", extra={"url": url, "reason": str(error), "attempt": attempt + 1}
            )
            time.sleep(0.2)
    raise AssertionError("unreachable")


def provenance() -> JsonObject:
    files = [
        Path("uv.lock"),
        Path("pyproject.toml"),
        *(
            p
            for name in ("agents", "skills", "prompts", "plugins", "checks", "qwen_harness", "scripts")
            for p in Path(name).rglob("*")
            if p.is_file() and p.suffix in {".py", ".md", ".sh", ".js", ".html", ".css"}
        ),
    ]
    return {
        "scope": "Current reporting environment only. Historical source identity unavailable.",
        "files": {str(f): digest(f) for f in sorted(files)},
    }


def readiness(folder: Path) -> JsonObject:
    problems: list[Json] = []
    databases = sorted(folder.glob("runs/*/state.db"))
    for db in databases:
        wal = db.with_name("state.db-wal")
        if wal.exists() and wal.stat().st_size:
            problems.append({"db": str(db), "reason": "Active WAL. Verify a checkpointed copy."})
            continue
        try:
            with closing(sqlite3.connect(db.resolve().as_uri() + "?mode=ro&immutable=1", uri=True)) as conn:
                checks = conn.execute("PRAGMA quick_check").fetchall()
                if checks != [("ok",)]:
                    problems.append(str(db))
        except sqlite3.Error as exc:
            problems.append({"db": str(db), "reason": str(exc)})
    return {
        "folder": str(folder),
        "writable": os.access(folder, os.W_OK | os.X_OK),
        "databases_checked": len(databases),
        "problems": problems,
    }


def duplicates(root: Path, live: Path) -> JsonObject:
    """Compare only independent copies of archived files. Never remove evidence."""
    rows: list[Json] = []
    total = 0
    for meta in sorted(root.glob("runs/*/run.json")):
        rid = json.loads(meta.read_text())["id"]
        peer = live / "runs" / rid
        if not peer.resolve().is_relative_to((live / "runs").resolve()):
            raise ValueError(f"Unexpected run path in {meta}")
        count = size = 0
        for f in meta.parent.rglob("*"):
            other = peer / f.relative_to(meta.parent)
            if f.is_symlink() or not f.is_file() or not other.is_file() or other.is_symlink() or f.samefile(other):
                continue
            if f.stat().st_size == other.stat().st_size and digest(f) == digest(other):
                count += 1
                size += f.stat().st_size
        rows.append({"archive": meta.parent.name, "files": count, "bytes": size})
        total += size
    return {"preview_only": True, "duplicate_bytes": total, "copies": rows}


def freeze(path: Path, out: Path) -> str:
    data = path.read_bytes()
    rows = json.loads(data)
    if not isinstance(rows, list) or not rows:
        raise ValueError("Expected a nonempty array of predictions")
    receipt = {
        "created": datetime.now(UTC).isoformat(),
        "predictions_sha256": sha256(data).hexdigest(),
        "count": len(rows),
    }
    payload = json.dumps(receipt, sort_keys=True).encode()
    with out.open("xb") as sink:
        sink.write(payload)
    return sha256(payload).hexdigest()


def verified_bytes(path: Path, receipt: Path, held_hash: str) -> bytes:
    payload = receipt.read_bytes()
    data = path.read_bytes()
    if (
        sha256(payload).hexdigest() != held_hash
        or json.loads(payload)["predictions_sha256"] != sha256(data).hexdigest()
    ):
        raise ValueError("Prediction file or examiner receipt changed")
    return data


def grade(path: Path, labels: Path, receipt: Path, held_hash: str) -> JsonObject:
    data = verified_bytes(path, receipt, held_hash)
    reference = labels.read_bytes()
    return {
        "receipt_sha256": held_hash,
        "labels_sha256": sha256(reference).hexdigest(),
        "results": scored(json.loads(reference), json.loads(data)),
    }
