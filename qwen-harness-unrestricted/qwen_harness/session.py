"""Works on one step: think, use tools, repeat until the result passes its checks. The conversation outlives the step."""

import hashlib
import json
import re
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import Literal, cast

from qwen_harness import context, guard
from qwen_harness.cancel import Budget, CancelToken, Stopped
from qwen_harness.catalog import Tool, ToolContext
from qwen_harness.checks import Check, CheckContext
from qwen_harness.config import JobSpec, schema_problems
from qwen_harness.guard import Action, Halt
from qwen_harness.jsontypes import JsonObject
from qwen_harness.llm import ChatOptions, HaltWhen, OllamaError, Progress, Reply
from qwen_harness.measurement.telemetry import event
from qwen_harness.messages import Message, ToolCall, from_json, text_message, to_json, tool_message
from qwen_harness.prompts import fill
from qwen_harness.providers import ChatClient
from qwen_harness.trace import NodeStatus, Trace, pretty
from qwen_harness.workspace import SandboxError, Workspace

SUBMIT = "submit_result"
BLOCKED = "report_blocked"
MAX_STALLS = 5
MAX_REJECTIONS = 6
MAX_REVIEW_OBJECTIONS = 2
WRAP_UP_SHARE = 0.9
WRAP_UP_TURNS = 3
SLOW_TURN_MARGIN = 1.5
LAST_CALL_SHARE = 0.2
HALT_CHECK_EVERY = 40
NOTES_CHARS = 24_000
FINGERPRINT_BYTES = 1_000_000
REVIEW_FILE_CHARS = 30_000
REVIEW_TOTAL_CHARS = 60_000
REVIEW_TYPES = (".md", ".txt", ".csv", ".json", ".py", ".c", ".h", ".sh", ".html", ".js", ".sql", ".yaml", ".toml", "")
NO_SUMMARY = "No summary could be written. Read the end of the full conversation file before going on."
_URL = re.compile(r"https?://[^\s\"'<>()\[\]{}|\\`]+")

BLOCKED_SCHEMA: JsonObject = {
    "type": "object",
    "additionalProperties": False,
    "required": ["reason", "tried", "need"],
    "properties": {
        "reason": {"type": "string", "minLength": 1, "description": "What makes the task impossible right now"},
        "tried": {"type": "array", "minItems": 1, "items": {"type": "string"}, "description": "Ways you really tried"},
        "need": {"type": "string", "minLength": 1, "description": "What the person must provide or decide"},
    },
}
SUMMARY_FIELDS = ("finished", "learned", "decisions", "failed_attempts", "current_state", "next_action")
SUMMARY_SCHEMA: JsonObject = {
    "type": "object",
    "additionalProperties": False,
    "required": list(SUMMARY_FIELDS),
    "properties": {name: {"type": "string", "minLength": 1} for name in SUMMARY_FIELDS},
}
REVIEW_SCHEMA: JsonObject = {
    "type": "object",
    "additionalProperties": False,
    "required": ["problems"],
    "properties": {"problems": {"type": "array", "items": {"type": "string"}}},
}

type Live = Callable[[str, Progress], None]


@dataclass(frozen=True)
class SessionState:
    messages: tuple[Message, ...]
    brief: str
    turn: int
    tokens: int
    unseen: int
    stalls: int
    rejections: int
    actions: tuple[Action, ...]
    warned_at: tuple[int, ...]
    act_now: bool
    asked_if_blocked: bool
    wrapping_up: bool
    objections: int
    urls: tuple[str, ...]
    parents: tuple[str, ...]
    trims: int


@dataclass(frozen=True)
class Outcome:
    kind: Literal["accepted", "failed", "stuck", "blocked", "out_of_time"]
    result: JsonObject | None
    text: str
    state: SessionState
    disputed: bool  # only an accepted outcome can be disputed: taken with the reviewer's objections unresolved


