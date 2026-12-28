import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from qwen_harness import context, memory, state
from qwen_harness.config import Config, Limits, Checkpoint
from qwen_harness.graph import Graph
from qwen_harness.harness import run_session
from qwen_harness.llm import ChatReply, _to_ollama_messages
from qwen_harness.plugins import load_plugins_from_dir, load_skills_from_dir
from qwen_harness.registry import Registry, Skill, Tool
from qwen_harness.trace import Tracer
from qwen_harness.tools import (
    make_chart_tool,
    make_file_tools,
    make_python_tool,
    make_submit_result_tool,
)


class _ScriptedChat:
    """Deterministic LLM for tests. Pops the next reply on each call."""

    def __init__(self, replies: list[dict]):
        self._replies = list(replies)
        self.calls: list[tuple[list[dict], list[dict]]] = []

    def __call__(self, messages, tool_specs):
        self.calls.append((list(messages), list(tool_specs or [])))
        if not self._replies:
            raise AssertionError("scripted chat exhausted")
        reply = self._replies.pop(0)
        message = {"role": "assistant", "content": reply.get("content", "") or ""}
        if "tool_calls" in reply:
            message["tool_calls"] = [
                {
                    "id": call.get("id", f"call_{index}"),
                    "type": "function",
                    "function": {"name": call["name"], "arguments": json.dumps(call.get("arguments", {}))},
                }
                for index, call in enumerate(reply["tool_calls"])
            ]
        return ChatReply(
            message=message,
            prompt_tokens=reply.get("prompt_tokens", 10),
            completion_tokens=reply.get("completion_tokens", 5),
            total_tokens=reply.get("total_tokens", 15),
            latency_seconds=0.001,
            done_reason="stop",
        )


class HarnessTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def _tracer(self):
        return Tracer(self.root / "trace.jsonl", run_id="test")

    def _config(self, **overrides):
        base = dict(work_dir=self.root, context_window=8192, limits=Limits(request_timeout_seconds=60))
        base.update(overrides)
        return Config(**base)

    def test_tool_call_arguments_rewritten_to_object_for_ollama(self):
        messages = [
            {"role": "system", "content": "s"},
            {"role": "user", "content": "u"},
            {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {
                        "id": "call_0",
                        "type": "function",
                        "function": {"name": "f", "arguments": '{"x": 1}'},
                    }
                ],
            },
            {"role": "tool", "tool_call_id": "call_0", "content": "42"},
        ]
        rewritten = _to_ollama_messages(messages)
        self.assertEqual(rewritten[2]["tool_calls"][0]["function"]["arguments"], {"x": 1})
        self.assertEqual(messages[2]["tool_calls"][0]["function"]["arguments"], '{"x": 1}')  # original untouched
        # malformed JSON falls back to empty dict instead of raising
        rewritten = _to_ollama_messages([{"role": "assistant", "tool_calls": [{"function": {"name": "f", "arguments": "not json"}}]}])
        self.assertEqual(rewritten[0]["tool_calls"][0]["function"]["arguments"], {})

    def test_registry_adds_and_removes_tools(self):
        registry = Registry()
        tool = Tool(name="t", description="d", parameters={"type": "object", "properties": {}}, run=lambda: "ok")
        registry.add_tool(tool)
        self.assertEqual(sorted(registry.tools()), ["t"])
        registry.remove_tool("t")
        self.assertEqual(registry.tools(), {})

    def test_skills_compose_into_system_prompt(self):
        registry = Registry()
        registry.add_skill(Skill(name="a", content="rule-a"))
        registry.add_skill(Skill(name="b", content="rule-b"))
        text = registry.compose_system_prompt("base", use_skills=["a"])
        self.assertIn("base", text)
        self.assertIn("rule-a", text)
        self.assertNotIn("rule-b", text)

    def test_file_tools_block_escape(self):
        [read, write, list_dir] = make_file_tools(self.root / "sandbox")
        write.run(path="a.txt", content="hello", append=False)
        self.assertEqual(read.run(path="a.txt"), "hello")
        with self.assertRaises(ValueError):
            read.run(path="/etc/passwd")

    def test_submit_result_validates_schema(self):
        tool = make_submit_result_tool(
            schema={"type": "object", "properties": {"x": {"type": "number"}}, "required": ["x"]}
        )
        result = tool.run(x=1)
        self.assertIn('"ok": true', result)
        with self.assertRaises(ValueError):
            tool.run()  # missing required

    def test_session_runs_tool_then_finishes(self):
        registry = Registry()
        registry.add_tools(make_file_tools(self.root / "sandbox"))
        registry.add_tool(make_submit_result_tool())
        chat = _ScriptedChat(
            [
                {"tool_calls": [{"name": "write_file", "arguments": {"path": "out.txt", "content": "done"}}]},
                {"tool_calls": [{"name": "submit_result", "arguments": {"answer": "done"}}]},
                {"content": "All set."},
            ]
        )
        session = run_session(
            config=self._config(reflect_enabled=False),
            chat=chat,
            registry=registry,
            system="you are a test",
            brief="write 'done' to out.txt and submit",
            work_dir=self.root / "work",
            tracer=self._tracer(),
        )
        self.assertTrue(session.finished)
        self.assertEqual(session.tool_calls, 2)
        self.assertTrue((self.root / "sandbox" / "out.txt").exists())

    def test_session_caps_tool_calls_per_turn(self):
        registry = Registry()
        registry.add_tools(make_file_tools(self.root / "sandbox"))
        chat = _ScriptedChat(
            [
                {
                    "tool_calls": [
                        {"name": "write_file", "arguments": {"path": "a.txt", "content": "1"}},
                        {"name": "write_file", "arguments": {"path": "b.txt", "content": "2"}},
                        {"name": "write_file", "arguments": {"path": "c.txt", "content": "3"}},
                    ]
                },
                {"content": "stop"},
            ]
        )
        session = run_session(
            config=self._config(
                reflect_enabled=False,
                limits=Limits(max_tool_calls_per_turn=2, request_timeout_seconds=60),
            ),
            chat=chat,
            registry=registry,
            system="s",
            brief="b",
            work_dir=self.root / "work",
            tracer=self._tracer(),
        )
        self.assertTrue(session.finished)
        self.assertEqual(session.tool_calls, 2)
        self.assertFalse((self.root / "sandbox" / "c.txt").exists())

    def test_session_hits_max_steps(self):
        registry = Registry()
        registry.add_tools(make_file_tools(self.root / "sandbox"))
        chat = _ScriptedChat(
            [
                {"tool_calls": [{"name": "write_file", "arguments": {"path": "a.txt", "content": "x"}}]},
                {"tool_calls": [{"name": "write_file", "arguments": {"path": "b.txt", "content": "y"}}]},
                {"content": "handoff"},
            ]
        )
        session = run_session(
            config=self._config(
                reflect_enabled=False,
                limits=Limits(max_steps_per_session=1, request_timeout_seconds=60),
            ),
            chat=chat,
            registry=registry,
            system="s",
            brief="b",
            work_dir=self.root / "work",
            tracer=self._tracer(),
        )
        self.assertFalse(session.finished)
        self.assertEqual(session.ended_reason, "max_steps_per_session")

    def test_checkpoint_round_trip(self):
        db = state.connect(self.root / "s.db")
        task_id = state.add_task(db, "t1")
        state.save_checkpoint(db, task_id, step=3, messages=[{"role": "user", "content": "hi"}], tokens=42, keep_last=5)
        snapshot = state.latest_checkpoint(db, task_id)
        self.assertEqual(snapshot["step"], 3)
        self.assertEqual(snapshot["messages"][0]["content"], "hi")

    def test_memory_remember_and_recall(self):
        db = memory.connect(self.root / "m.db")
        memory.remember(db, scope="ticker:AAPL", subject="rule-1", content="buy the dip", source="test", verified=True)
        rows = memory.recall(db, scope="ticker:AAPL", query="dip")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["content"], "buy the dip")

    def test_graph_routes_and_terminates(self):
        trace: list[str] = []

        def pick(s):
            return {"has_task": s.get("i", 0) < 2}

        def act(s):
            return {"i": s.get("i", 0) + 1}

        def done(s):
            return {}

        graph = (
            Graph()
            .add_node("pick", pick).add_node("act", act).add_node("done", done)
            .set_entry("pick")
            .add_conditional("pick", lambda s: "act" if s["has_task"] else "done")
            .add_edge("act", "pick")
            .add_edge("done", "__end__")
        )
        final = graph.run({}, on_step=lambda name, s: trace.append(name))
        self.assertEqual(final["i"], 2)
        self.assertEqual(trace[-1], "done")

    def test_plugin_loader_reads_calculator(self):
        registry = Registry()
        loaded = load_plugins_from_dir(registry, ROOT / "plugins")
        self.assertIn("example_calculator", loaded)
        self.assertIn("calculator", registry.tools())
        self.assertEqual(registry.tools()["calculator"].run(expression="2 + 3 * 4"), "14")

    def test_skill_loader_parses_frontmatter(self):
        registry = Registry()
        loaded = load_skills_from_dir(registry, ROOT / "skills")
        self.assertIn("financial_analyst", loaded)
        skill = registry.skills()["financial_analyst"]
        self.assertIn("example", skill.tags)

    def test_context_mask_shortens_old_tool_messages(self):
        messages = [{"role": "system", "content": "s"}, {"role": "user", "content": "b"}]
        for step in range(8):
            messages.append({"role": "assistant", "content": f"thought {step}"})
            messages.append({"role": "tool", "tool_call_id": f"c{step}", "content": "x" * 1000})
        smaller = context.mask(chat=lambda *a, **k: None, messages=messages, specs=[], path=self.root / "arc.jsonl")
        self.assertLess(context.size(smaller), context.size(messages))
        self.assertEqual(smaller[-1]["content"], "x" * 1000)  # most recent tool msg kept


if __name__ == "__main__":
    unittest.main()
