import json
import sqlite3
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Optional

from qwen_harness import context, memory, reflect, state
from qwen_harness.config import Config
from qwen_harness.graph import Graph
from qwen_harness.llm import ChatReply, OllamaClient
from qwen_harness.registry import Registry, Tool
from qwen_harness.trace import Tracer

HANDOFF_PROMPT = (
    "Stop calling tools. Write a handoff for a new session that has no memory of this one: "
    "what is confirmed (with file paths and exact values), what failed and why, and the next concrete action. "
    "Keep it short enough to paste into the next session's brief."
)


@dataclass(frozen=True)
class Session:
    finished: bool
    text: str
    steps: int
    tokens: int
    tool_calls: int
    ended_reason: str


def _tool_specs(registry: Registry, allowed: Optional[list[str]]) -> list[dict]:
    return registry.tool_specs(allowed)


def _offload(text: str, path: Path, limit: int) -> str:
    if limit <= 0 or len(text) <= limit:
        return text
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    half = max(limit // 2, 1)
    return f"{text[:half]}\n[{len(text) - limit} characters omitted, full output: {path}]\n{text[-half:]}"


def _run_single_tool(tools: dict[str, Tool], call: dict) -> tuple[str, bool]:
    name = call.get("function", {}).get("name", "")
    if name not in tools:
        available = ", ".join(sorted(tools)) or "(none)"
        return f"Error: unknown tool {name!r}. Available: {available}", False
    try:
        arguments = json.loads(call["function"].get("arguments") or "{}")
    except json.JSONDecodeError as error:
        return f"Error: arguments were not valid JSON ({error}). Fix and retry.", False
    if not isinstance(arguments, dict):
        return "Error: arguments must be a JSON object (a dict). Fix and retry.", False
    try:
        result = tools[name].run(**arguments)
    except TypeError as error:
        return f"Error: bad arguments for {name}: {error}. Check the schema and retry.", False
    except Exception as error:
        return f"Error: {type(error).__name__}: {error}. Fix the inputs and try again.", False
    if tools[name].returns_json:
        return json.dumps(result, default=str), True
    return result if isinstance(result, str) else str(result), True


def run_session(
    config: Config,
    chat: Callable[[list[dict], Optional[list[dict]]], ChatReply],
    registry: Registry,
    system: str,
    brief: str,
    work_dir: Path,
    tracer: Tracer,
    task_id: Optional[int] = None,
    state_db: Optional[sqlite3.Connection] = None,
    memory_db: Optional[sqlite3.Connection] = None,
    allowed_tools: Optional[list[str]] = None,
    shrink: Callable = context.mask_then_compact,
    response_format: Optional[dict] = None,
) -> Session:
    work_dir = Path(work_dir)
    work_dir.mkdir(parents=True, exist_ok=True)
    limits = config.limits
    checkpoint = config.checkpoint
    tools = registry.tools(allowed_tools)
    specs = _tool_specs(registry, allowed_tools)

    output_limit = min(max(config.context_window // 16, 1000), 30_000)
    messages: list[dict] = [
        {"role": "system", "content": system},
        {"role": "user", "content": brief},
    ]
    tracer.event(
        "session.start",
        task_id=task_id,
        tools=sorted(tools),
        system_preview=system[:4000],
        brief=brief[:4000],
        brief_chars=len(brief),
    )

    step = 0
    shrinks = 0
    tool_calls_made = 0
    total_tokens = 0
    deadline = time.monotonic() + limits.request_timeout_seconds if limits.request_timeout_seconds else None

    def chat_with_format(msgs: list[dict], tool_specs: Optional[list[dict]]) -> ChatReply:
        return chat(msgs, tool_specs)

    while True:
        step += 1
        if limits.max_steps_per_session is not None and step > limits.max_steps_per_session:
            ended_reason = "max_steps_per_session"
            break
        if deadline is not None and time.monotonic() > deadline:
            ended_reason = "timeout"
            break

        with tracer.span("llm.call", task_id=task_id, step=step) as record:
            reply = chat(messages, specs)
            record["prompt_tokens"] = reply.prompt_tokens
            record["completion_tokens"] = reply.completion_tokens
            record["latency_seconds"] = reply.latency_seconds
            record["content_preview"] = (reply.message.get("content") or "")[:4000]
            record["tool_calls"] = [
                {
                    "id": call.get("id"),
                    "name": call.get("function", {}).get("name"),
                    "arguments": call.get("function", {}).get("arguments"),
                }
                for call in (reply.message.get("tool_calls") or [])
            ]
        total_tokens = reply.total_tokens
        messages.append(reply.message)

        calls = reply.message.get("tool_calls") or []
        if not calls:
            ended_reason = "final_message"
            tracer.event("session.final_message", task_id=task_id, step=step, chars=len(reply.message.get("content") or ""))
            text = reply.message.get("content") or ""
            if checkpoint.enabled and state_db is not None and task_id is not None:
                state.save_checkpoint(state_db, task_id, step, messages, total_tokens, checkpoint.keep_last)
            if config.reflect_enabled and config.reflect_on_session_end:
                _try_reflect(chat, messages, specs, memory_db, config, tracer, task_id, step, work_dir)
            return Session(True, text, step, total_tokens, tool_calls_made, ended_reason)

        if limits.max_tool_calls_per_turn is not None and len(calls) > limits.max_tool_calls_per_turn:
            calls = calls[: limits.max_tool_calls_per_turn]
            tracer.event(
                "tools.capped",
                task_id=task_id,
                step=step,
                cap=limits.max_tool_calls_per_turn,
                dropped=len(reply.message.get("tool_calls") or []) - len(calls),
            )

        for index, call in enumerate(calls):
            tool_calls_made += 1
            tool_name = call.get("function", {}).get("name", "")
            raw_arguments = call.get("function", {}).get("arguments", "")
            with tracer.span(
                "tool.call",
                task_id=task_id,
                step=step,
                tool=tool_name,
                arguments=raw_arguments[:4000] if isinstance(raw_arguments, str) else str(raw_arguments)[:4000],
            ) as record:
                raw_output, succeeded = _run_single_tool(tools, call)
                record["ok"] = succeeded
                record["output_chars"] = len(raw_output)
                record["output_preview"] = raw_output[:4000]
            offload_path = work_dir / f"step-{step:04d}-call-{index}.txt"
            content = _offload(raw_output, offload_path, output_limit)
            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": call.get("id", f"call_{step}_{index}"),
                    "name": tool_name,
                    "content": content,
                }
            )

        if (
            config.reflect_enabled
            and config.reflect_every_n_steps
            and step % config.reflect_every_n_steps == 0
        ):
            _try_reflect(chat, messages, specs, memory_db, config, tracer, task_id, step, work_dir)

        if checkpoint.enabled and state_db is not None and task_id is not None and step % checkpoint.every_n_steps == 0:
            with tracer.span("checkpoint", task_id=task_id, step=step):
                state.save_checkpoint(state_db, task_id, step, messages, total_tokens, checkpoint.keep_last)

        if total_tokens >= config.context_fill_trigger * config.context_window:
            if limits.max_shrinks_per_session is not None and shrinks >= limits.max_shrinks_per_session:
                ended_reason = "max_shrinks_per_session"
                break
            with tracer.span("context.shrink", task_id=task_id, step=step, before=context.size(messages)) as record:
                archive_path = work_dir / f"context-{step:04d}.jsonl"
                smaller = shrink(chat_with_format, messages, specs, archive_path)
                record["after"] = context.size(smaller) if smaller else None
            if smaller is None or context.size(smaller) > context.SHRINK * context.size(messages):
                ended_reason = "shrink_ineffective"
                break
            messages = smaller
            shrinks += 1

    messages.append({"role": "user", "content": HANDOFF_PROMPT})
    with tracer.span("llm.handoff", task_id=task_id, step=step):
        reply = chat(messages, specs)
    tracer.event("session.ended", task_id=task_id, step=step, reason=ended_reason, tokens=reply.total_tokens)
    if config.reflect_enabled and config.reflect_on_session_end:
        _try_reflect(chat, messages, specs, memory_db, config, tracer, task_id, step, work_dir)
    return Session(False, reply.message.get("content") or "", step + 1, reply.total_tokens, tool_calls_made, ended_reason)


def _try_reflect(
    chat: Callable,
    messages: list[dict],
    specs: list[dict],
    memory_db: Optional[sqlite3.Connection],
    config: Config,
    tracer: Tracer,
    task_id: Optional[int],
    step: int,
    work_dir: Path,
) -> None:
    source = f"task:{task_id}:step:{step}"
    with tracer.span("reflect", task_id=task_id, step=step) as record:
        result = reflect.reflect(
            chat=chat,
            messages=messages,
            specs=specs,
            memory_db=memory_db,
            scope=f"task:{task_id}" if task_id is not None else "global",
            session_source=source,
        )
        record["parsed"] = result is not None
    if result is not None:
        reflect.write_reflection_log(work_dir / "reflections.jsonl", task_id or 0, step, result)


def build_brief(
    state_db: sqlite3.Connection,
    goal: str,
    task: sqlite3.Row,
    lessons: tuple[str, ...] = (),
) -> str:
    facts = [f"- {row['content']} (evidence: {row['evidence']})" for row in state.linked_facts(state_db, task["id"])]
    notes = [f"- {note}" for note in state.failed_notes(state_db, task["id"])]
    parts = [f"Goal: {goal}", f"Task: {task['content']}"]
    if facts:
        parts.append("Verified facts:\n" + "\n".join(facts))
    if lessons:
        parts.append("Lessons from earlier jobs (confirm before relying on them):\n" + "\n".join(f"- {text}" for text in lessons))
    if notes:
        parts.append("Earlier attempts that did not pass:\n" + "\n".join(notes))
    return "\n\n".join(parts)


def run_job(
    config: Config,
    registry: Registry,
    system: str,
    goal: str,
    verify: Callable[[sqlite3.Row, str], tuple[bool, Optional[str]]],
    tasks: Optional[list[str]] = None,
    recall_scope: Optional[str] = None,
) -> dict[str, Any]:
    """Drive a multi-task job through the graph. Each task is a fresh session
    that reads verified facts from the evidence graph and lessons from memory."""
    work_dir = config.resolved_work_dir()
    run_id = time.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:6]
    tracer = Tracer(work_dir / config.trace_file, run_id=run_id)
    tracer.event(
        "job.start",
        run_id=run_id,
        goal=goal,
        model=config.model,
        tasks=list(tasks) if tasks else [],
        context_window=config.context_window,
        max_output_tokens=config.max_output_tokens,
        work_dir=str(work_dir),
    )

    tracer.event(
        "registry.loaded",
        tools=sorted(registry.tools().keys()),
        skills=sorted(registry.skills().keys()),
    )

    tracer.event(
        "llm.connect",
        base_url=config.base_url,
        model=config.model,
        timeout_seconds=config.limits.request_timeout_seconds,
    )
    client = OllamaClient(
        base_url=config.base_url,
        model=config.model,
        context_window=config.context_window,
        max_output_tokens=config.max_output_tokens,
        temperature=config.temperature,
        timeout_seconds=config.limits.request_timeout_seconds,
    )

    response_format: Optional[dict] = None
    if config.structured_output:
        response_format = (
            {"type": "json_schema", "schema": config.json_schema}
            if config.json_schema
            else {"type": "json_object"}
        )

    def chat(messages: list[dict], tool_specs: Optional[list[dict]]) -> ChatReply:
        return client.chat(messages, tool_specs, response_format=response_format)

    state_db = state.connect(work_dir / config.state_db)
    tracer.event("state.ready", path=str(work_dir / config.state_db))
    memory_db = memory.connect(work_dir / config.memory_db)
    tracer.event("memory.ready", path=str(work_dir / config.memory_db))
    state.recover(state_db, config.limits.max_attempts_per_task)
    if tasks:
        for text in tasks:
            state.add_task(state_db, text)
        tracer.event("tasks.queued", count=len(tasks), tasks=list(tasks))

    def pick(loop_state: dict) -> dict:
        row = state.claim_next(state_db)
        return {"task": dict(row) if row else None, "task_row": row}

    def act(loop_state: dict) -> dict:
        task_row = loop_state["task_row"]
        task = loop_state["task"]
        lessons_rows = memory.recall(memory_db, recall_scope or "global", task["content"], limit=3) if recall_scope else []
        lessons = tuple(row["content"] for row in lessons_rows)
        task_workspace = work_dir / f"task-{task['id']}-attempt-{task['attempts']}"
        brief = build_brief(state_db, goal, task_row, lessons)
        composed_system = registry.compose_system_prompt(system, list(config.use_skills) or None)
        session = run_session(
            config=config,
            chat=chat,
            registry=registry,
            system=composed_system,
            brief=brief,
            work_dir=task_workspace,
            tracer=tracer,
            task_id=task["id"],
            state_db=state_db,
            memory_db=memory_db,
        )
        return {"session": session, "lesson_ids": [row["id"] for row in lessons_rows]}

    def check(loop_state: dict) -> dict:
        task_row = loop_state["task_row"]
        session: Session = loop_state["session"]
        passed, evidence = verify(task_row, session.text) if session.finished else (False, None)
        state.close(
            state_db,
            task_row,
            passed,
            session.text,
            evidence,
            session.steps,
            session.tokens,
            config.limits.max_attempts_per_task,
        )
        if loop_state.get("lesson_ids"):
            memory.feedback(memory_db, loop_state["lesson_ids"], passed)
        tracer.event(
            "task.closed",
            task_id=task_row["id"],
            passed=passed,
            steps=session.steps,
            tokens=session.tokens,
            reason=session.ended_reason,
        )
        return {"session_count": loop_state.get("session_count", 0) + 1}

    def done(loop_state: dict) -> dict:
        return {}

    graph = (
        Graph()
        .add_node("pick", pick)
        .add_node("act", act)
        .add_node("check", check)
        .add_node("done", done)
        .set_entry("pick")
        .add_conditional("pick", lambda s: "act" if s.get("task") else "done")
        .add_edge("act", "check")
        .add_conditional(
            "check",
            lambda s: "done"
            if (
                config.limits.max_sessions_per_job is not None
                and s.get("session_count", 0) >= config.limits.max_sessions_per_job
            )
            else "pick",
        )
        .add_edge("done", "__end__")
    )

    graph.run({"session_count": 0}, recursion_limit=10_000_000, on_step=lambda name, s: tracer.event("graph.step", node=name))

    summary = state.task_summary(state_db)
    tracer.event("job.end", run_id=run_id, summary=summary)
    return {"run_id": run_id, "trace": str(tracer.path), "summary": summary}
