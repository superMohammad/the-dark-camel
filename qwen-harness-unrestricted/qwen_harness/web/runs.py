"""Owns every run on disk and works through them one at a time, because they share one graphics card."""

import fcntl
import json
import logging
import os
import queue
import threading
import time
import uuid
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import Literal, cast

from qwen_harness import job, provenance, report, resources, state
from qwen_harness.cancel import Budget, CancelToken, Stopped
from qwen_harness.catalog import load_catalog
from qwen_harness.config import DEFAULT_SPEC, JobSpec, SpecError, parse_spec, spec_to_json
from qwen_harness.job import JobContext, JobResult, check_ready, open_database, pick_agent, run_job
from qwen_harness.jsontypes import Json, JsonObject
from qwen_harness.llm import Progress
from qwen_harness.measurement.telemetry import recording
from qwen_harness.providers import make_chat_client
from qwen_harness.session import visible_files
from qwen_harness.trace import Trace, pretty
from qwen_harness.workspace import Workspace

log = logging.getLogger(__name__)

type RunStatus = Literal["queued", "running", "done", "failed", "blocked", "stopped", "interrupted"]

ACTIVE: tuple[RunStatus, ...] = ("queued", "running")
CHART_TYPES = (".png", ".jpg", ".jpeg", ".svg", ".gif", ".webp")
LIVE_TAIL = 1500


class RunNotFound(LookupError):
    pass


class RunConflict(RuntimeError):
    pass


@dataclass(frozen=True)
class Run:
    id: str
    status: RunStatus
    created: float
    started: float | None
    ended: float | None
    message: str
    spec: JsonObject
    results: list[JsonObject]


@dataclass(frozen=True)
class LiveText:
    node: str
    thinking: str
    content: str
    chunks: int


