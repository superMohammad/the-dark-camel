"""The run's flight recorder. Each JSONL line is the full current state of one graph node,
so the page only has to keep the newest line per node id."""

import json
import logging
import threading
import time
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import Literal

from qwen_harness.jsontypes import Json, JsonObject

type NodeType = Literal["trigger", "setup", "task", "think", "tool", "check", "trim", "finish"]
type NodeStatus = Literal["running", "ok", "problem", "stopped"]

FIELD_LIMIT = 40_000


@dataclass(frozen=True)
class NodeRecord:
    id: str
    type: NodeType
    status: NodeStatus
    title: str
    parents: tuple[str, ...]
    input: str
    output: str
    facts: JsonObject
    started: float
    ended: float | None


def clip(text: str) -> str:
    if len(text) <= FIELD_LIMIT:
        return text
    half = FIELD_LIMIT // 2
    return f"{text[:half]}\n\n… {len(text) - FIELD_LIMIT} characters not shown here …\n\n{text[-half:]}"


def pretty(value: Json) -> str:
    return value if isinstance(value, str) else json.dumps(value, indent=2, ensure_ascii=False)


def read_nodes(path: Path) -> dict[str, NodeRecord]:
    nodes: dict[str, NodeRecord] = {}
    if not path.exists():
        return nodes
    with path.open("rb") as source:
        for number, line in enumerate(source, 1):
            if not line.endswith(b"\n"):
                logging.getLogger(__name__).warning("Incomplete trace tail", extra={"path": str(path), "line_number": number})
                break
            try:
                raw = json.loads(line)
                nodes[raw["id"]] = NodeRecord(**{**raw, "parents": tuple(raw["parents"])})
            except (ValueError, KeyError, TypeError) as error:
                raise ValueError(f"Invalid trace at {path} line {number}: {error}") from error
    return nodes


class Trace:
    def __init__(self, path: Path) -> None:
        self._path = path
        self._lock = threading.Lock()
        self._nodes = read_nodes(path)
        if path.exists() and path.stat().st_size:
            with path.open("rb") as source:
                source.seek(-1, 2)
                if source.read(1) != b"\n":
                    offset = source.tell()
                    while offset:
                        start = max(0, offset - 65536)
                        source.seek(start)
                        end = source.read(offset - start).rfind(b"\n")
                        if end >= 0:
                            offset = start + end + 1
                            break
                        offset = start
                    source.seek(offset)
                    tail = source.read()
                    with path.with_name(f"{path.name}.{time.time_ns()}.partial").open("xb") as backup:
                        backup.write(tail)
                    with path.open("r+b") as target:
                        target.truncate(offset)

    def open(
        self, type: NodeType, title: str, parents: tuple[str, ...], input: str, facts: JsonObject
    ) -> str:
        with self._lock:
            node = NodeRecord(
                id=f"n{len(self._nodes) + 1}",
                type=type,
                status="running",
                title=title,
                parents=parents,
                input=clip(input),
                output="",
                facts=facts,
                started=time.time(),
                ended=None,
            )
            self._write(node)
            return node.id

    def close(self, node_id: str, status: NodeStatus, title: str, output: str, facts: JsonObject) -> None:
        with self._lock:
            node = self._nodes[node_id]
            self._write(
                replace(
                    node,
                    status=status,
                    title=title,
                    output=clip(output),
                    facts={**node.facts, **facts},
                    ended=time.time(),
                )
            )

    def note(self, type: NodeType, title: str, parents: tuple[str, ...], input: str, output: str) -> str:
        node_id = self.open(type, title, parents, input, {})
        self.close(node_id, "ok", title, output, {})
        return node_id

    def close_running(self, status: NodeStatus, output: str) -> None:
        running = [node for node in self._nodes.values() if node.status == "running"]
        for node in running:
            self.close(node.id, status, node.title, output, {})

    def last_id(self) -> tuple[str, ...]:
        return (next(reversed(self._nodes)),) if self._nodes else ()

    def _write(self, node: NodeRecord) -> None:
        self._nodes[node.id] = node
        with self._path.open("a", encoding="utf-8", errors="replace") as sink:
            sink.write(json.dumps(asdict(node)) + "\n")
