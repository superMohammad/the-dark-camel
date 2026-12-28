import argparse
import json
import mimetypes
import os
import sys
import threading
import time
import traceback
import urllib.parse
import uuid
from dataclasses import asdict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Optional

from qwen_harness import memory, state
from qwen_harness.config import Checkpoint, Config, Limits
from qwen_harness.harness import run_job
from qwen_harness.plugins import load_all
from qwen_harness.registry import Registry
from qwen_harness.tools import (
    make_chart_tool,
    make_file_tools,
    make_python_tool,
    make_shell_tool,
    make_submit_result_tool,
    make_web_fetch_tool,
    make_web_search_tool,
)

STATIC_DIR = Path(__file__).resolve().parent / "static"
DEFAULT_TOOL_NAMES = ("read_file", "write_file", "list_dir", "run_shell", "run_python", "web_search", "web_fetch", "make_chart", "submit_result")


class JobError(RuntimeError):
    pass


class JobManager:
    """Owns running agent jobs. One job = one background thread writing to
    its own trace file inside a run-specific work_dir. The web UI subscribes
    to that trace file by SSE."""

    def __init__(self, root: Path):
        self._root = Path(root)
        self._root.mkdir(parents=True, exist_ok=True)
        self._jobs: dict[str, dict[str, Any]] = {}
        self._lock = threading.Lock()

    @property
    def root(self) -> Path:
        return self._root

    def list_jobs(self) -> list[dict]:
        with self._lock:
            return [self._snapshot(run_id) for run_id in sorted(self._jobs)]

    def get(self, run_id: str) -> dict:
        with self._lock:
            if run_id not in self._jobs:
                raise JobError(f"no job named {run_id!r}")
            return self._snapshot(run_id)

    def trace_path(self, run_id: str) -> Path:
        with self._lock:
            if run_id not in self._jobs:
                raise JobError(f"no job named {run_id!r}")
            return Path(self._jobs[run_id]["trace_path"])

    def work_dir(self, run_id: str) -> Path:
        with self._lock:
            if run_id not in self._jobs:
                raise JobError(f"no job named {run_id!r}")
            return Path(self._jobs[run_id]["work_dir"])

    def list_artifacts(self, run_id: str) -> list[dict]:
        root = self.work_dir(run_id)
        results: list[dict] = []
        for path in sorted(root.rglob("*")):
            if not path.is_file():
                continue
            relative = path.relative_to(root)
            results.append(
                {
                    "path": str(relative),
                    "size": path.stat().st_size,
                    "mtime": path.stat().st_mtime,
                    "kind": "chart" if path.suffix.lower() in (".png", ".jpg", ".jpeg", ".svg") else "file",
                }
            )
        return results

    def read_artifact(self, run_id: str, relative: str) -> tuple[bytes, str]:
        root = self.work_dir(run_id).resolve()
        target = (root / relative).resolve()
        if not str(target).startswith(str(root)):
            raise JobError("path escapes work dir")
        if not target.is_file():
            raise JobError(f"no file at {relative}")
        mime, _ = mimetypes.guess_type(str(target))
        return target.read_bytes(), mime or "application/octet-stream"

    def start_job(self, spec: dict) -> dict:
        run_id = time.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:6]
        work_dir = self._root / run_id
        work_dir.mkdir(parents=True, exist_ok=True)
        trace_path = work_dir / "trace.jsonl"
        trace_path.touch()
        status = {
            "run_id": run_id,
            "work_dir": str(work_dir),
            "trace_path": str(trace_path),
            "state": "starting",
            "spec": spec,
            "started": time.time(),
            "ended": None,
            "report": None,
            "error": None,
        }
        with self._lock:
            self._jobs[run_id] = status

        thread = threading.Thread(
            target=self._run,
            args=(run_id, spec, work_dir),
            name=f"job-{run_id}",
            daemon=True,
        )
        thread.start()
        return self._snapshot(run_id)

    def _run(self, run_id: str, spec: dict, work_dir: Path) -> None:
        try:
            self._set_state(run_id, "running")
            registry = _build_registry(spec, work_dir)
            config = _build_config(spec, work_dir)
            report = run_job(
                config=config,
                registry=registry,
                system=spec.get("system") or _DEFAULT_SYSTEM,
                goal=spec["goal"],
                verify=_default_verify,
                tasks=list(spec.get("tasks") or []),
                recall_scope=spec.get("recall_scope") or "global",
            )
            with self._lock:
                self._jobs[run_id]["state"] = "done"
                self._jobs[run_id]["report"] = report
                self._jobs[run_id]["ended"] = time.time()
        except Exception as error:
            tb = traceback.format_exc()
            with self._lock:
                self._jobs[run_id]["state"] = "error"
                self._jobs[run_id]["error"] = f"{type(error).__name__}: {error}"
                self._jobs[run_id]["traceback"] = tb
                self._jobs[run_id]["ended"] = time.time()

    def _set_state(self, run_id: str, state_name: str) -> None:
        with self._lock:
            self._jobs[run_id]["state"] = state_name

    def _snapshot(self, run_id: str) -> dict:
        job = self._jobs[run_id]
        return {k: v for k, v in job.items() if k not in ("spec_registry",)}