@dataclass(frozen=True)
class SessionSetup:
    spec: JobSpec
    client: ChatClient
    tools: dict[str, Tool]
    prompts: Mapping[str, str]
    result_schema: JsonObject
    checks: tuple[Check, ...]
    workspace: Workspace
    check_workspace: Workspace
    budget: Budget
    started: float  # wall-clock epoch of the run, for display only
    started_monotonic: float  # monotonic anchor for the run, for elapsed time and the job deadline
    trace: Trace
    cancel: CancelToken
    live: Live
    label: str
    save: Callable[[SessionState], None]
    account: Callable[[int, int, bool, int, float], None]  # input tokens, output tokens, auxiliary?, retries, seconds


def new_state(system: str, brief: str, urls: tuple[str, ...], parents: tuple[str, ...]) -> SessionState:
    messages = (text_message("system", system), text_message("user", brief))
    return SessionState(
        messages=messages,
        brief=brief,
        turn=0,
        tokens=0,
        unseen=context.characters(messages),
        stalls=0,
        rejections=0,
        actions=(),
        warned_at=(),
        act_now=False,
        asked_if_blocked=False,
        wrapping_up=False,
        objections=0,
        urls=tuple(sorted({*urls, *find_urls(brief)})),
        parents=parents,
        trims=0,
    )


def next_task(previous: SessionState, brief: str, parents: tuple[str, ...]) -> SessionState:
    """The same conversation goes on with a new task, so nothing learned so far is lost."""
    message = text_message("user", brief)
    return replace(
        previous,
        messages=(*previous.messages, message),
        brief=brief,
        turn=0,
        unseen=previous.unseen + context.characters([message]),
        stalls=0,
        rejections=0,
        actions=(),
        warned_at=(),
        act_now=False,
        asked_if_blocked=False,
        wrapping_up=False,
        objections=0,
        urls=tuple(sorted({*previous.urls, *find_urls(brief)})),
        parents=parents,
    )


def state_to_json(state: SessionState) -> JsonObject:
    return cast(JsonObject, {**asdict(state), "messages": [to_json(message) for message in state.messages]})


def state_from_json(raw: JsonObject) -> SessionState:
    fields = {
        **raw,
        "messages": tuple(from_json(message) for message in cast(list[JsonObject], raw["messages"])),
        "urls": tuple(cast(list[str], raw["urls"])),
        "parents": tuple(cast(list[str], raw["parents"])),
        "actions": tuple(Action(**item) for item in cast(list[dict[str, str]], raw["actions"])),
        "warned_at": tuple(cast(list[int], raw["warned_at"])),
    }
    return SessionState(**fields)  # type: ignore[arg-type]


def tool_specs(setup: SessionSetup) -> list[JsonObject]:
    entries: list[tuple[str, str, JsonObject]] = [
        (name, tool.description, tool.parameters) for name, tool in sorted(setup.tools.items())
    ]
    entries.append((SUBMIT, setup.prompts["submit_result"], setup.result_schema))
    entries.append((BLOCKED, setup.prompts["report_blocked"], BLOCKED_SCHEMA))
    return [
        {"type": "function", "function": {"name": name, "description": description, "parameters": parameters}}
        for name, description, parameters in entries
    ]


def normalise_url(url: str) -> str:
    return re.sub(r"^https?://(www\.)?", "", url).split("#")[0].rstrip("/.,;:!?*").lower()


def find_urls(text: str) -> set[str]:
    return {normalise_url(match) for match in _URL.findall(text)}


def result_problems(
    result: JsonObject, schema: JsonObject, workspace: Workspace, urls: Sequence[str]
) -> list[str]:
    problems = schema_problems(result, schema)
    if problems:
        return problems
    for path in cast(list[str], result.get("files", [])):
        try:
            target = workspace.resolve(path)
        except ValueError as error:
            problems.append(str(error))
            continue
        if not target.is_file() or target.stat().st_size == 0:
            problems.append(f"files: {path} does not exist or is empty. Create it, or remove it from the list")
    seen = set(urls)
    for source in cast(list[str], result.get("sources", [])):
        for url in _URL.findall(source):
            if normalise_url(url) not in seen:
                problems.append(f"sources: {url} never appeared in this job. List only addresses you really used")
    return problems


