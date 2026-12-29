"""End to end tests: real HTTP to the app, real sandbox, scripted model."""

import http.client
import json
import shutil
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from fake_ollama import MODEL, FakeOllama, call, submit

from qwen_harness import context, guard, job, llm, session
from qwen_harness.agents import AgentError, parse_agent
from qwen_harness.catalog import load_catalog
from qwen_harness.llm import kv_cache_types
from qwen_harness.messages import text_message
from qwen_harness.tools.web import check_public, html_to_text, parse_results
from qwen_harness.trace import Trace, read_nodes
from qwen_harness.web.runs import RunConflict, RunManager
from qwen_harness.web.server import Server, build_handler

PROJECT = Path(__file__).resolve().parents[1]

# A tiny, safe arithmetic tool written into each test project, so the tests have a generic tool to
# exercise without depending on any shipped plugin (the harness itself ships only pentest tools).
CALC_PLUGIN = '''\
import ast
import operator
from collections.abc import Callable

from qwen_harness.catalog import Tool, ToolContext
from qwen_harness.jsontypes import JsonObject

_OPERATORS: dict[type[ast.operator], Callable[[float, float], float]] = {
    ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul,
    ast.Div: operator.truediv, ast.Mod: operator.mod,
}


def _evaluate(node: ast.expr) -> float:
    match node:
        case ast.Constant(value=int() | float() as value):
            return value
        case ast.UnaryOp(op=ast.USub(), operand=operand):
            return -_evaluate(operand)
        case ast.BinOp(left=left, op=op, right=right) if type(op) in _OPERATORS:
            return _OPERATORS[type(op)](_evaluate(left), _evaluate(right))
    raise ValueError("only numbers, brackets and + - * / % are supported")


def _calculate(arguments: JsonObject, context: ToolContext) -> str:
    return str(_evaluate(ast.parse(str(arguments["expression"]), mode="eval").body))


TOOLS = (
    Tool(
        name="calculator",
        title="Calculator",
        description="Work out one short arithmetic expression.",
        parameters={
            "type": "object",
            "additionalProperties": False,
            "required": ["expression"],
            "properties": {"expression": {"type": "string", "maxLength": 500}},
        },
        run=_calculate,
    ),
)
'''


ASKS_SUMMARY = "Fill in the progress summary"


def summary(text: str) -> dict[str, object]:
    return {"content": json.dumps({name: text for name in session.SUMMARY_FIELDS})}


class AppCase(unittest.TestCase):
    def setUp(self) -> None:
        self.folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.folder, True)
        self.project = self.folder / "project"
        for name in ("agents", "checks", "plugins", "prompts", "skills"):
            shutil.copytree(PROJECT / name, self.project / name)
        # An agent and a generic tool of its own, so changing, adding or removing shipped plugins never breaks a
        # test: the tool set is pinned, so plugin tools do not swell the prompt or the compaction token budget.
        (self.project / "agents/general.md").write_text(
            "---\ntitle: Test\ndescription: d\n"
            "tools: [run_shell, run_python, read_file, write_file, edit_file, list_files, calculator]\n"
            "---\nYou are a test agent."
        )
        (self.project / "plugins/calc.py").write_text(CALC_PLUGIN)
        patch = mock.patch.object(llm, "RETRY_DELAYS_SECONDS", (0.01, 0.01, 0.01))
        patch.start()
        self.addCleanup(patch.stop)
        self.start_app(self.folder / "data")

    def start_app(self, data: Path) -> None:
        data.mkdir(exist_ok=True)
        self.manager = RunManager(self.project, data)
        self.server = Server(("127.0.0.1", 0), build_handler(self.manager, self.project))
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.addCleanup(self.manager._lock_file.close)

    def model(self, script) -> FakeOllama:
        fake = FakeOllama(script)
        self.addCleanup(fake.close)
        self.fake = fake
        return fake

    def raw(self, method: str, path: str, body: bytes | None, headers: dict[str, str]) -> tuple[int, bytes]:
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
        connection.request(method, path, body, headers)
        response = connection.getresponse()
        data = response.read()
        connection.close()
        return response.status, data

    def api(self, method: str, path: str, body: object = None):
        data = json.dumps(body).encode() if method in ("POST", "PATCH") else None
        status, answer = self.raw(method, path, data, {"Content-Type": "application/json"})
        return status, json.loads(answer)

    def launch(self, *steps: str, **settings: object) -> str:
        spec = {"agent": "general", "steps": steps or ["do it"], "model": MODEL, "base_url": self.fake.url, **settings}
        status, run = self.api("POST", "/api/runs", spec)
        self.assertEqual(status, 201, run)
        return run["id"]

    def finished(self, run_id: str) -> dict:
        for _ in range(600):
            run = self.api("GET", f"/api/runs/{run_id}")[1]
            if run["status"] not in ("queued", "running"):
                return run
            time.sleep(0.05)
        self.fail(f"run did not end: {run}")

    def nodes(self, run_id: str) -> list:
        return list(read_nodes(self.manager.trace_path(run_id)).values())


class ModelSettings(AppCase):
    def test_model_info_reads_metadata_without_generation(self) -> None:
        fake = self.model(lambda body, n: submit())
        path = f"/api/model-info?base_url={fake.url}&model="
        status, info = self.api("GET", path + MODEL)
        self.assertEqual(status, 200, info)
        self.assertEqual(info["model_context"], 65536)
        self.assertEqual(info["parameters"], "temperature 0.5")
        self.assertFalse(info["loaded"])
        self.assertIsNone(info["active_context"])
        status, error = self.api("GET", path + "missing")
        self.assertEqual(status, 502)
        self.assertIn("model not found", error["error"])
        self.assertEqual(fake.requests, [])

    def test_explicit_options_reach_each_request(self) -> None:
        fake = self.model(lambda body, n: submit())
        run = self.finished(self.launch("first", "second", context_window=32768, max_output_tokens=4096,
                                        temperature=0, whole_model_on_gpu=False))
        self.assertEqual(run["status"], "done", run)
        self.assertEqual(len(fake.requests), 2)
        for request in fake.requests:
            self.assertEqual(request["options"], {"num_ctx": 32768, "num_predict": 4096, "temperature": 0})

    def test_oversized_output_rejected_before_generation(self) -> None:
        fake = self.model(lambda body, n: submit())
        status, error = self.api("POST", "/api/runs", {"agent": "general", "steps": ["test"], "base_url": fake.url,
                                                       "context_window": 8192, "max_output_tokens": 2049})
        self.assertEqual(status, 400)
        self.assertIn("quarter", error["error"])
        self.assertEqual(fake.requests, [])