_DEFAULT_SYSTEM = (
    "You are a careful, long-running agent. Think step by step and use tools when needed. "
    "Save large outputs to files. End by calling submit_result with the final JSON."
)


def _default_verify(task, text: str) -> tuple[bool, Optional[str]]:
    passed = '"ok": true' in (text or "")
    return passed, text if passed else None


def _build_registry(spec: dict, work_dir: Path) -> Registry:
    registry = Registry()
    sandbox = work_dir / "sandbox"
    enabled = set(spec.get("tools") or DEFAULT_TOOL_NAMES)
    if "read_file" in enabled or "write_file" in enabled or "list_dir" in enabled:
        for tool in make_file_tools(sandbox):
            if tool.name in enabled:
                registry.add_tool(tool)
    if "run_shell" in enabled:
        registry.add_tool(
            make_shell_tool(
                sandbox,
                allow_list=(spec.get("shell_allow") or None),
                deny_list=spec.get("shell_deny") or None,
            )
        )
    if "run_python" in enabled:
        registry.add_tool(make_python_tool(sandbox))
    if "web_search" in enabled:
        registry.add_tool(make_web_search_tool())
    if "web_fetch" in enabled:
        registry.add_tool(make_web_fetch_tool())
    if "make_chart" in enabled:
        registry.add_tool(make_chart_tool(sandbox))
    if "submit_result" in enabled:
        schema = spec.get("submit_schema")
        registry.add_tool(make_submit_result_tool(schema=schema))

    skills_dir = Path(spec["skills_dir"]) if spec.get("skills_dir") else None
    plugins_dir = Path(spec["plugins_dir"]) if spec.get("plugins_dir") else None
    load_all(registry, plugins_dir=plugins_dir, skills_dir=skills_dir)
    return registry


def _build_config(spec: dict, work_dir: Path) -> Config:
    limits_spec = spec.get("limits") or {}

    def _cap(name: str, default=None):
        value = limits_spec.get(name, default)
        if value in (0, "", None):
            return None
        return int(value)

    limits = Limits(
        max_steps_per_session=_cap("max_steps_per_session"),
        max_tool_calls_per_turn=_cap("max_tool_calls_per_turn"),
        max_sessions_per_job=_cap("max_sessions_per_job"),
        max_attempts_per_task=int(limits_spec.get("max_attempts_per_task", 3)),
        max_shrinks_per_session=_cap("max_shrinks_per_session"),
        request_timeout_seconds=int(limits_spec.get("request_timeout_seconds", 6 * 3600)),
    )
    checkpoint_spec = spec.get("checkpoint") or {}
    checkpoint = Checkpoint(
        enabled=bool(checkpoint_spec.get("enabled", True)),
        every_n_steps=int(checkpoint_spec.get("every_n_steps", 1)),
        keep_last=int(checkpoint_spec.get("keep_last", 20)),
    )
    return Config(
        model=spec.get("model") or "orcarouter/Qwen3.8-27B-Uncensored:latest",
        base_url=spec.get("base_url") or "http://localhost:11434",
        context_window=int(spec.get("context_window") or 131072),
        max_output_tokens=int(spec.get("max_output_tokens") or 16384),
        temperature=float(spec.get("temperature") or 0.0),
        work_dir=work_dir,
        skills_dir=Path(spec["skills_dir"]) if spec.get("skills_dir") else None,
        plugins_dir=Path(spec["plugins_dir"]) if spec.get("plugins_dir") else None,
        use_skills=tuple(spec.get("use_skills") or ()),
        reflect_enabled=bool(spec.get("reflect_enabled", True)),
        reflect_every_n_steps=int(spec.get("reflect_every_n_steps") or 0),
        reflect_on_session_end=bool(spec.get("reflect_on_session_end", True)),
        structured_output=bool(spec.get("structured_output", False)),
        json_schema=spec.get("json_schema"),
        context_fill_trigger=float(spec.get("context_fill_trigger") or 0.7),
        limits=limits,
        checkpoint=checkpoint,
    )


# ---------------------------------------------------------------------------
# HTTP handler