def _options(spec: JobSpec) -> ChatOptions:
    return ChatOptions(
        model=spec.model,
        context_window=spec.context_window,
        max_output_tokens=spec.max_output_tokens,
        whole_model_on_gpu=spec.whole_model_on_gpu,
        temperature=spec.temperature,
        seed=spec.seed,
        timeout_seconds=spec.request_timeout_seconds,
    )


def ask(
    setup: SessionSetup,
    messages: Sequence[Message],
    node: str,
    tools: Sequence[JsonObject],
    schema: JsonObject | None,
    thinking: bool,
    halt_when: HaltWhen,
    aux: bool,
) -> Reply:
    retries = 0

    def on_retry(error: str) -> None:
        nonlocal retries
        retries += 1
        setup.trace.note("setup", "Lost the model for a moment, trying again", (node,), "", error)

    reply = setup.client.chat(
        _options(setup.spec),
        messages,
        tools,
        schema,
        thinking,
        setup.cancel,
        lambda progress: setup.live(node, progress),
        on_retry,
        halt_when,
    )
    setup.account(reply.prompt_tokens, reply.output_tokens, aux, retries, reply.seconds)
    return reply


def never(progress: Progress) -> Halt | None:
    return None


def _halt_rule(limit: int | None) -> HaltWhen:
    def halt(progress: Progress) -> Halt | None:
        if progress.chunks % HALT_CHECK_EVERY:
            return None
        if guard.is_circling(progress.content or progress.thinking):
            return "circling"
        return "overthinking" if limit and not progress.content and progress.chunks > limit else None

    return halt


def _describe_reply(reply: Reply) -> str:
    calls = "\n".join(f"→ {call.name}: {pretty(call.arguments)}" for call in reply.message.tool_calls)
    sections = (("Thinking", reply.message.thinking), ("Says", reply.message.content), ("Decides to use", calls))
    return "\n\n".join(f"{name}\n{text.strip()}" for name, text in sections if text.strip()) or "(an empty reply)"


def _reply_facts(setup: SessionSetup, reply: Reply) -> JsonObject:
    used = reply.prompt_tokens + reply.output_tokens
    if not reply.prompt_tokens:
        return {"words_written": reply.output_tokens, "speed": round(reply.tokens_per_second, 1)}
    return {
        "words_read": reply.prompt_tokens,
        "words_written": reply.output_tokens,
        "speed": round(reply.tokens_per_second, 1),
        "memory_used": round(100 * used / setup.spec.context_window, 1),
    }


def _think(setup: SessionSetup, state: SessionState, specs: Sequence[JsonObject]) -> tuple[Reply, SessionState]:
    last_reply = max((i for i, m in enumerate(state.messages) if m.role == "assistant"), default=-1)
    new_input = "\n\n".join(f"[{m.role}] {m.tool_name}\n{m.content}" for m in state.messages[last_reply + 1 :])
    node = setup.trace.open("think", "Thinking", state.parents, new_input, {"step": setup.label})
    try:
        thinking = setup.spec.thinking and not state.act_now
        reply = ask(setup, state.messages, node, specs, None, thinking, _halt_rule(setup.spec.max_thinking_tokens), False)
    except Stopped:
        setup.trace.close(node, "stopped", "Thinking was stopped", "", {})
        raise
    except OllamaError as error:
        setup.trace.close(node, "problem", "The model did not answer", str(error), {})
        raise
    if reply.halted is not None:
        title = "Thinking went in circles" if reply.halted == "circling" else "Thought for too long"
    elif reply.message.tool_calls:
        count = len(reply.message.tool_calls)
        title = "Decided the next action" if count == 1 else f"Decided {count} next actions"
    else:
        title = "Wrote a reply"
    setup.trace.close(node, "problem" if reply.cut_off or reply.halted else "ok", title, _describe_reply(reply), _reply_facts(setup, reply))
    return reply, replace(
        state,
        messages=(*state.messages, reply.message),
        turn=state.turn + 1,
        tokens=reply.prompt_tokens + reply.output_tokens if reply.prompt_tokens else state.tokens,
        unseen=0 if reply.prompt_tokens else state.unseen,
        act_now=False,
        parents=(node,),
    )


