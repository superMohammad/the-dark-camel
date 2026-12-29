"""The workflow graph of a job: pick -> work -> pick ... -> done."""

import sqlite3
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path
from typing import Literal, cast

from qwen_harness import state
from qwen_harness.agents import Agent
from qwen_harness.cancel import Budget, CancelToken
from qwen_harness.catalog import Catalog, Tool, ToolContext
from qwen_harness.config import JobSpec, SpecError
from qwen_harness.jsontypes import JsonObject
from qwen_harness.llm import OllamaError
from qwen_harness.prompts import WORKFLOW_PROMPTS, fill
from qwen_harness.providers import ChatClient, backend_health
from qwen_harness.session import (
    Live,
    Outcome,
    SessionSetup,
    SessionState,
    new_state,
    next_task,
    run_session,
    start_over,
    state_from_json,
    state_to_json,
)
from qwen_harness.sweeps import expand_steps
from qwen_harness.trace import Trace, pretty
from qwen_harness.workspace import Workspace

SECONDS_PER_MINUTE = 60

NOTE_TITLES: dict[state.NoteKind, str] = {
    "failed": "An attempt did not work. Take a different approach:",
    "blocked": "You reported that you were blocked:",
    "answer": "The person answered:",
}

type Phase = Literal["pick", "work", "done"]


@dataclass(frozen=True)
class JobContext:
    run_id: str
    created: float
    spec: JobSpec
    catalog: Catalog
    agent: Agent
    started: float  # wall-clock epoch, for display only
    started_monotonic: float  # monotonic anchor, for elapsed time and the job deadline
    client: ChatClient
    api_key: str  # for an OpenAI-compatible provider; empty for Ollama. Never persisted to the run or provenance.
    db: sqlite3.Connection
    workspace: Workspace
    trace: Trace
    cancel: CancelToken
    budget: Budget
    live: Live


@dataclass(frozen=True)
class JobState:
    step: state.Step | None
    outcome: Outcome | None
    parents: tuple[str, ...]


@dataclass(frozen=True)
class JobResult:
    status: Literal["done", "failed", "blocked"]
    results: tuple[JsonObject, ...]
    message: str


def pick_agent(catalog: Catalog, name: str) -> Agent:
    if name not in catalog.agents:
        broken = [problem for problem in catalog.problems if problem.startswith(f"agents/{name}.md")]
        raise SpecError("\n".join(broken) or f"there is no agent {name!r}. Available: {', '.join(catalog.agents)}")
    return catalog.agents[name]


def check_ready(catalog: Catalog, spec: JobSpec) -> None:
    """Everything a job needs from the files is checked before it starts."""
    missing = [name for name in WORKFLOW_PROMPTS if name not in catalog.prompts]
    if missing:
        raise SpecError(f"files need attention in prompts/: {', '.join(missing)}")
    unknown = sorted(set(spec.disabled_tools) - set(catalog.tools))
    if unknown:
        raise SpecError(f"unknown tools in disabled_tools: {', '.join(unknown)}")


def skill_tool(catalog: Catalog) -> Tool:
    def read_skill(arguments: JsonObject, context: ToolContext) -> str:
        return catalog.skills[str(arguments["name"])].body

    return Tool(
        name="read_skill",
        title="Read know-how",
        description="Read one of the know-how guides listed in your instructions.",
        parameters={
            "type": "object",
            "additionalProperties": False,
            "required": ["name"],
            "properties": {"name": {"enum": list(catalog.skills)}},
        },
        run=read_skill,
    )


def system_prompt(job: JobContext) -> str:
    loaded = [job.catalog.skills[name] for name in job.agent.skills]
    others = [skill for name, skill in job.catalog.skills.items() if name not in job.agent.skills]
    rules = fill(
        job.catalog.prompts["rules"],
        {
            "today": datetime.fromtimestamp(job.created).strftime("%A %d %B %Y"),
            "skill_index": "\n".join(f"- {skill.name}: {skill.description}" for skill in others) or "(none)",
        },
    )
    guides = [f"# How to do this kind of work: {skill.name}\n{skill.body}" for skill in loaded]
    return "\n\n".join([job.agent.prompt, *guides, rules])