def build_app(manager: JobManager, static_dir: Path = STATIC_DIR) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # quieter
            sys.stderr.write("[web] " + (format % args) + "\n")

        def do_GET(self) -> None:
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            try:
                if path == "/" or path == "/index.html":
                    self._serve_file(static_dir / "index.html", "text/html; charset=utf-8")
                    return
                if path.startswith("/static/"):
                    relative = path[len("/static/"):]
                    target = (static_dir / relative).resolve()
                    if not str(target).startswith(str(static_dir.resolve())):
                        self._error(404, "not found")
                        return
                    mime, _ = mimetypes.guess_type(str(target))
                    self._serve_file(target, mime or "application/octet-stream")
                    return
                if path == "/api/jobs":
                    self._json(200, {"jobs": manager.list_jobs(), "defaults": self._defaults()})
                    return
                if path.startswith("/api/jobs/"):
                    run_id, _, rest = path[len("/api/jobs/"):].partition("/")
                    if rest == "stream":
                        self._stream(run_id)
                        return
                    if rest == "artifacts":
                        self._json(200, {"artifacts": manager.list_artifacts(run_id)})
                        return
                    if rest == "file":
                        query = urllib.parse.parse_qs(parsed.query)
                        target = query.get("path", [""])[0]
                        data, mime = manager.read_artifact(run_id, target)
                        self.send_response(200)
                        self.send_header("Content-Type", mime)
                        self.send_header("Content-Length", str(len(data)))
                        self.end_headers()
                        self.wfile.write(data)
                        return
                    if not rest:
                        self._json(200, manager.get(run_id))
                        return
                self._error(404, "not found")
            except JobError as error:
                self._error(404, str(error))
            except BrokenPipeError:
                pass
            except Exception as error:
                self._error(500, f"{type(error).__name__}: {error}")

        def do_POST(self) -> None:
            parsed = urllib.parse.urlparse(self.path)
            try:
                if parsed.path == "/api/jobs":
                    length = int(self.headers.get("Content-Length") or 0)
                    body = self.rfile.read(length).decode("utf-8") if length else "{}"
                    spec = json.loads(body) if body else {}
                    if not spec.get("goal"):
                        self._error(400, "goal is required")
                        return
                    if not spec.get("tasks"):
                        self._error(400, "tasks is required (non-empty list)")
                        return
                    status = manager.start_job(spec)
                    self._json(200, status)
                    return
                self._error(404, "not found")
            except json.JSONDecodeError as error:
                self._error(400, f"bad json: {error}")
            except Exception as error:
                self._error(500, f"{type(error).__name__}: {error}")

        def _defaults(self) -> dict:
            return {
                "model": "orcarouter/Qwen3.8-27B-Uncensored:latest",
                "base_url": "http://localhost:11434",
                "context_window": 131072,
                "max_output_tokens": 16384,
                "temperature": 0.0,
                "tools": list(DEFAULT_TOOL_NAMES),
                "limits": asdict(Limits()),
                "skills_dir": "skills",
                "plugins_dir": "plugins",
            }

        def _serve_file(self, path: Path, mime: str) -> None:
            if not path.is_file():
                self._error(404, f"missing {path.name}")
                return
            data = path.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def _json(self, code: int, payload: dict) -> None:
            body = json.dumps(payload, default=str).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _error(self, code: int, message: str) -> None:
            self._json(code, {"error": message})

        def _stream(self, run_id: str) -> None:
            trace_path = manager.trace_path(run_id)
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("X-Accel-Buffering", "no")
            self.end_headers()
            try:
                self._tail(trace_path, run_id)
            except (BrokenPipeError, ConnectionResetError):
                return

        def _tail(self, path: Path, run_id: str) -> None:
            position = 0
            last_heartbeat = time.monotonic()
            while True:
                try:
                    with path.open("r", encoding="utf-8") as source:
                        source.seek(position)
                        while True:
                            line = source.readline()
                            if not line:
                                break
                            self._send_sse(line.rstrip("\n"))
                        position = source.tell()
                except FileNotFoundError:
                    pass
                job = manager.get(run_id)
                finished = job["state"] in ("done", "error") and position >= path.stat().st_size if path.exists() else False
                if finished:
                    self._send_sse(json.dumps({"kind": "job.finished", "state": job["state"], "error": job.get("error"), "report": job.get("report")}))
                    return
                if time.monotonic() - last_heartbeat > 10:
                    self.wfile.write(b": keep-alive\n\n")
                    self.wfile.flush()
                    last_heartbeat = time.monotonic()
                time.sleep(0.25)

        def _send_sse(self, data: str) -> None:
            self.wfile.write(f"data: {data}\n\n".encode("utf-8"))
            self.wfile.flush()

    return Handler


def serve(host: str, port: int, root: Path) -> None:
    manager = JobManager(root)
    handler = build_app(manager)
    server = ThreadingHTTPServer((host, port), handler)
    print(f"[qwen-harness web] http://{host}:{port}  root={root.resolve()}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n[qwen-harness web] stopping")
        server.server_close()


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(prog="qwen-harness-web")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--root", default="runs", help="Root dir where each job gets its own folder.")
    arguments = parser.parse_args(argv)
    serve(arguments.host, arguments.port, Path(arguments.root))
    return 0


if __name__ == "__main__":
    sys.exit(main())