class HappyPath(AppCase):
    def test_tool_then_submit_is_recognised_as_done(self) -> None:
        def script(body, n):
            if n == 1:
                return {"calls": [call("run_python", code="open('a.txt','w').write('hi'); print(6*7)")]}
            self.assertEqual(body["messages"][-1]["content"].strip(), "stdout:\n42")
            self.assertEqual(body["messages"][2]["thinking"], "hmm")
            return submit(files=["/work/a.txt"])

        self.model(script)
        run_id = self.launch()
        run = self.finished(run_id)
        self.assertEqual(run["status"], "done", run)
        self.assertEqual(run["results"][0]["answer"], "done")
        nodes = self.nodes(run_id)
        self.assertEqual(nodes[0].type, "trigger")
        self.assertEqual(nodes[-1].type, "finish")
        known = {node.id for node in nodes}
        for node in nodes[1:]:
            self.assertTrue(node.parents and set(node.parents) <= known, node)
            self.assertNotEqual(node.status, "running")
        options = self.fake.requests[0]["options"]
        self.assertEqual((options["num_ctx"], options["num_predict"]), (114688, 16384))
        self.assertEqual(options["num_gpu"], 999)
        self.assertIs(self.fake.requests[0]["think"], True)
        self.assertEqual([f["path"] for f in self.api("GET", f"/api/runs/{run_id}/files")[1]["files"]], ["/work/a.txt"])

    def test_steps_run_in_order_and_pass_results_on(self) -> None:
        self.model(lambda body, n: submit(answer=f"answer {n}"))
        run = self.finished(self.launch("first", "second"))
        self.assertEqual([r["answer"] for r in run["results"]], ["answer 1", "answer 2"])
        self.assertIn("answer 1", self.fake.requests[1]["messages"][-1]["content"])

    def test_event_stream_ends_after_every_node(self) -> None:
        self.model(lambda body, n: submit())
        run_id = self.launch()
        _, data = self.raw("GET", f"/api/runs/{run_id}/events", None, {})
        events = [part.split(b"\n")[0] for part in data.strip().split(b"\n\n")]
        self.assertEqual(events[-1], b"event: end")
        self.assertIn(b"Finished", data)


class ModelMisbehaves(AppCase):
    def test_false_claims_are_sent_back(self) -> None:
        def script(body, n):
            if n == 1:
                return submit(files=["/work/ghost.png"], sources=["https://made-up.example/page"])
            self.assertIn("ghost.png does not exist", body["messages"][-1]["content"])
            self.assertIn("never appeared", body["messages"][-1]["content"])
            return submit()

        self.model(script)
        self.assertEqual(self.finished(self.launch())["status"], "done")

    def test_plain_talk_is_not_success(self) -> None:
        self.model(lambda body, n: {"content": 'All done! "ok": true'})
        run = self.finished(self.launch(max_attempts=2))
        self.assertEqual(run["status"], "failed")
        self.assertEqual(len(self.fake.requests), 5 + 1 + 5, "a summary is written between the attempts")

    def test_cut_off_reply_runs_nothing(self) -> None:
        def script(body, n):
            if n == 1:
                return {"calls": [call("write_file", path="x", content="half")], "done_reason": "length"}
            self.assertIn("cut off", body["messages"][-1]["content"])
            self.assertNotIn("tool_calls", body["messages"][-2])
            return submit()

        self.model(script)
        run_id = self.launch()
        self.assertEqual(self.finished(run_id)["status"], "done")
        self.assertEqual(self.api("GET", f"/api/runs/{run_id}/files")[1]["files"], [])

    def test_bad_tools_and_arguments_come_back_as_errors(self) -> None:
        def script(body, n):
            if n == 1:
                return {"calls": [call("nope"), call("read_file", path="/etc/passwd"), call("read_file", wrong=1),
                                  call("run_shell", command="exit 3")]}  # fmt: skip
            texts = [m["content"] for m in body["messages"][-4:]]
            for text, expected in zip(texts, ("no tool named", "outside", "not valid", "exit code 3"), strict=True):
                self.assertIn(expected, text)
            return submit()

        self.model(script)
        self.assertEqual(self.finished(self.launch())["status"], "done")

    def test_tool_cap_answers_every_call(self) -> None:
        def script(body, n):
            if n == 1:
                return {"calls": [call("calculator", expression="1+1")] * 3}
            tools = [m for m in body["messages"] if m["role"] == "tool"]
            self.assertEqual(len(tools), 3)
            self.assertIn("Not run", tools[1]["content"])
            return submit()

        self.model(script)
        self.assertEqual(self.finished(self.launch(max_tool_calls_per_turn=1))["status"], "done")

    def test_repeating_the_same_call_is_pointed_out(self) -> None:
        def script(body, n):
            if n <= 3:
                return {"calls": [call("calculator", expression="2+2")]}
            self.assertIn("3 times", body["messages"][-1]["content"])
            return submit()

        self.model(script)
        self.assertEqual(self.finished(self.launch())["status"], "done")

    def test_server_errors_and_drops_are_retried(self) -> None:
        self.model(lambda body, n: {1: 500, 2: {"drop": True}}.get(n) or submit())
        run_id = self.launch()
        self.assertEqual(self.finished(run_id)["status"], "done")
        self.assertEqual(sum("trying again" in node.title for node in self.nodes(run_id)), 2)

    def test_full_graphics_card_is_explained(self) -> None:
        fake = self.model(lambda body, n: 400)
        run = self.finished(self.launch(whole_model_on_gpu=False))
        self.assertNotIn("num_gpu", fake.requests[0]["options"])
        self.assertIn("Close other programs", run["message"])

    def test_unknown_model_is_explained(self) -> None:
        self.model(lambda body, n: submit())
        run = self.finished(self.launch(model="missing"))
        self.assertEqual(run["status"], "interrupted")
        self.assertIn("not installed", run["message"])

    def test_unreachable_ollama_then_continue(self) -> None:
        fake = self.model(lambda body, n: 400 if n == 1 else submit())
        run_id = self.launch()
        run = self.finished(run_id)
        self.assertEqual(run["status"], "interrupted")
        self.api("POST", f"/api/runs/{run_id}/resume", {})
        self.assertEqual(self.finished(run_id)["status"], "done")
        self.assertEqual(len(fake.requests), 2)

    def test_strange_text_survives_the_whole_trip(self) -> None:
        text = "<script>alert(1)</script> `x` \"q\" {{today}} \u2028 \x85 😀 العربية $HOME"
        self.model(lambda body, n: submit(answer=text))
        run_id = self.launch(text)
        self.assertEqual(self.finished(run_id)["results"][0]["answer"], text)
        self.assertIn(text, self.fake.requests[0]["messages"][1]["content"])
        self.assertIn(text, self.nodes(run_id)[0].input)