def build_brief(job: JobContext, step: state.Step) -> str:
    steps = state.steps(job.db)
    earlier = [f"Step {item.id}: {item.content}\n{pretty(item.result)}" for item in steps if item.id < step.id]
    return fill(
        job.catalog.prompts["brief"],
        {
            "goal": job.spec.goal or "Do the task below well.",
            "task": step.content,
            "position": f"step {step.id} of {len(steps)}",
            "earlier_results": "\n\n".join(earlier) or "(none)",
            "notes": "\n\n".join(f"{NOTE_TITLES[note.kind]}\n{note.text}" for note in state.notes(job.db, step.id)) or "(none)",
        },
    )


def _tools(job: JobContext) -> dict[str, Tool]:
    enabled = {
        name: tool for name, tool in job.catalog.tools.items()
        if name not in job.spec.disabled_tools and (job.agent.tools is None or name in job.agent.tools)
    }  # fmt: skip
    return {**enabled, "read_skill": skill_tool(job.catalog)} if job.catalog.skills else enabled


def _setup(job: JobContext, step: state.Step) -> SessionSetup:
    return SessionSetup(
        spec=job.spec,
        client=job.client,
        tools=_tools(job),
        prompts=job.catalog.prompts,
        result_schema=job.agent.result_schema,
        checks=tuple(job.catalog.checks[name] for name in job.agent.checks),
        workspace=replace(job.workspace, commands=job.agent.commands, internet=job.agent.internet,
                          readonly_paths=job.agent.readonly_paths),
        check_workspace=job.workspace,
        started=job.started,
        started_monotonic=job.started_monotonic,
        budget=job.budget,
        trace=job.trace,
        cancel=job.cancel,
        live=job.live,
        label=str(step.id),
        save=lambda session: state.save_progress(job.db, state_to_json(session)),
        account=lambda input_tokens, output_tokens, aux, retries, seconds: state.add_usage(
            job.db, input_tokens, output_tokens, aux, retries, seconds
        ),
    )


def _pick(job: JobContext, current: JobState) -> tuple[Phase, JobState]:
    step = state.claim_next(job.db)
    if step is None:
        return "done", current
    return "work", JobState(step=step, outcome=None, parents=current.parents)


def _start_session(job: JobContext, step: state.Step, current: JobState) -> SessionState:
    saved = state.load_conversation(job.db)
    if saved is not None and not saved.between_tasks:
        node = job.trace.note("task", "Continuing where it stopped", current.parents, step.content, "Progress was saved.")
        return replace(state_from_json(saved.session), parents=(node,), wrapping_up=False)
    brief = build_brief(job, step)
    total = len(state.steps(job.db))
    name = "The task" if total == 1 else f"Step {step.id} of {total}"
    title = name if step.attempts == 1 else f"{name}, attempt {step.attempts}"
    node = job.trace.note("task", title, current.parents, brief, "")
    if saved is not None:
        previous = state_from_json(saved.session)
        notes = state.notes(job.db, step.id)
        if notes and notes[-1].kind == "failed":
            return start_over(_setup(job, step), previous, brief, (node,))
        return next_task(previous, brief, (node,))
    return new_state(system_prompt(job), brief, (), (node,))