def _run_tool(setup: SessionSetup, call: ToolCall, room: int, key: str) -> tuple[str, bool]:
    tool = setup.tools.get(call.name)
    if tool is None:
        event("call_unknown", {"key": key})
        return f"There is no tool named {call.name!r}. Available: {', '.join(sorted(setup.tools))}, {SUBMIT}", False
    problems = schema_problems(call.arguments, tool.parameters)
    if problems:
        event("call_invalid", {"key": key})
        return "The arguments are not valid, nothing was run. " + "; ".join(problems), False
    event("call_started", {"key": key})
    try:
        return tool.run(call.arguments, ToolContext(workspace=setup.workspace, cancel=setup.cancel, room=room)), True
    except Stopped:
        event("call_cancelled", {"key": key})
        raise
    except SandboxError:
        event("call_failed", {"key": key, "category": "sandbox"})
        raise
    # Tools and plugins can fail in any way. The model sees the exact error and can correct itself.
    except Exception as error:  # noqa: BLE001
        event("call_failed", {"key": key, "category": type(error).__name__})
        return f"{type(error).__name__}: {error}", False


def _save_full(setup: SessionSetup, node: str, folder: str, suffix: str, text: str) -> str:
    target = setup.workspace.resolve(f"{folder}/{node}{suffix}")
    target.parent.mkdir(exist_ok=True)
    target.write_text(text, encoding="utf-8", errors="replace")
    return setup.workspace.display(target)