class LongRunning(AppCase):
    def test_a_long_job_trims_and_keeps_rules(self) -> None:
        def script(body, n):
            self.assertIn("NEVER touch prod.db", body["messages"][1]["content"])
            self.assertLess(sum(len(m["content"]) for m in body["messages"]) / 3, 8192)
            if ASKS_SUMMARY in body["messages"][-1]["content"]:
                return summary("progress so far")
            if n > 120:
                return submit()
            code = f"print('line {n} ' * 400)"
            return {"calls": [call("run_python", code=code)], "tokens": sum(len(m["content"]) for m in body["messages"]) // 3}

        self.model(script)
        run_id = self.launch("NEVER touch prod.db. Work hard.", context_window=8192, max_output_tokens=1024)
        run = self.finished(run_id)
        self.assertEqual(run["status"], "done", run)
        trims = [node for node in self.nodes(run_id) if node.type == "trim"]
        self.assertGreater(len(trims), 3)

    def test_conversation_travels_to_the_next_step(self) -> None:
        def script(body, n):
            if n == 1:
                return {"calls": [call("calculator", expression="40+2")], "thinking": "SECRET FINDING"}
            if n == 3:
                texts = [m["content"] for m in body["messages"]]
                self.assertIn("42", texts)
                self.assertIn("Accepted.", texts)
                self.assertIn("second task", texts[-1])
                self.assertIn("first task", texts[1])
            return submit()

        self.model(script)
        run = self.finished(self.launch("first task", "second task"))
        self.assertEqual((run["status"], len(self.fake.requests)), ("done", 3), run)

    def test_compaction_happens_inside_the_task_at_the_chosen_level(self) -> None:
        def script(body, n):
            messages = body["messages"]
            if ASKS_SUMMARY in messages[-1]["content"]:
                return summary("SUMMARY 77")
            if "SUMMARY 77" in messages[1]["content"]:
                self.assertIn("NEVER touch prod.db", messages[1]["content"])
                self.assertNotIn("first task", messages[1]["content"].split("# Your task now")[1].split("# Results")[0])
                return submit()
            if n == 1:
                return submit()
            return {"calls": [call("calculator", expression="1+1")], "content": "x" * 4000, "tokens": 8192 * (n - 1) // 5}

        self.model(script)
        run_id = self.launch(
            "first task", "NEVER touch prod.db", context_window=8192, max_output_tokens=1024, max_attempts=1
        )
        self.assertEqual(self.finished(run_id)["status"], "done")
        nodes = self.nodes(run_id)
        self.assertEqual([node.title for node in nodes if node.type == "trim"], ["Compacted its memory"])
        self.assertEqual(sum(node.type == "task" for node in nodes), 2)
        self.assertEqual([node.type for node in nodes[-4:]], ["trim", "think", "check", "finish"])

    def test_an_empty_summary_is_shown_and_the_task_goes_on(self) -> None:
        def script(body, n):
            if ASKS_SUMMARY in body["messages"][-1]["content"]:
                return {"content": ""}
            if "No summary could be written" in body["messages"][1]["content"]:
                return submit()
            return {"calls": [call("calculator", expression="1+1")], "content": "x" * 4000, "tokens": 7000}

        self.model(script)
        run_id = self.launch(context_window=8192, max_output_tokens=1024)
        self.assertEqual(self.finished(run_id)["status"], "done")
        self.assertIn("problem", [node.status for node in self.nodes(run_id) if node.type == "trim"])

    def test_stop_between_steps_continues_the_same_conversation(self) -> None:
        def script(body, n):
            if n == 2:
                return {"hang": 1000}
            if n == 3:
                self.assertIn("Accepted.", [m["content"] for m in body["messages"]])
            return submit()

        self.model(script)
        run_id = self.launch("one", "two")
        while len(self.fake.requests) < 2:
            time.sleep(0.02)
        self.api("POST", f"/api/runs/{run_id}/stop", {})
        self.assertEqual(self.finished(run_id)["status"], "stopped")
        self.api("POST", f"/api/runs/{run_id}/resume", {})
        self.assertEqual(self.finished(run_id)["status"], "done")

    def test_stop_interrupts_the_model_and_continue_keeps_progress(self) -> None:
        def script(body, n):
            if n == 1:
                return {"calls": [call("calculator", expression="40+2")]}
            if n == 2:
                return {"hang": 1000}
            self.assertEqual(body["messages"][-1]["content"], "42")
            return submit()

        self.model(script)
        run_id = self.launch()
        while len(self.fake.requests) < 2:
            time.sleep(0.02)
        started = time.monotonic()
        self.assertEqual(self.api("POST", f"/api/runs/{run_id}/stop", {})[0], 200)
        self.assertEqual(self.finished(run_id)["status"], "stopped")
        self.assertLess(time.monotonic() - started, 2)
        self.api("POST", f"/api/runs/{run_id}/resume", {})
        self.assertEqual(self.finished(run_id)["status"], "done")

    def test_stop_kills_a_running_command(self) -> None:
        self.model(lambda body, n: {"calls": [call("run_shell", command="sleep 300")]})
        run_id = self.launch()
        while not any(node.type == "tool" for node in self.nodes(run_id)):
            time.sleep(0.05)
        self.api("POST", f"/api/runs/{run_id}/stop", {})
        self.assertEqual(self.finished(run_id)["status"], "stopped")

    def test_restart_finds_the_run_and_continues_it(self) -> None:
        self.model(lambda body, n: [{"calls": [call("calculator", expression="40+2")]}, {"hang": 100}, submit()][n - 1])
        run_id = self.launch()
        while len(self.fake.requests) < 2:
            time.sleep(0.02)
        copy = self.folder / "after-crash"
        shutil.copytree(self.folder / "data", copy)
        with (copy / "runs" / run_id / "trace.jsonl").open("a") as sink:
            sink.write('{"half a li')
        self.api("POST", f"/api/runs/{run_id}/stop", {})
        self.finished(run_id)
        self.start_app(copy)
        run = self.api("GET", f"/api/runs/{run_id}")[1]
        self.assertEqual(run["status"], "interrupted")
        self.assertFalse([node for node in self.nodes(run_id) if node.status == "running"])
        self.api("POST", f"/api/runs/{run_id}/resume", {})
        self.assertEqual(self.finished(run_id)["status"], "done")

    def test_jobs_take_turns_and_a_waiting_one_can_be_cancelled(self) -> None:
        self.model(lambda body, n: {"hang": 30, **submit()})
        runs = [self.launch() for _ in range(3)]
        self.assertEqual(self.api("GET", f"/api/runs/{runs[2]}")[1]["status"], "queued")
        self.api("POST", f"/api/runs/{runs[1]}/stop", {})
        self.assertEqual([self.finished(run)["status"] for run in runs], ["done", "stopped", "done"])


class PromptFiles(AppCase):
    def test_edited_prompt_files_are_used(self) -> None:
        (self.project / "agents/general.md").write_text("---\ntitle: t\ndescription: d\n---\nYou are PARROT-9.")
        (self.project / "prompts/nudge.md").write_text("MY OWN NUDGE")
        self.model(lambda body, n: {"content": "hello"} if n == 1 else submit())
        self.assertEqual(self.finished(self.launch())["status"], "done")
        system = self.fake.requests[0]["messages"][0]["content"]
        self.assertTrue(system.startswith("You are PARROT-9."))
        self.assertNotIn("{{", system)
        self.assertEqual(self.fake.requests[1]["messages"][-1]["content"], "MY OWN NUDGE")

    def test_a_broken_prompt_file_is_reported_and_blocks_jobs(self) -> None:
        self.model(lambda body, n: submit())
        (self.project / "prompts/brief.md").write_text("{{tsak}}")
        self.assertIn("unknown placeholder tsak", " ".join(self.api("GET", "/api/catalog")[1]["problems"]))
        status, answer = self.api("POST", "/api/runs", {"steps": ["x"], "agent": "general"})
        self.assertEqual(status, 400)
        self.assertIn("brief", answer["error"])

    def test_plugins_can_be_added_and_a_broken_one_is_reported(self) -> None:
        source = (self.project / "plugins/calc.py").read_text()
        (self.project / "plugins/mine.py").write_text(source.replace('name="calculator"', 'name="mine"'))
        (self.project / "plugins/broken.py").write_text("import nothing_like_this")
        catalog = load_catalog(self.project)
        self.assertIn("mine", catalog.tools)
        self.assertIn("nothing_like_this", " ".join(catalog.problems))


class Stuck(AppCase):
    """Every way of getting stuck has to be noticed, explained to the model and, if nothing helps, stopped."""

    def titles(self, run_id: str) -> list[str]:
        return [node.title for node in self.nodes(run_id)]

    def test_thinking_in_circles_is_interrupted_and_notes_are_kept(self) -> None:
        loop = "Wait, maybe the header is parsed twice here. Let me check the header parsing once more from the start. "

        def script(body, n):
            if n == 1:
                return {"stream": ["The answer is in file KEEPME.txt. ", *[loop] * 3000]}
            self.assertIn("KEEPME.txt", body["messages"][-2]["content"])
            self.assertLess(len(body["messages"][-2]["content"]), 1000)
            self.assertIn("repeating yourself", body["messages"][-1]["content"])
            self.assertIs(body["think"], False)
            return submit()

        self.model(script)
        run_id = self.launch(max_thinking_tokens=None)
        self.assertEqual(self.finished(run_id)["status"], "done")
        self.assertIn("Thinking went in circles", self.titles(run_id))

    def test_overlong_thinking_is_interrupted_and_kept(self) -> None:
        def script(body, n):
            if n == 1:
                return {"stream": [f"idea {i} about part {i * 7} of the plan\n" for i in range(5000)]}
            if n == 2:
                self.assertRegex(body["messages"][-2]["content"], "idea 2[0-9][0-9] about")
                return {"calls": [call("calculator", expression="1+1")]}
            self.assertIs(body["think"], True)
            return submit()

        self.model(script)
        run_id = self.launch(max_thinking_tokens=200)
        self.assertEqual(self.finished(run_id)["status"], "done")
        self.assertIn("Thought for too long", self.titles(run_id))
        self.assertGreaterEqual(self.fake.disconnects, 1)

    def test_a_cut_off_reply_keeps_its_thinking(self) -> None:
        def script(body, n):
            if n == 1:
                return {"thinking": "the port must be 4711", "done_reason": "length"}
            self.assertIn("the port must be 4711", body["messages"][-2]["content"])
            return submit()

        self.model(script)
        self.assertEqual(self.finished(self.launch())["status"], "done")

    def test_repeated_calls_are_warned_about_then_stopped(self) -> None:
        self.model(lambda body, n: {"calls": [call("calculator", expression="1+1")]}
                   if ASKS_SUMMARY not in body["messages"][-1]["content"] else summary("summary"))  # fmt: skip
        run_id = self.launch(max_attempts=1)
        run = self.finished(run_id)
        self.assertEqual(run["status"], "failed")
        self.assertIn("repeating itself", run["message"])
        self.assertEqual(len(self.fake.requests), 3 * guard.STUCK_LIMIT)
        self.assertEqual(self.titles(run_id).count("Noticed it was repeating itself"), guard.STUCK_LIMIT)

    def test_two_calls_taking_turns_are_a_loop_too(self) -> None:
        def script(body, n):
            if "going in circles" in body["messages"][-1]["content"]:
                return submit()
            return {"calls": [call("calculator", expression=f"1+{n % 2}")]}

        self.model(script)
        self.assertEqual(self.finished(self.launch())["status"], "done")
        self.assertEqual(len(self.fake.requests), 6)

    def test_same_error_after_different_tries_is_noticed(self) -> None:
        def script(body, n):
            if "same error came back" in body["messages"][-1]["content"]:
                return submit()
            return {"calls": [call("run_shell", command=f"echo {n} > try.txt; echo 'line {n}: fatal error: x.h' >&2; exit 1")]}

        self.model(script)
        self.assertEqual(self.finished(self.launch())["status"], "done")
        self.assertEqual(len(self.fake.requests), guard.SAME_ERROR_LIMIT + 1)

    def test_changing_a_file_back_and_forth_is_a_loop(self) -> None:
        def script(body, n):
            if "going in circles" in body["messages"][-1]["content"]:
                return submit()
            return {"calls": [call("write_file", path="a.txt", content=f"version {n % 2}")]}

        self.model(script)
        self.assertEqual(self.finished(self.launch())["status"], "done")
        self.assertLessEqual(len(self.fake.requests), 7)

    def test_searches_that_find_nothing_are_not_the_same_error(self) -> None:
        def script(body, n):
            self.assertNotIn("going in circles", json.dumps(body["messages"][2:]))
            return submit() if n > 8 else {"calls": [call("run_shell", command=f"echo x | grep {n}")]}

        self.model(script)
        self.assertEqual(self.finished(self.launch())["status"], "done")

    def test_running_the_same_test_after_each_edit_is_not_a_loop(self) -> None:
        def script(body, n):
            self.assertNotIn("going in circles", json.dumps(body["messages"][2:]))
            if n > 20:
                return submit()
            if n % 2:
                return {"calls": [call("write_file", path="a.txt", content=f"version {n}")]}
            return {"calls": [call("run_shell", command="test -f a.txt && echo ok")]}

        self.model(script)
        self.assertEqual(self.finished(self.launch())["status"], "done")

    def test_a_new_attempt_starts_from_a_summary(self) -> None:
        def script(body, n):
            last = body["messages"][-1]["content"]
            if ASKS_SUMMARY in last:
                self.assertIn("next_action", body["format"]["required"])
                return summary("LEARNED: the lid is glued")
            if "LEARNED: the lid is glued" in last:
                self.assertEqual(len(body["messages"]), 2)
                self.assertIn("Take a different approach", last)
                return submit()
            return {"calls": [call("calculator", expression="1+1")]}

        self.model(script)
        self.assertEqual(self.finished(self.launch(max_attempts=2))["status"], "done")

    def test_a_slow_model_is_warned_before_its_next_turn_would_be_too_late(self) -> None:
        def script(body, n):
            if "You have" in body["messages"][-1]["content"]:
                return submit()
            time.sleep(1.7)
            return {"calls": [call("run_shell", command=f"echo {n}")]}

        self.model(script)
        with mock.patch.object(job, "SECONDS_PER_MINUTE", 4):
            run = self.finished(self.launch(max_minutes=1))
        self.assertEqual((run["status"], len(self.fake.requests)), ("done", 2))

    def test_near_the_limit_only_handing_in_still_works(self) -> None:
        def script(body, n):
            if "no time left for this" in body["messages"][-1]["content"]:
                return submit()
            return {"calls": [call("write_file", path="count.txt", content=str(n))]}

        self.model(script)
        run_id = self.launch(max_turns=6)
        self.assertEqual((self.finished(run_id)["status"], len(self.fake.requests)), ("done", 6))
        self.assertEqual((self.folder / "data/runs" / run_id / "work/count.txt").read_text(), "4")

    def test_blocked_is_asked_twice_then_waits_for_the_person(self) -> None:
        def script(body, n):
            if any("The person answered:\nblue" in m["content"] for m in body["messages"]):
                return submit()
            return {"calls": [call("report_blocked", reason="no colour given", tried=["looked"], need="Which colour?")]}

        self.model(script)
        run_id = self.launch()
        run = self.finished(run_id)
        self.assertEqual((run["status"], len(self.fake.requests)), ("blocked", 2))
        self.assertIn("Which colour?", run["message"])
        self.api("POST", f"/api/runs/{run_id}/resume", {"answer": "blue"})
        self.assertEqual(self.finished(run_id)["status"], "done")

    def test_time_limit_warns_first_then_stops_and_continue_works(self) -> None:
        def script(body, n):
            if n > 2 and "You have" in body["messages"][-1]["content"]:
                return submit()
            return {"calls": [call("run_shell", command=f"echo {n}; sleep 0.2")]}

        self.model(script)
        with mock.patch.object(job, "SECONDS_PER_MINUTE", 2):
            run_id = self.launch(max_minutes=1)
            self.assertEqual(self.finished(run_id)["status"], "done")
            self.model(lambda body, n: {"calls": [call("run_shell", command=f"echo {n}; sleep 0.2")]})
            run_id = self.launch(max_minutes=1)
            run = self.finished(run_id)
            self.assertEqual(run["status"], "failed")
            self.assertIn("limit of 1 minutes", run["message"])
        self.fake.script = lambda body, n: submit()
        self.api("POST", f"/api/runs/{run_id}/resume", {})
        self.assertEqual(self.finished(run_id)["status"], "done")

    def test_raising_max_minutes_while_running_prevents_the_cutoff(self) -> None:
        extended = threading.Event()

        def script(body, n):
            if "You have" in body["messages"][-1]["content"]:
                return submit()
            if n == 1:
                extended.wait(3)  # hold the first turn so the limit can be raised before the short deadline bites
            if n >= 3:
                return submit()
            return {"calls": [call("run_shell", command=f"echo {n}; sleep 0.2")]}

        self.model(script)
        with mock.patch.object(job, "SECONDS_PER_MINUTE", 1):  # a minute counts as a second, so the first deadline is ~1s
            run_id = self.launch(max_minutes=1)
            while len(self.fake.requests) < 1:
                time.sleep(0.02)
            status, run = self.api("PATCH", f"/api/runs/{run_id}", {"max_minutes": 600})
            self.assertEqual((status, run["spec"]["max_minutes"]), (200, 600))
            extended.set()
            run = self.finished(run_id)
        self.assertEqual(run["status"], "done")

    def test_changing_max_minutes_validates_and_guards(self) -> None:
        def script(body, n):
            if n == 1:
                return {"hang": 1000}
            return submit()

        self.model(script)
        run_id = self.launch()
        while len(self.fake.requests) < 1:
            time.sleep(0.02)
        self.assertEqual(self.api("PATCH", f"/api/runs/{run_id}", {"max_minutes": 7})[1]["spec"]["max_minutes"], 7)
        self.assertEqual(self.api("GET", f"/api/runs/{run_id}")[1]["spec"]["max_minutes"], 7)
        self.assertEqual(self.api("PATCH", f"/api/runs/{run_id}", {"max_minutes": None})[0], 200)
        for bad in ({"max_minutes": 0}, {"max_minutes": -3}, {"max_minutes": 1.5}, {"max_minutes": True}, {"nope": 1}, {"max_minutes": 5, "x": 1}):
            self.assertEqual(self.api("PATCH", f"/api/runs/{run_id}", bad)[0], 400, bad)
        self.assertEqual(self.api("PATCH", "/api/runs/none", {"max_minutes": 5})[0], 404)
        self.api("POST", f"/api/runs/{run_id}/stop", {})
        self.finished(run_id)
        self.assertEqual(self.api("PATCH", f"/api/runs/{run_id}", {"max_minutes": 5})[0], 409)


class Reading(AppCase):
    def test_a_long_file_is_read_in_parts_without_gaps(self) -> None:
        lines = [f"row {n} " + "x" * (n % 90) for n in range(1, 3001)]
        seen: list[str] = []

        def script(body, n):
            if n == 1:
                return {"calls": [call("run_python", code="open('big.txt', 'w').write('\\n'.join(f'row {n} ' + 'x' * (n % 90) for n in range(1, 3001)))")]}
            start = 1
            if n > 2:
                head, _, text = body["messages"][-1]["content"].partition("\n")
                seen.extend(text.split("\n"))
                if "Go on" not in head:
                    return submit()
                start = int(head.split("start_line ")[1].rstrip("]"))
            return {"calls": [call("read_file", path="big.txt", start_line=start, line_count=2000)]}

        self.model(script)
        run_id = self.launch(context_window=65536)
        self.assertEqual(self.finished(run_id)["status"], "done")
        self.assertEqual(seen, lines)
        self.assertFalse((self.folder / "data/runs" / run_id / "work/.outputs").exists(), "nothing had to be cut and saved again")

    def test_editing_a_file_is_exact_or_changes_nothing(self) -> None:
        steps = [
            (("write_file", {"path": "a.c", "content": "int a = 1;\nint b = 2;\nint c = 2;\n"}), "Wrote"),
            (("edit_file", {"path": "a.c", "old_text": "int  b = 2;", "new_text": "x"}), "closest place is line 2"),
            (("edit_file", {"path": "a.c", "old_text": "= 2;", "new_text": "x"}), "2 times"),
            (("edit_file", {"path": "a.c", "old_text": "int b = 2;\n", "new_text": ""}), "int a = 1;\nint c = 2;"),
            (("edit_file", {"path": "../../run.json", "old_text": "id", "new_text": "x"}), "outside"),
        ]

        def script(body, n):
            if n > 1:
                self.assertIn(steps[n - 2][1], body["messages"][-1]["content"])
            return submit(files=["a.c"]) if n > len(steps) else {"calls": [call(steps[n - 1][0][0], **steps[n - 1][0][1])]}

        self.model(script)
        run_id = self.launch()
        self.assertEqual(self.finished(run_id)["status"], "done")
        self.assertEqual((self.folder / "data/runs" / run_id / "work/a.c").read_text(), "int a = 1;\nint c = 2;\n")

    def test_tmp_lasts_for_the_whole_job(self) -> None:
        def script(body, n):
            if n == 3:
                self.assertIn("kept", body["messages"][-1]["content"])
            return submit() if n == 3 else {"calls": [call("run_shell", command=["echo kept > /tmp/a", "cat /tmp/a"][n - 1])]}

        self.model(script)
        self.assertEqual(self.finished(self.launch())["status"], "done")

    def test_installed_packages_are_found_by_both_python_tools(self) -> None:
        def script(body, n):
            if n > 2:
                self.assertIn("found it", body["messages"][-1]["content"])
            return submit() if n > 3 else {"calls": [
                call("run_shell", command="mkdir -p $PIP_TARGET && echo 'print(\"found it\")' > $PIP_TARGET/mypackage.py"),
                call("run_shell", command="python3 -c 'import mypackage'"), call("run_python", code="import mypackage"),
            ][n - 1 : n]}  # fmt: skip

        self.model(script)
        self.assertEqual(self.finished(self.launch())["status"], "done")

    def test_one_very_long_line_is_explained(self) -> None:
        def script(body, n):
            if n == 1:
                return {"calls": [call("run_python", code="open('a.txt', 'w').write('y' * 99999 + '\\nend')")]}
            if n == 2:
                return {"calls": [call("read_file", path="a.txt")]}
            self.assertIn("Line 1 is 99999 characters long", body["messages"][-1]["content"])
            self.assertIn("start_line 2", body["messages"][-1]["content"])
            return submit()

        self.model(script)
        self.assertEqual(self.finished(self.launch())["status"], "done")


class Customise(AppCase):
    """A new purpose must only take new files."""

    def add(self, name: str, text: str) -> None:
        (self.project / name).write_text(text)

    def agent(self, settings: str) -> None:
        self.add("agents/mine.md", f"---\ntitle: Mine\ndescription: d\n{settings}\n---\nYou are MINE.")

    def test_one_file_makes_an_agent(self) -> None:
        self.agent("tools: [calculator]\nresult:\n  score: number, 0 to 10\n  verdict: [good, bad]\nsettings:\n  temperature: 0.1")
        good = {**submit()["calls"][0]["arguments"], "score": 3, "verdict": "good"}
        self.model(lambda body, n: submit() if n == 1 else {"calls": [{"name": "submit_result", "arguments": good}]})
        run = self.finished(self.launch(agent="mine"))
        self.assertEqual((run["status"], run["results"][0]["verdict"]), ("done", "good"))
        first = self.fake.requests[0]
        self.assertTrue(first["messages"][0]["content"].startswith("You are MINE."))
        self.assertEqual({t["function"]["name"] for t in first["tools"]},
                         {"calculator", "read_skill", "submit_result", "report_blocked"})  # fmt: skip
        self.assertEqual(first["options"]["temperature"], 0.1)

    def test_only_allowed_commands_exist(self) -> None:
        self.agent("commands: [ls]\ninternet: false")
        seen = []

        def script(body, n):
            seen.append(body["messages"][-1]["content"])
            commands = ["ls /work && echo fine", "curl --version", "/usr/bin/cat /etc/hosts", "echo x > /usr/bin/y"]
            return {"calls": [call("run_shell", command=commands[n - 1])]} if n <= 4 else (
                {"calls": [call("run_python", code="import socket; socket.create_connection(('1.1.1.1', 53), 3)")]}
                if n == 5 else submit())  # fmt: skip

        self.model(script)
        self.assertEqual(self.finished(self.launch(agent="mine"))["status"], "done")
        self.assertIn("fine", seen[1])
        self.assertIn("command not found", seen[2])
        self.assertIn("No such file", seen[3])
        self.assertIn("Read-only", seen[4])
        self.assertIn("unreachable", seen[5])

    def test_checks_can_be_python_shell_or_plain_language(self) -> None:
        self.agent("checks: [plain, by_shell, by_python]")
        self.add("checks/plain.md", "The answer must be polite.")
        self.add("checks/by_shell.sh", "grep -q two \"$1\" || { echo 'say two'; exit 1; }")
        self.add("checks/by_python.py", "def check(result, workspace):\n    return [] if 'one' in result['answer'] else ['say one']")

        def script(body, n):
            if "The answer must be polite." in body["messages"][-1]["content"]:
                self.assertEqual(len(body["messages"]), 2)
                polite = '"answer": "one two please"' in body["messages"][-1]["content"]
                return {"content": json.dumps({"problems": [] if polite else ["not polite"]})}
            last = body["messages"][-1]["content"]
            answer = "x" if n == 1 else "one two please" if "not polite" in last else "one two" if "say one" in last else "two"
            return submit(answer=answer)

        self.model(script)
        run_id = self.launch(agent="mine")
        self.assertEqual(self.finished(run_id)["results"][0]["answer"], "one two please")

    def test_a_stubborn_reviewer_cannot_block_forever(self) -> None:
        self.agent("checks: [plain]")
        self.add("checks/plain.md", "Never happy.")
        self.model(lambda body, n: {"content": '{"problems": ["no"]}'} if "Never happy" in body["messages"][-1]["content"] else submit())
        run_id = self.launch(agent="mine")
        self.assertEqual(self.finished(run_id)["status"], "done")
        self.assertIn("Check: plain skipped", [node.title for node in self.nodes(run_id)])

    def test_a_broken_check_stops_with_its_own_error(self) -> None:
        self.agent("checks: [bad]")
        self.add("checks/bad.py", "def check(result, workspace):\n    return 1 / 0")
        self.model(lambda body, n: submit())
        run_id = self.launch(agent="mine")
        run = self.finished(run_id)
        self.assertEqual(run["status"], "interrupted")
        self.assertIn("checks/bad is broken: ZeroDivisionError", run["message"])
        self.add("checks/bad.py", "def check(result, workspace):\n    return []")
        self.api("POST", f"/api/runs/{run_id}/resume", {})
        self.assertEqual(self.finished(run_id)["status"], "done")

    def test_broken_agents_are_explained_and_harm_nobody(self) -> None:
        for settings, words in (("tools: [nope]", "tool 'nope'"), ("checks: [nope]", "check 'nope'"),
                                ("typo: 1", "typo"), ("result:\n  a: colour", "colour"),
                                ("result:\n  answer: text", "always exist"), ("settings: {max_turns: x}", "max_turns"),
                                ("a: [", "mine.md")):  # fmt: skip
            with self.subTest(settings=settings):
                self.agent(settings)
                catalog = load_catalog(self.project)
                self.assertIn(words, " ".join(catalog.problems))
                self.assertIn("general", catalog.agents)
                status, answer = self.api("POST", "/api/runs", {"steps": ["x"], "agent": "mine"})
                self.assertEqual(status, 400)
                self.assertIn(words, answer["error"])

    def test_a_missing_command_warns_but_leaves_the_agent_usable(self) -> None:
        self.agent("commands: [ls, nope9]\ninternet: false")
        catalog = load_catalog(self.project)
        self.assertIn("nope9", " ".join(catalog.problems))
        self.assertIn("mine", catalog.agents)
        self.assertEqual(catalog.agents["mine"].commands, ("ls",))
        self.model(lambda body, n: submit())
        self.assertEqual(self.finished(self.launch(agent="mine"))["status"], "done")

    def test_the_template_is_valid(self) -> None:
        agent = parse_agent(PROJECT / "agents/_template.md")
        self.assertIn("score", agent.result_schema["properties"])
        with self.assertRaises(AgentError):
            parse_agent(PROJECT / "README.md")


class Security(AppCase):
    def test_other_websites_cannot_use_the_api(self) -> None:
        body = json.dumps({"steps": ["x"]}).encode()
        kind = {"Content-Type": "application/json"}
        self.assertEqual(self.raw("POST", "/api/runs", body, {**kind, "Origin": "http://evil.example"})[0], 403)
        self.assertEqual(self.raw("GET", "/api/runs", None, {"Host": "evil.example"})[0], 403)
        self.assertEqual(self.raw("POST", "/api/runs", body, {"Content-Type": "text/plain"})[0], 400)
        self.assertEqual(self.api("GET", "/api/runs")[1]["runs"], [])

    def test_bad_requests_are_explained(self) -> None:
        for spec in ({}, [], {"steps": []}, {"steps": ["  "]}, {"steps": "x"}, {"steps": ["x"], "typo": 1},
                     {"steps": ["x"], "max_attempts": 0}, {"steps": ["x"], "agent": "nope"},
                     {"steps": ["x"], "context_window": 8192}, {"steps": ["x"], "base_url": "file:///etc"},
                     {"steps": ["x"], "disabled_tools": ["zzz"]}):  # fmt: skip
            with self.subTest(spec=spec):
                status, answer = self.api("POST", "/api/runs", spec)
                self.assertEqual(status, 400)
                self.assertTrue(answer["error"])
        self.assertEqual(self.raw("POST", "/api/runs", b"{nope", {"Content-Type": "application/json"})[0], 400)
        self.assertEqual(self.api("GET", "/api/runs/none")[0], 404)
        self.assertEqual(self.api("POST", "/api/runs/none/stop", {})[0], 404)

    def test_paths_cannot_escape(self) -> None:
        self.model(lambda body, n: {"calls": [call("run_shell", command="ln -s /etc/passwd leak; ln -s / .outputs")]}
                   if n == 1 else submit())  # fmt: skip
        run_id = self.launch()
        self.finished(run_id)
        for path in ("../run.json", "/etc/passwd", "/work/../../run.json", "leak"):
            self.assertEqual(self.api("GET", f"/api/runs/{run_id}/file?path={path}")[0], 403, path)
        self.assertEqual(self.api("GET", "/static/../server.py")[0], 404)

    def test_sandbox_hides_the_home_folder(self) -> None:
        command = f"ls {Path.home()}; touch /usr/x; echo secret > /work/ok; ls /work; env"

        def script(body, n):
            if n == 1:
                return {"calls": [call("run_shell", command=command)]}
            output = body["messages"][-1]["content"]
            self.assertIn("ok", output)
            self.assertIn("Read-only", output)
            self.assertNotIn("Documents", output)
            self.assertNotIn("SSH", output)
            return submit()

        self.model(script)
        self.assertEqual(self.finished(self.launch())["status"], "done")

    def test_web_tools_refuse_private_addresses(self) -> None:
        for url in ("http://127.0.0.1:11434/", "http://localhost/", "http://192.168.1.1/", "http://169.254.169.254/",
                    "http://[::1]/"):  # fmt: skip
            with self.assertRaises(PermissionError):
                check_public(url)
        with self.assertRaises(ValueError):
            check_public("file:///etc/passwd")

    def test_two_apps_cannot_share_a_data_folder(self) -> None:
        with self.assertRaises(RunConflict):
            RunManager(self.project, self.folder / "data")


class Pieces(unittest.TestCase):
    def test_kv_cache_type_is_read_from_the_command_line(self) -> None:
        self.assertEqual(kv_cache_types([["llama-server", "-c", "1"]]), ["f16"])
        self.assertEqual(kv_cache_types([["llama-server", "--cache-type-k", "q8_0"]]), ["q8_0"])

    def test_page_text(self) -> None:
        self.assertEqual(html_to_text("<p>a&amp;b</p><script>x</script><div>c</div>"), "a&b\nc")
        page = '<a class="result__a" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fa.com%2Fx&rut=1">T</a>'
        self.assertEqual(parse_results(page), [("https://a.com/x", "T", "")])

    def test_head_is_never_changed_by_masking(self) -> None:
        head = [text_message("system", "s" * 9999), text_message("user", "u" * 9999)]
        self.assertEqual(context.mask([*head, *[text_message("assistant", "x")] * 9], "a", 2)[:2], head)

    def test_what_was_learned_is_written_down_before_output_is_dropped(self) -> None:
        turn = [text_message("assistant", "x"), text_message("tool", "t" * 9000)]
        messages = [text_message("system", "s"), text_message("user", "u"), *turn * 5]
        smaller = context.shrink(messages, "u", "a", lambda whole: f"SAW {len(whole)}")
        self.assertIn(f"SAW {len(messages)}", smaller[1].content)
        self.assertEqual(smaller[-4:], messages[-4:])

    def test_trace_survives_a_torn_line(self) -> None:
        path = Path(tempfile.mkdtemp()) / "t.jsonl"
        Trace(path).note("setup", "a", (), "", "")
        path.write_bytes(path.read_bytes() + b'{"id": "n')
        Trace(path).note("setup", "b", ("n1",), "", "")
        self.assertEqual([node.title for node in read_nodes(path).values()], ["a", "b"])


if __name__ == "__main__":
    unittest.main()
