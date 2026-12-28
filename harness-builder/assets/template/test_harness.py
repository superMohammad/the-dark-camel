import json

import pytest

import context
import harness
import memory
import state


def say(text, tokens=100):
    return {"role": "assistant", "content": text}, tokens


def use(name, tokens=100, **arguments):
    call = {"id": "c1", "type": "function", "function": {"name": name, "arguments": json.dumps(arguments)}}
    return {"role": "assistant", "content": "", "tool_calls": [call]}, tokens


def scripted(*replies):
    queue, seen = list(replies), []

    def chat(messages, tools):
        seen.append(json.loads(json.dumps(messages)))
        return queue.pop(0)

    chat.seen = seen
    return chat


def start(tmp_path, chat, verify=lambda task, text: (text == "good", "log.txt"), tools=None, **options):
    options = {"context_window": 32_000, **options}
    db = state.connect(tmp_path / "state.db")
    return db, lambda: harness.run(db, chat, "system", "goal", tools or {}, verify, tmp_path / "out", **options)


def test_dependent_task_receives_verified_fact(tmp_path):
    chat = scripted(say("good"), say("good"))
    db, run = start(tmp_path, chat)
    first = state.add_task(db, "first")
    state.add_task(db, "second", after=[first])
    assert run() == {"verified": 2}
    assert "good (evidence: log.txt)" in chat.seen[1][1]["content"]


def test_model_claim_without_verification_is_not_accepted(tmp_path):
    db, run = start(tmp_path, scripted(*[say("done, trust me")] * 3))
    blocked_by = state.add_task(db, "first")
    state.add_task(db, "second", after=[blocked_by])
    assert run() == {"failed": 1, "open": 1}
    assert db.execute("SELECT COUNT(*) FROM nodes WHERE kind = 'fact'").fetchone()[0] == 0


def test_token_limit_ends_session_and_handoff_reaches_the_next(tmp_path):
    chat = scripted(use("missing", tokens=900), say("tried missing tool"), say("good"))
    db, run = start(tmp_path, chat, context_window=1000, shrink=context.reset)
    state.add_task(db, "first")
    assert run() == {"verified": 1}
    assert "tried missing tool" in chat.seen[2][1]["content"]
    assert len(chat.seen[2]) == 2


def test_history_is_append_only_within_a_session(tmp_path):
    chat = scripted(use("missing"), use("missing"), say("good"))
    db, run = start(tmp_path, chat)
    state.add_task(db, "first")
    run()
    for before, after in zip(chat.seen, chat.seen[1:]):
        assert after[: len(before)] == before


def test_large_output_is_saved_and_shortened(tmp_path):
    text = "a" * 5000 + "b" * 5000
    chat = scripted(use("dump"), say("good"))
    dump = harness.Tool(lambda: text, "Dump.", {"type": "object", "properties": {}})
    db, run = start(tmp_path, chat, tools={"dump": dump})
    state.add_task(db, "first")
    run()
    assert len(chat.seen[1][-1]["content"]) < 2300
    assert (tmp_path / "out/task-1-1/1-0.txt").read_text() == text


def test_crashed_run_resumes(tmp_path):
    db, run = start(tmp_path, scripted())
    state.add_task(db, "first")
    with pytest.raises(IndexError):
        run()
    db.close()
    db, run = start(tmp_path, scripted(say("good")))
    assert run() == {"verified": 1}


def test_reader_stays_inside_the_output_folder(tmp_path):
    (tmp_path / "secret").write_text("x")
    reader = harness.file_reader(tmp_path / "out")
    with pytest.raises(ValueError):
        reader.run(str(tmp_path / "out/../secret"))


def long_session(tmp_path, shrink, *replies, turns=12, output="x" * 900, thought=""):
    calls = [use("dump") for _ in range(turns - 1)] + [use("dump", tokens=900)]
    for message, _ in calls:
        message["content"] = thought
    chat = scripted(*calls, *replies)
    dump = harness.Tool(lambda: output, "Dump.", {"type": "object", "properties": {}})
    db, run = start(tmp_path, chat, tools={"dump": dump}, context_window=1000, shrink=shrink)
    state.add_task(db, "never touch config.yml")
    return chat, run


