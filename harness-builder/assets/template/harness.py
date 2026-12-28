import json
import urllib.request
from collections import namedtuple
from pathlib import Path

import context
import state

Tool = namedtuple("Tool", "run description parameters")
Session = namedtuple("Session", "finished text steps tokens")

HANDOFF = (
    "Stop calling tools. Write a handoff for a new session that has no memory of this one: "
    "what is confirmed, what failed and why, and the next action."
)


def openai_chat(base_url, model, timeout=900):
    def call(messages, tools):
        body = json.dumps({"model": model, "messages": messages, "tools": tools, "temperature": 0})
        request = urllib.request.Request(
            f"{base_url}/chat/completions", body.encode(), {"Content-Type": "application/json"}
        )
        with urllib.request.urlopen(request, timeout=timeout) as response:
            data = json.load(response)
        message = data["choices"][0]["message"]
        kept = {key: message[key] for key in ("role", "content", "tool_calls") if message.get(key)}
        return {"content": "", **kept}, data["usage"]["total_tokens"]

    return call


def file_reader(folder):
    root = Path(folder).resolve()

    def read_file(path, start=1, lines=80):
        target = Path(path).resolve()
        if not target.is_relative_to(root):
            raise ValueError(f"path must be inside {root}")
        return "\n".join(target.read_text().splitlines()[start - 1 : start - 1 + min(lines, 200)])

    return Tool(
        read_file,
        "Read a line range from a saved tool output file.",
        {
            "type": "object",
            "properties": {
                "path": {"type": "string"},
                "start": {"type": "integer"},
                "lines": {"type": "integer"},
            },
            "required": ["path"],
        },
    )


def run_tool(tools, call):
    try:
        name = call["function"]["name"]
        if name not in tools:
            return f"Error: unknown tool {name}. Available: {', '.join(sorted(tools))}"
        return str(tools[name].run(**json.loads(call["function"]["arguments"] or "{}")))
    except Exception as error:
        return f"Error: {type(error).__name__}: {error}. Fix the arguments and try again."


def offload(text, path, limit):
    if len(text) <= limit:
        return text
    path.write_text(text)
    half = limit // 2
    return f"{text[:half]}\n[{len(text) - limit} characters omitted, full output: {path}]\n{text[-half:]}"


def run_session(
    chat, system, brief, tools, folder, context_window, shrink=context.mask_then_compact, fill=0.7, max_steps=30, max_shrinks=3
):
    output_limit = min(max(context_window // 16, 1000), 30_000)
    shrinks = 0
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    specs = [
        {"type": "function", "function": {"name": name, "description": tool.description, "parameters": tool.parameters}}
        for name, tool in sorted(tools.items())
    ]
    messages = [{"role": "system", "content": system}, {"role": "user", "content": brief}]
    for step in range(1, max_steps + 1):
        message, tokens = chat(messages, specs)
        messages.append(message)
        calls = message.get("tool_calls") or []
        if not calls:
            return Session(True, message["content"], step, tokens)
        for index, call in enumerate(calls):
            output = offload(run_tool(tools, call), folder / f"{step}-{index}.txt", output_limit)
            messages.append({"role": "tool", "tool_call_id": call["id"], "content": output})
        if tokens >= fill * context_window:
            smaller = shrink(chat, messages, specs, folder / f"context-{step}.jsonl") if shrinks < max_shrinks else None
            if smaller is None or context.size(smaller) > context.SHRINK * context.size(messages):
                break
            messages, shrinks = smaller, shrinks + 1
    messages.append({"role": "user", "content": HANDOFF})
    message, tokens = chat(messages, specs)
    return Session(False, message["content"], step + 1, tokens)


def build_brief(db, goal, task, lessons=()):
    facts = [f"- {row['content']} (evidence: {row['evidence']})" for row in state.linked_facts(db, task["id"])]
    notes = [f"- {note}" for note in state.failed_notes(db, task["id"])]
    parts = [f"Goal: {goal}", f"Task: {task['content']}"]
    if facts:
        parts.append("Verified facts:\n" + "\n".join(facts))
    if lessons:
        parts.append("Lessons from earlier jobs, check before relying on them:\n" + "\n".join(f"- {text}" for text in lessons))
    if notes:
        parts.append("Earlier attempts that did not pass:\n" + "\n".join(notes))
    return "\n\n".join(parts)


def run(
    db, chat, system, goal, tools, verify, folder, context_window, lessons=lambda task: (), max_sessions=30, max_attempts=3, **options
):
    state.recover(db, max_attempts)
    folder = Path(folder)
    tools = {**tools, "read_file": file_reader(folder)}
    for _ in range(max_sessions):
        task = state.claim_next(db)
        if task is None:
            break
        workspace = folder / f"task-{task['id']}-{task['attempts']}"
        brief = build_brief(db, goal, task, lessons(task))
        session = run_session(chat, system, brief, tools, workspace, context_window, **options)
        passed, evidence = verify(task, session.text) if session.finished else (False, None)
        state.close(db, task, passed, session.text, evidence, session.steps, session.tokens, max_attempts)
    return dict(db.execute("SELECT status, COUNT(*) FROM nodes WHERE kind = 'task' GROUP BY status").fetchall())