def _work(job: JobContext, current: JobState) -> tuple[Phase, JobState]:
    step = cast(state.Step, current.step)
    session = _start_session(job, step, current)
    outcome = run_session(_setup(job, step), session)
    conversation = state_to_json(outcome.state)
    if outcome.kind == "out_of_time":
        # Nothing is settled: Continue picks up exactly here with a new clock.
        return "done", replace(current, outcome=outcome, parents=outcome.state.parents)
    if outcome.kind == "accepted" and outcome.result is not None:
        state.finish(job.db, step.id, outcome.result, conversation, "disputed" if outcome.disputed else "verified")
    elif outcome.kind == "blocked":
        state.settle(job.db, step.id, "blocked", "blocked", outcome.text, conversation)
        return "done", replace(current, outcome=outcome, parents=outcome.state.parents)
    else:
        status: state.StepStatus = "failed" if step.attempts >= job.spec.max_attempts else "open"
        state.settle(job.db, step.id, status, "failed", outcome.text, conversation)
        title = "Got stuck, so this attempt was stopped" if outcome.kind == "stuck" else "This attempt did not work"
        node = job.trace.open("check", title, outcome.state.parents, step.content, {})
        job.trace.close(node, "problem", title, outcome.text, {})
    return "pick", replace(current, outcome=outcome, parents=job.trace.last_id())


NODES: dict[Phase, Callable[[JobContext, JobState], tuple[Phase, JobState]]] = {
    "pick": _pick,
    "work": _work,
}


def prepare(job: JobContext, parents: tuple[str, ...]) -> tuple[str, ...]:
    """Show what is loaded and make sure the model is really available."""
    tools = "\n".join(f"• {tool.title} ({name})" for name, tool in sorted(_tools(job).items()))
    skills = ", ".join(job.catalog.skills) or "none"
    kit = job.trace.note("setup", "Packed its tools", parents, f"Know-how available: {skills}", tools)
    node = job.trace.open("setup", "Waking up the model", (kit,), job.spec.model, {})
    health = backend_health(job.spec.provider, job.spec.base_url, job.api_key, job.spec.model)
    # Ollama lists exactly what is installed, so the model must be among them. An OpenAI-compatible provider may
    # not expose /models, so an empty list there is not proof the model is missing — only a listed mismatch is.
    model_listed = any(name.removesuffix(":latest") == job.spec.model.removesuffix(":latest") for name in health.installed)
    available = model_listed or (job.spec.provider == "openai" and not health.installed)
    if not health.reachable or not available:
        reason = "\n".join(health.problems) or f"The model “{job.spec.model}” is not available."
        job.trace.close(node, "problem", "The model is not available", reason, {})
        raise OllamaError(reason, retryable=False)
    notes = [f"Memory window: {job.spec.context_window:,} tokens", *health.facts, *health.problems]
    job.trace.close(node, "ok", "The model is ready", "\n".join(notes), {})
    return (node,)


def run_job(job: JobContext) -> JobResult:
    parents = prepare(job, job.trace.last_id())
    if not state.steps(job.db):
        state.add_steps(job.db, expand_steps(job.spec.steps, job.spec.finding_sweeps))
    phase: Phase = "pick"
    current = JobState(step=None, outcome=None, parents=parents)
    while phase != "done":
        job.cancel.check()
        phase, current = NODES[phase](job, current)
    steps = state.steps(job.db)
    results = tuple(step.result for step in steps if step.result is not None)
    unfinished = next((step for step in steps if step.status not in state.DONE), None)
    if unfinished is None:
        node = job.trace.open("finish", "Finished", current.parents, "", {})
        job.trace.close(node, "ok", "Finished", pretty(results[-1]), {})
        return JobResult(status="done", results=results, message="")
    outcome = cast(Outcome, current.outcome)
    name = f"Step {unfinished.id}" if len(steps) > 1 else "The task"
    title, message = {
        "blocked": ("Needs your help", outcome.text),
        "out_of_time": ("Out of time", f"{outcome.text} Progress is saved. Press Continue to give it the same time again."),
    }.get(outcome.kind, ("Could not finish", f"{name} did not succeed after {unfinished.attempts} attempts. {outcome.text}"))
    node = job.trace.open("finish", title, current.parents, unfinished.content, {})
    job.trace.close(node, "problem", title, message, {})
    return JobResult(status="blocked" if outcome.kind == "blocked" else "failed", results=results, message=message)


def open_database(run_folder: Path) -> sqlite3.Connection:
    return state.connect(run_folder / "state.db")