def test_mask_removes_old_output_and_keeps_it_recoverable(tmp_path):
    chat, run = long_session(tmp_path, context.mask, say("good"))
    assert run() == {"verified": 1}
    outputs = [m["content"] for m in chat.seen[-1] if m["role"] == "tool"]
    assert sum("removed" in text for text in outputs) == 7
    assert outputs[-1] == "x" * 900
    line, path = outputs[0].split("line ")[1].rstrip("]").split(" of ")
    assert "x" * 900 in harness.file_reader(tmp_path / "out").run(path, int(line), 1)


def test_compaction_keeps_rules_and_recent_turns_verbatim(tmp_path):
    chat, run = long_session(tmp_path, context.compact, say("SUMMARY"), say("good"))
    assert run() == {"verified": 1}
    summarized, continued = chat.seen[-2], chat.seen[-1]
    assert summarized[:-1][: len(chat.seen[-3])] == chat.seen[-3]
    assert continued[0] == chat.seen[0][0]
    assert continued[1]["content"].startswith(chat.seen[0][1]["content"])
    assert "never touch config.yml" in continued[1]["content"] and "SUMMARY" in continued[1]["content"]
    assert [m["role"] for m in continued[2:]] == ["assistant", "tool"] * 5


def test_empty_summary_falls_back_to_handoff(tmp_path):
    chat, run = long_session(tmp_path, context.compact, say(""), say("handoff"), say("good"))
    assert run() == {"verified": 1}
    assert "handoff" in chat.seen[-1][1]["content"]


def test_mask_that_frees_little_escalates_to_compaction(tmp_path):
    chat, run = long_session(tmp_path, context.mask_then_compact, say("SUMMARY"), say("good"), output="x", thought="y" * 900)
    assert run() == {"verified": 1}
    assert "SUMMARY" in chat.seen[-1][1]["content"]


def test_large_recent_turns_reset_without_paying_for_a_summary(tmp_path):
    chat, run = long_session(tmp_path, context.compact, say("handoff"), say("good"), turns=6)
    assert run() == {"verified": 1}
    assert chat.seen[-2][-1]["content"] == harness.HANDOFF


def test_memory_replaces_verified_and_holds_unverified(tmp_path):
    db = memory.connect(tmp_path / "memory.db")
    memory.remember(db, "csv", "delimiter", "delimiter is a comma", "job1", verified=True)
    memory.remember(db, "csv", "delimiter", "delimiter is a pipe", "web", verified=False)
    assert [row["content"] for row in memory.recall(db, "csv", "which delimiter?")] == ["delimiter is a comma"]
    memory.remember(db, "csv", "delimiter", "delimiter is a tab", "job2", verified=True)
    assert [row["content"] for row in memory.recall(db, "csv", "which delimiter?")] == ["delimiter is a tab"]
    assert memory.recall(db, "other", "delimiter") == []


def test_memory_expires_retires_and_rolls_back(tmp_path):
    db = memory.connect(tmp_path / "memory.db")
    memory.remember(db, "s", "old", "alpha value", "job1", verified=True, days=-1)
    bad = memory.remember(db, "s", "bad", "alpha hint", "job2", verified=True)
    memory.remember(db, "s", "keep", "alpha fact", "job3", verified=True)
    assert {row["subject"] for row in memory.recall(db, "s", "alpha")} == {"bad", "keep"}
    for _ in range(3):
        memory.feedback(db, [bad], passed=False)
    assert [row["subject"] for row in memory.recall(db, "s", "alpha")] == ["keep"]
    assert memory.forget_source(db, "job3") == 1
    assert memory.recall(db, "s", 'alpha" OR *') == []


def test_lessons_reach_the_brief(tmp_path):
    chat = scripted(say("good"))
    db, run = start(tmp_path, chat, lessons=lambda task: ["use tabs"])
    state.add_task(db, "first")
    run()
    assert "- use tabs" in chat.seen[0][1]["content"]