class RunManager:
    def __init__(self, project: Path, data: Path) -> None:
        self._project = project
        self._folder = data / "runs"
        self._folder.mkdir(parents=True, exist_ok=True)
        self._lock_file = (data / "lock").open("w")
        try:
            fcntl.flock(self._lock_file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise RunConflict(f"another qwen-harness is already using {data}") from error
        self._lock = threading.Lock()
        self._queue: queue.Queue[str] = queue.Queue()
        self._tokens: dict[str, CancelToken] = {}
        self._budgets: dict[str, Budget] = {}
        self._started_monotonic: dict[str, float] = {}
        self._live: dict[str, LiveText] = {}
        self._resuming: set[str] = set()
        self._runs = self._load()
        threading.Thread(target=self._work, name="runs", daemon=True).start()

    def _load(self) -> dict[str, Run]:
        runs: dict[str, Run] = {}
        for path in sorted(self._folder.glob("*/run.json")):
            try:
                run = Run(**json.loads(path.read_text(encoding="utf-8")))
                if run.id != path.parent.name or not isinstance(run.spec, dict) or not isinstance(run.created, (float, int)):
                    raise ValueError("Run metadata does not match its folder or schema")
                if run.status in ACTIVE:
                    run = replace(run, status="interrupted", ended=time.time(), message="The app was closed while this ran.")
                    Trace(self.trace_path(run.id)).close_running("stopped", "The app was closed while this ran.")
                    self._save(run)
            except (ValueError, TypeError, OSError) as error:
                log.exception("Cannot load saved run", extra={"run_path": str(path), "reason": str(error)})
                continue
            runs[run.id] = run
        return runs

    def _save(self, run: Run) -> None:
        path = self._folder / run.id / "run.json"
        temporary = path.with_suffix(".tmp")
        temporary.write_text(json.dumps(asdict(run)), encoding="utf-8")
        os.replace(temporary, path)

    def _update(self, run: Run) -> None:
        with self._lock:
            self._save(run)
            self._runs[run.id] = run

    def trace_path(self, run_id: str) -> Path:
        return self._folder / run_id / "trace.jsonl"

    def _secret_path(self, run_id: str) -> Path:
        return self._folder / run_id / "secret.json"

    def _write_secret(self, run_id: str, api_key: str) -> None:
        path = self._secret_path(run_id)
        path.write_text(json.dumps({"api_key": api_key}), encoding="utf-8")
        try:
            os.chmod(path, 0o600)
        except OSError:
            log.warning("could not restrict permissions on the provider secret", extra={"run_id": run_id})

    def _api_key(self, run_id: str) -> str:
        path = self._secret_path(run_id)
        if not path.is_file():
            return ""
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return ""
        return str(data.get("api_key", "")) if isinstance(data, dict) else ""

    def workspace(self, run_id: str) -> Workspace:
        self.get(run_id)
        return Workspace(root=self._folder / run_id / "work", commands=None, internet=True)

    def get(self, run_id: str) -> Run:
        with self._lock:
            if run_id not in self._runs:
                raise RunNotFound(f"there is no run {run_id!r}")
            return self._runs[run_id]

    def all(self) -> list[Run]:
        with self._lock:
            return sorted(self._runs.values(), key=lambda run: run.created, reverse=True)

    def live(self, run_id: str) -> LiveText | None:
        return self._live.get(run_id)

    def files(self, run_id: str) -> list[JsonObject]:
        workspace = self.workspace(run_id)
        return [
            {
                "path": workspace.display(path),
                "size": path.stat().st_size,
                "chart": path.suffix.lower() in CHART_TYPES,
                "changed": path.stat().st_mtime,
            }
            for path in visible_files(workspace.root.resolve())
        ]

    def report_pdf(self, run_id: str, lang: str) -> bytes:
        """Render one monolingual PDF (lang: en or ar) from the agent-filled /work/report.json and its proof files."""
        run = self.get(run_id)
        workspace = self.workspace(run_id)
        root = workspace.root.resolve()
        report_obj: object = None
        report_json = root / "report.json"
        if report_json.is_file():
            try:
                report_obj = json.loads(report_json.read_text(encoding="utf-8"))
            except (ValueError, OSError):
                report_obj = None
        pocs: dict[str, str] = {}
        images: dict[str, str] = {}
        for path in visible_files(root):
            relpath = workspace.display(path).removeprefix("/work/")
            suffix = path.suffix.lower()
            if suffix in (".sh", ".py", ".txt", ".http"):
                pocs[relpath] = path.read_text(encoding="utf-8", errors="replace")[:20_000]
            elif suffix in report.SCREENSHOT_SUFFIXES and path.stat().st_size <= 8_000_000:
                images[relpath] = report.file_data_uri(path)
        result = run.results[-1] if run.results else {}
        date = time.strftime("%Y-%m-%d", time.localtime(run.started or run.created))
        data = report.data_from_report_json(report_obj, result, pocs, images, date, report.logo_data_uri())
        return report.generate(data, lang)

    def create(self, raw: Json) -> Run:
        catalog = load_catalog(self._project)
        # An OpenAI-compatible provider's key arrives with the request but is never part of the spec: it is kept in a
        # per-run secret file, out of run.json, the provenance manifest, the logs and every API response.
        api_key = ""
        if isinstance(raw, dict) and raw.get("api_key") is not None:
            api_key = str(raw["api_key"])
            raw = {key: value for key, value in raw.items() if key != "api_key"}
        name = raw.get("agent", DEFAULT_SPEC["agent"]) if isinstance(raw, dict) else DEFAULT_SPEC["agent"]
        agent = pick_agent(catalog, str(name))
        spec = parse_spec(raw, agent.settings)
        check_ready(catalog, spec)
        created = time.time()
        run_id = f"{time.strftime('%Y%m%d-%H%M%S', time.localtime(created))}-{uuid.uuid4().hex[:6]}"
        (self._folder / run_id / "work").mkdir(parents=True)
        if api_key and spec.provider == "openai":
            self._write_secret(run_id, api_key)
        provenance.write(
            self._folder / run_id, self._project, run_id, created, spec,
            cast(JsonObject, raw), agent.settings, agent.checks,
        )
        run = Run(
            id=run_id,
            status="queued",
            created=created,
            started=None,
            ended=None,
            message="",
            spec=spec_to_json(spec),
            results=[],
        )
        request = "\n\n".join(spec.steps) if len(spec.steps) == 1 else "\n".join(
            f"{index}. {step}" for index, step in enumerate(spec.steps, 1)
        )  # fmt: skip
        settings = pretty({key: value for key, value in run.spec.items() if key != "steps"})
        Trace(self.trace_path(run_id)).note("trigger", "You pressed Start", (), request, f"{agent.title}\n{settings}")
        self._enqueue(run)
        return run

    def _enqueue(self, run: Run) -> None:
        with self._lock:
            waiting = [other for other in self._runs.values() if other.status in ACTIVE and other.id != run.id]
            trace = Trace(self.trace_path(run.id))
            if waiting:
                title = f"Waiting for {len(waiting)} other job{'s' if len(waiting) > 1 else ''}"
                trace.open("setup", title, trace.last_id(), "Jobs run one at a time because they share the model.", {})
            self._tokens[run.id] = CancelToken()
            self._budgets[run.id] = Budget(None)
            self._save(run)
            self._runs[run.id] = run
        self._queue.put(run.id)

    def stop(self, run_id: str) -> Run:
        run = self.get(run_id)
        if run.status not in ACTIVE:
            raise RunConflict("this run is not active")
        self._tokens[run_id].cancel()
        return run

    def set_minutes(self, run_id: str, minutes: int | None) -> Run:
        run = self.get(run_id)
        if run.status not in ACTIVE:
            raise RunConflict("this run is not active")
        updated = replace(run, spec={**run.spec, "max_minutes": minutes})
        self._update(updated)
        budget = self._budgets.get(run_id)
        anchor = self._started_monotonic.get(run_id)
        if budget is not None and anchor is not None:
            budget.move_to(None if minutes is None else anchor + job.SECONDS_PER_MINUTE * minutes)
        return updated

    def resume(self, run_id: str, answer: str) -> Run:
        with self._lock:
            if run_id in self._resuming:
                raise RunConflict("this run is already resuming")
            self._resuming.add(run_id)
        try:
            return self._resume_reserved(run_id, answer)
        finally:
            with self._lock:
                self._resuming.remove(run_id)

    def _resume_reserved(self, run_id: str, answer: str) -> Run:
        run = self.get(run_id)
        if run.status in ACTIVE:
            raise RunConflict("this run is already active")
        if run.status == "done":
            raise RunConflict("this run is already finished")
        self._check_drift(run)
        database = state.connect(self._folder / run_id / "state.db")
        try:
            state.reopen(database, answer)
            state.note_resume(database)
        finally:
            database.close()
        trace = Trace(self.trace_path(run_id))
        trace.note("trigger", "You pressed Continue", trace.last_id(), answer, "")
        queued = replace(run, status="queued", ended=None, message="")
        self._enqueue(queued)
        return queued

    def _check_drift(self, run: Run) -> None:
        """Compare the environment now against the run's manifest. 'warn' records what changed and continues;
        'strict' refuses the resume so a changed run cannot be mistaken for a controlled continuation."""
        stored = provenance.read(self._folder / run.id)
        if stored is None:
            return
        spec = parse_spec(run.spec, {})
        agent = pick_agent(load_catalog(self._project), spec.agent)
        current = provenance.build(self._project, run.id, run.created, spec, run.spec, agent.settings, agent.checks)
        changes = provenance.drift(stored, current)
        if not changes:
            return
        listed = ", ".join(changes)
        if spec.drift_policy == "strict":
            raise RunConflict(f"this run will not continue under the strict drift policy: {listed} changed since it started")
        trace = Trace(self.trace_path(run.id))
        trace.note("setup", "The environment changed since this run started", trace.last_id(),
                   f"Changed: {listed}.", "Continuing anyway because the drift policy is 'warn'.")

    def _work(self) -> None:
        while True:
            run_id = self._queue.get()
            try:
                self._execute(self.get(run_id))
            # The worker thread must outlive any single job, or every later job would wait forever.
            except Exception:
                log.exception("run bookkeeping failed", extra={"run_id": run_id})
                with self._lock:
                    current = self._runs[run_id]
                    if current.status in ACTIVE:
                        interrupted = replace(current, status="interrupted", ended=time.time(),
                                              message="Run bookkeeping failed. Check server logs and storage before continuing.")
                        self._runs[run_id] = interrupted
                        try:
                            self._save(interrupted)
                        except OSError:
                            log.exception("Cannot persist interruption", extra={"run_id": run_id})
            finally:
                self._live.pop(run_id, None)
                self._started_monotonic.pop(run_id, None)
                self._queue.task_done()

    def _execute(self, queued: Run) -> None:
        token = self._tokens[queued.id]
        trace = Trace(self.trace_path(queued.id))
        trace.close_running("ok", "It is this job's turn.")
        # Wall clock for display; a monotonic anchor measures elapsed time and the job deadline unharmed by
        # system-clock adjustments. A resume gets a fresh anchor, which is what Continue's fresh clock means.
        self._started_monotonic[queued.id] = time.monotonic()
        run = replace(queued, status="running", started=time.time())
        self._update(run)
        status: RunStatus
        message, results = "", run.results
        try:
            token.check()
            with recording(self._folder / run.id):
                result = self._run_job(run, parse_spec(run.spec, {}), trace, token)
            status, message = result.status, result.message
            results = list(result.results)
        except Stopped:
            status, message = "stopped", "You stopped this run. Press Continue to pick it up again."
            trace.close_running("stopped", "Stopped here.")
            trace.note("finish", "Stopped", trace.last_id(), "", message)
        # Whatever went wrong, the page must show it and the run must be resumable.
        except Exception as error:
            log.exception("run failed", extra={"run_id": run.id})
            detail = str(error) if isinstance(error, (SpecError, RuntimeError)) else f"{type(error).__name__}: {error}"
            status, message = "interrupted", f"{detail}\nProgress is saved. Fix the cause and press Continue."
            trace.close_running("problem", detail)
            node = trace.open("finish", "Something went wrong", trace.last_id(), "", {})
            trace.close(node, "problem", "Something went wrong", message, {})
        self._update(replace(run, status=status, message=message, results=results, ended=time.time()))

    def _run_job(self, run: Run, spec: JobSpec, trace: Trace, token: CancelToken) -> JobResult:
        catalog = load_catalog(self._project)
        check_ready(catalog, spec)
        step_db = open_database(self._folder / run.id)
        budget = self._budgets[run.id]
        anchor = self._started_monotonic[run.id]
        minutes = spec.max_minutes
        budget.move_to(None if minutes is None else anchor + job.SECONDS_PER_MINUTE * minutes)

        def live(node: str, progress: Progress) -> None:
            self._live[run.id] = LiveText(
                node=node,
                thinking=progress.thinking[-LIVE_TAIL:],
                content=progress.content[-LIVE_TAIL:],
                chunks=progress.chunks,
            )

        api_key = self._api_key(run.id)
        try:
            return run_job(
                JobContext(
                    run_id=run.id,
                    created=cast(float, run.started),
                    spec=spec,
                    catalog=catalog,
                    agent=pick_agent(catalog, spec.agent),
                    started=cast(float, run.started),
                    started_monotonic=anchor,
                    client=make_chat_client(spec.provider, spec.base_url, api_key),
                    api_key=api_key,
                    db=step_db,
                    workspace=self.workspace(run.id),
                    trace=trace,
                    cancel=token,
                    budget=budget,
                    live=live,
                )
            )
        finally:
            step_db.close()
            # Resources a plugin opened for this job (browser, HTTP session, OOB listeners) are freed here,
            # whether the job finished, was stopped or raised, so nothing leaks across the long-lived server.
            resources.close(str((self._folder / run.id / "work").resolve()))