def _bounded(setup: SessionSetup, node: str, text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    path = _save_full(setup, node, ".outputs", ".txt", text)
    half = limit // 2
    first, last = text[:half].count("\n") + 1, len(text) - half
    gap = f"lines {first} to {text[:last].count(chr(10)) + 1} are left out here. Read them with read_file, or search with grep -n, in {path}"
    return f"{text[:half]}\n[{len(text) - limit} characters, {gap}]\n{text[-half:]}"


def _fingerprint(root: Path) -> str:
    """Compares what is in the files, so an edit is progress and changing it back and forth is not."""
    digest = hashlib.sha256()
    for path in visible_files(root):
        facts = path.stat()
        digest.update(f"{path}\0{facts.st_size}\0".encode())
        small = facts.st_size <= FINGERPRINT_BYTES
        digest.update(path.read_bytes() if small else str(facts.st_mtime_ns).encode())
    return digest.hexdigest()


def _use_tool(setup: SessionSetup, state: SessionState, call: ToolCall, limit: int, parent: str, key: str) -> SessionState:
    tool = setup.tools.get(call.name)
    title = tool.title if tool else f"Unknown tool “{call.name}”"
    node = setup.trace.open("tool", title, (parent,), pretty(call.arguments), {"tool": call.name, "step": setup.label})
    try:
        output, succeeded = _run_tool(setup, call, limit, key)
    except Stopped:
        setup.trace.close(node, "stopped", f"{title}: stopped", "", {})
        raise
    except SandboxError as error:
        setup.trace.close(node, "problem", title, str(error), {})
        raise
    setup.trace.close(node, "ok" if succeeded else "problem", title, output, {})
    if succeeded:
        event("call_completed", {"key": key, "characters": len(output)})
    displayed = output if succeeded else f"Error: {output}"
    if len(displayed) > limit:
        event("result_truncated", {"key": key})
    shown = _bounded(setup, node, displayed, limit)
    action = guard.action(call.name, call.arguments, output, succeeded, _fingerprint(setup.workspace.root))
    state = replace(state, actions=(*state.actions, action)[-guard.CALLS_REMEMBERED :])
    reason = guard.stuck_reason(state.actions, setup.spec.same_result_limit, setup.spec.same_error_limit)
    if reason is not None:
        shown += "\n\n" + fill(setup.prompts["stuck"], {"what": reason})
        note = setup.trace.note("check", "Noticed it was repeating itself", (node,), "", reason)
        state = replace(state, actions=(), warned_at=(*state.warned_at, state.turn))
        node = note
    urls = find_urls(json.dumps(call.arguments, ensure_ascii=False)) | (find_urls(output) if succeeded else set())
    return _add(
        replace(state, urls=tuple(sorted({*state.urls, *urls}))),
        tool_message(call, shown),
        (*state.parents, node),
    )


def _add(state: SessionState, message: Message, parents: tuple[str, ...]) -> SessionState:
    return replace(
        state,
        messages=(*state.messages, message),
        unseen=state.unseen + context.characters([message]),
        parents=parents,
    )


def _readable(setup: SessionSetup, result: JsonObject) -> str:
    """The listed files as text, so a reviewer judges the work itself and not a description of it."""
    parts: list[str] = []
    room = min(REVIEW_TOTAL_CHARS, setup.spec.context_window)
    for name in cast(list[str], result["files"]):
        path = setup.workspace.resolve(name)
        if path.suffix.lower() not in REVIEW_TYPES:
            parts.append(f"## {name}\n(not a text file, {path.stat().st_size} bytes)")
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        shown = text[: min(REVIEW_FILE_CHARS, room)]
        room -= len(shown)
        cut = "" if len(shown) == len(text) else f"\n(only the first {len(shown)} of {len(text)} characters are shown)"
        parts.append(f"## {name}\n{shown}{cut}")
    return "\n\n".join(parts) or "(none)"


def _review(setup: SessionSetup, state: SessionState, result: JsonObject, node: str, criteria: str) -> list[str]:
    """A second look without the conversation, so the reviewer is not led by the author's reasoning."""
    request = f"# Criteria\n{criteria}\n\n# Task\n{state.brief}\n\n# Result\n{pretty(result)}\n\n# Files\n{_readable(setup, result)}"
    messages = [text_message("system", setup.prompts["review"]), text_message("user", request)]
    halt = _halt_rule(setup.spec.max_thinking_tokens)
    reply = ask(setup, messages, node, (), REVIEW_SCHEMA, setup.spec.thinking, halt, True)
    if reply.halted or reply.cut_off:
        reply = ask(setup, messages, node, (), REVIEW_SCHEMA, False, never, True)
    verdict = cast(JsonObject, json.loads(reply.message.content))
    problems = schema_problems(verdict, REVIEW_SCHEMA)
    if problems:
        raise ValueError("; ".join(problems))
    return cast(list[str], verdict["problems"])


def _run_check(setup: SessionSetup, state: SessionState, check: Check, result: JsonObject, parent: str) -> tuple[list[str], str]:
    title = f"Check: {check.name.replace('_', ' ')}"
    node = setup.trace.open("check", title, (parent,), pretty(result), {"step": setup.label, "check": check.name})
    try:
        problems = check.run(
            result,
            CheckContext(
                workspace=setup.check_workspace,
                cancel=setup.cancel,
                review=lambda criteria: _review(setup, state, result, node, criteria),
            ),
        )
    except Stopped:
        setup.trace.close(node, "stopped", f"{title}: stopped", "", {})
        raise
    # A broken check must stop the job with its real error. Passing or blaming the model would both be wrong.
    except Exception as error:
        detail = f"checks/{check.name} is broken: {type(error).__name__}: {error}"
        setup.trace.close(node, "problem", title, detail, {})
        raise RuntimeError(detail) from error
    text = "\n".join(f"• {item}" for item in problems) if problems else "Nothing to object."
    setup.trace.close(node, "problem" if problems else "ok", f"{title}: {'objected' if problems else 'passed'}", text, {})
    return problems, node


def _check_result(setup: SessionSetup, state: SessionState, call: ToolCall, parent: str) -> tuple[list[str], SessionState, bool]:
    """Cheap checks first. The first one that objects sends the result back. The third element is True when
    a model review was skipped at the objection limit, so the result is accepted but disputed, not verified."""
    node = setup.trace.open("check", "Checking the result", (parent,), pretty(call.arguments), {"step": setup.label})
    problems = result_problems(call.arguments, setup.result_schema, setup.workspace, state.urls)
    if problems:
        setup.trace.close(node, "problem", "Sent back to be fixed", "\n".join(f"• {item}" for item in problems), {})
        return problems, replace(state, parents=(*state.parents, node)), False
    explained = "The result is complete, every listed file exists and every listed web address was really visited."
    if not setup.checks:
        explained += " No further check is set for this kind of job, so read the conclusions with care."
    setup.trace.close(node, "ok", "Complete and honest about files", explained, {})
    disputed = False
    for check in sorted(setup.checks, key=lambda item: item.by_model):
        if check.by_model and state.objections >= MAX_REVIEW_OBJECTIONS:
            disputed = True
            text = "The reviewer already objected twice. The result is taken as it is but recorded as disputed; read the last objections above."
            node = setup.trace.note("check", f"Check: {check.name.replace('_', ' ')} skipped", (node,), "", text)
            continue
        problems, node = _run_check(setup, state, check, call.arguments, node)
        if problems:
            objections = state.objections + (1 if check.by_model else 0)
            return problems, replace(state, objections=objections, parents=(*state.parents, node)), False
    return [], replace(state, parents=(*state.parents, node)), disputed


def _summary(setup: SessionSetup, state: SessionState, messages: Sequence[Message], node: str, archive: str) -> str:
    """A form to fill in, because a model that is used to tools answers a free request with a tool call."""
    crowded = used_tokens(setup, state) >= context.CROWDED * setup.spec.context_window
    source = context.mask(messages, archive, context.KEEP_TURNS[-1]) if crowded else messages
    request = text_message("user", setup.prompts["summarise"])
    reply = ask(setup, [*source, request], node, tool_specs(setup), SUMMARY_SCHEMA, False, never, True)
    try:
        form = json.loads(reply.message.content)
    except json.JSONDecodeError:
        return NO_SUMMARY
    if schema_problems(form, SUMMARY_SCHEMA):
        return NO_SUMMARY
    return "\n\n".join(f"## {name.replace('_', ' ').capitalize()}\n{form[name].strip()}" for name in SUMMARY_FIELDS)


def _compact(setup: SessionSetup, state: SessionState) -> SessionState:
    node = setup.trace.open("trim", "Compacting its memory", state.parents, "The conversation is getting long.", {})
    archive = _save_full(setup, node, ".history", ".jsonl", context.transcript(state.messages))
    try:
        smaller = context.shrink(
            state.messages, state.brief, archive, lambda messages: _summary(setup, state, messages, node, archive)
        )
    except Stopped:
        setup.trace.close(node, "stopped", "Compacting was stopped", "", {})
        raise
    except OllamaError as error:
        setup.trace.close(node, "problem", "Could not compact its memory", str(error), {})
        raise
    before, after = context.characters(state.messages), context.characters(smaller)
    report = f"Reduced from {before:,} to {after:,} characters and carried on. The full conversation is in {archive}."
    if smaller[1].content != state.messages[1].content:
        report += "\n\n" + smaller[1].content[len(state.brief) :].strip()
    status: NodeStatus = "problem" if NO_SUMMARY in smaller[1].content else "ok"
    setup.trace.close(node, status, "Compacted its memory", report, {})
    return replace(
        state, messages=tuple(smaller), tokens=0, unseen=after, parents=(node,), trims=state.trims + 1
    )


def start_over(setup: SessionSetup, state: SessionState, brief: str, parents: tuple[str, ...]) -> SessionState:
    """After a failed attempt: keep what was learned as a summary, drop the conversation that led nowhere."""
    node = setup.trace.open("trim", "Collecting what it learned so far", parents, "The last attempt did not work.", {})
    archive = _save_full(setup, node, ".history", ".jsonl", context.transcript(state.messages))
    try:
        summary = _summary(setup, state, state.messages, node, archive)
    except (Stopped, OllamaError) as error:
        setup.trace.close(node, "problem", "Could not collect what it learned", str(error), {})
        raise
    setup.trace.close(node, "ok", "Collected what it learned so far", summary, {})
    messages = tuple(context.compact(state.messages, brief, archive, summary, 0))
    fresh = next_task(state, brief, (node,))
    return replace(fresh, messages=messages, tokens=0, unseen=context.characters(messages), trims=state.trims + 1)


def used_tokens(setup: SessionSetup, state: SessionState) -> int:
    overhead = len(json.dumps(tool_specs(setup))) // context.CHARS_PER_TOKEN
    return (state.tokens or overhead) + state.unseen // context.CHARS_PER_TOKEN


def _notes_from(reply: Reply) -> Message:
    """The chat template drops old thinking, so what was worked out is moved into the visible reply."""
    thinking = guard.without_loop(reply.message.thinking) if reply.halted == "circling" else reply.message.thinking
    kept = thinking if len(thinking) <= NOTES_CHARS else f"[…]\n{thinking[-NOTES_CHARS:]}"
    said = guard.without_loop(reply.message.content) if reply.halted == "circling" else reply.message.content
    notes = f"{said}\n\nMy notes so far (I was stopped here):\n{kept}".strip()
    return replace(reply.message, content=notes, thinking="", tool_calls=())


def _without_action(setup: SessionSetup, state: SessionState, reply: Reply) -> SessionState:
    """The reply led to no tool call: say what to do instead, and keep the thinking that was cut off."""
    if reply.halted is None and not reply.cut_off:
        return _add(replace(state, stalls=state.stalls + 1), text_message("user", setup.prompts["nudge"]), state.parents)
    prompt = setup.prompts[reply.halted or "cut_off"]
    warned = (*state.warned_at, state.turn) if reply.halted == "circling" else state.warned_at
    kept = _notes_from(reply)
    state = replace(
        state,
        messages=(*state.messages[:-1], kept),
        unseen=state.unseen + context.characters([kept]),
        stalls=state.stalls + 1,
        warned_at=warned,
        act_now=True,
    )
    return _add(state, text_message("user", prompt), state.parents)


def _time_left(setup: SessionSetup, state: SessionState, slowest: float) -> str | None:
    """A sentence when the end is near, so the model can hand in its best honest result instead of being cut off."""
    limit = setup.spec.max_turns
    if limit is not None and limit > WRAP_UP_TURNS and state.turn >= limit - WRAP_UP_TURNS:
        return f"{limit - state.turn} turns"
    deadline = setup.budget.deadline
    if deadline is not None:
        left = deadline - time.monotonic()
        # One long turn can jump over the last tenth, so there must also be room for a slow turn.
        if left <= max((1 - WRAP_UP_SHARE) * (deadline - setup.started_monotonic), SLOW_TURN_MARGIN * slowest):
            return f"{max(round(left / 60), 1)} minutes"
    return None


def _is_last_call(setup: SessionSetup, state: SessionState) -> bool:
    """A warned model tends to go on improving, so near the very end only handing in still works."""
    limit = setup.spec.max_turns
    if limit is not None and limit > WRAP_UP_TURNS and state.turn >= limit - 1:
        return True
    deadline = setup.budget.deadline
    return deadline is not None and deadline - time.monotonic() <= LAST_CALL_SHARE * (deadline - setup.started_monotonic)


def _report_blocked(setup: SessionSetup, state: SessionState, call: ToolCall, parent: str) -> tuple[bool, SessionState]:
    """Giving up is allowed, but never on the first impulse."""
    problems = schema_problems(call.arguments, BLOCKED_SCHEMA)
    if problems:
        return False, _add(state, tool_message(call, "Not valid. " + "; ".join(problems)), state.parents or (parent,))
    need = f"{call.arguments['reason']}\n\nWhat is needed: {call.arguments['need']}"
    if not state.asked_if_blocked:
        node = setup.trace.note("check", "Says it is blocked, asked to try once more", (parent,), pretty(call.arguments), need)
        state = replace(state, asked_if_blocked=True)
        return False, _add(state, tool_message(call, setup.prompts["blocked_check"]), (*state.parents, node))
    node = setup.trace.note("check", "Blocked, it needs you", (parent,), pretty(call.arguments), need)
    return True, _add(state, tool_message(call, "Reported."), (*state.parents, node))


def run_session(setup: SessionSetup, initial: SessionState) -> Outcome:
    """Every way a task can end is a return in this function."""
    spec = setup.spec
    specs = tool_specs(setup)
    state = initial
    slowest = 0.0
    while True:
        setup.cancel.check()
        deadline = setup.budget.deadline
        if deadline is not None and time.monotonic() >= deadline:
            minutes = max(round((deadline - setup.started_monotonic) / 60), 1)
            return Outcome("out_of_time", None, f"Reached the job time limit of {minutes} minutes.", state, False)
        if spec.max_turns is not None and state.turn >= spec.max_turns:
            return Outcome("failed", None, f"Reached your limit of {spec.max_turns} turns without a result.", state, False)
        if guard.should_stop(state.warned_at, state.turn, spec.stuck_limit):
            reason = "Kept repeating itself after several warnings, so this attempt was stopped."
            return Outcome("stuck", None, reason, state, False)
        if used_tokens(setup, state) >= spec.compact_at_percent / 100 * spec.context_window:
            state = _compact(setup, state)
            setup.save(state)
            if used_tokens(setup, state) >= spec.context_window:
                return Outcome("failed", None, "The task text alone does not fit in the memory window.", state, False)
        left = None if state.wrapping_up else _time_left(setup, state, slowest)
        if left is not None:
            message = text_message("user", fill(setup.prompts["wrap_up"], {"left": left}))
            state = _add(replace(state, wrapping_up=True), message, state.parents)

        turn_started = time.monotonic()
        reply, state = _think(setup, state, specs)
        slowest = max(slowest, time.monotonic() - turn_started)
        for i, requested in enumerate(reply.message.tool_calls):
            identity = f"{state.parents[0]}/{i}"
            event("call_requested", {"key": identity, "control": requested.name in (SUBMIT, BLOCKED),
                                     "skill_read": requested.name == "read_skill", "turn": state.turn})
            if reply.cut_off or reply.halted:
                event("call_skipped", {"key": identity, "reason": "incomplete_reply"})
        calls = () if reply.cut_off or reply.halted else reply.message.tool_calls
        if not calls:
            state = _without_action(setup, state, reply)
            if state.stalls >= MAX_STALLS:
                return Outcome("stuck", None, f"Replied {MAX_STALLS} times in a row without doing anything.", state, False)
            setup.save(state)
            continue

        parent = state.parents[0]
        state = replace(state, stalls=0, parents=())
        allowed = spec.max_tool_calls_per_turn or len(calls)
        limit = context.output_limit(spec.context_window, len(calls))
        for index, call in enumerate(calls):
            setup.cancel.check()
            key = f"{parent}/{index}"
            if index >= allowed:
                event("call_skipped", {"key": key, "reason": "turn_limit"})
                skipped = f"Not run: only {allowed} tool calls are allowed per turn. Ask again if still needed."
                state = _add(state, tool_message(call, skipped), state.parents or (parent,))
            elif call.name == SUBMIT:
                problems, state, disputed = _check_result(setup, state, call, parent)
                if not problems:
                    note = (
                        "Accepted, but the reviewer's objections above are unresolved; recorded as disputed."
                        if disputed else "Accepted."
                    )
                    state = _add(state, tool_message(call, note), state.parents)
                    return Outcome("accepted", call.arguments, "", state, disputed)
                if state.rejections + 1 >= MAX_REJECTIONS:
                    return Outcome("failed", None, "The result kept failing its checks: " + "; ".join(problems), state, False)
                listed = "\n".join(f"- {item}" for item in problems)
                message = tool_message(call, fill(setup.prompts["rejected"], {"problems": listed}))
                state = _add(replace(state, rejections=state.rejections + 1), message, state.parents)
            elif call.name == BLOCKED:
                blocked, state = _report_blocked(setup, state, call, parent)
                if blocked:
                    text = f"{call.arguments['reason']}\n\nWhat it needs from you: {call.arguments['need']}"
                    return Outcome("blocked", None, text, state, False)
            elif state.wrapping_up and _is_last_call(setup, state):
                event("call_skipped", {"key": key, "reason": "last_call"})
                state = _add(state, tool_message(call, setup.prompts["last_call"]), state.parents or (parent,))
            else:
                state = _use_tool(setup, state, call, limit, parent, key)
                event("result_recorded", {"key": key})
        setup.save(state)


def visible_files(root: Path) -> list[Path]:
    return [
        path
        for path in sorted(root.rglob("*"))
        if path.is_file()
        and not path.is_symlink()
        and not any(part.startswith(".") for part in path.relative_to(root).parts)
    ]


