import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from qwen_harness.llm import OllamaError, Reply
from qwen_harness.measurement.evidence import freeze, verified_bytes
from qwen_harness.measurement.judge import capture, evaluate
from qwen_harness.messages import text_message

EVIDENCE = b'[{"test_id":"one","answer":"blue","number":1},{"test_id":"two","answer":"other"}]'
LABELS = b'[{"test_id":"one","expected":{"answer":"blue","number":true},"points":{"answer":3,"number":1}},{"test_id":"two","expected":{"answer":"no"}}]'
MODEL = "judge:local"
LOCAL = {"installed": True, "remote": False, "digest": "example"}


def reply(text: str) -> Reply:
    return Reply(text_message("assistant", text), 10, 0, 30, 1.0, 30.0, False, None)


class JudgeTests(unittest.TestCase):
    def test_code_uses_typed_fields_and_weights_without_network(self) -> None:
        with patch("qwen_harness.measurement.judge.local_model", side_effect=AssertionError):
            r = evaluate(EVIDENCE, LABELS, "code", None)
        self.assertEqual(r["code"]["points"], 3)
        self.assertEqual(r["code"]["graded_maximum"], 5)
        self.assertNotIn("llm", r)

    def test_independent_modes(self) -> None:
        answers = [
            reply('{"answer":{"passed":true,"reason":"matches"},"number":{"passed":true,"reason":"equivalent"}}'),
            reply('{"answer":{"passed":false,"reason":"different"}}'),
        ]
        with (
            patch("qwen_harness.measurement.judge.local_model", return_value=LOCAL),
            patch("qwen_harness.measurement.judge.OllamaClient.chat", side_effect=answers) as chat,
        ):
            r = evaluate(EVIDENCE, LABELS, "both", MODEL)
        self.assertEqual(r["comparison"]["pass_fail_agreement"], 0.5)
        self.assertEqual(r["comparison"]["criterion_disagreements"], ["one"])
        self.assertEqual(r["comparison"]["cohen_kappa"], 0)
        first, second = chat.call_args_list
        self.assertEqual(first.args[2], ())
        self.assertEqual(len(second.args[1]), 2)
        self.assertEqual(json.loads(first.args[1][1].content)["evidence"], json.loads(EVIDENCE)[0])
        self.assertNotIn("blue", second.args[1][1].content)
        self.assertNotIn("criteria", json.loads(first.args[1][1].content))

    def test_invalid_output_and_failure_are_ungraded(self) -> None:
        with (
            patch("qwen_harness.measurement.judge.local_model", return_value=LOCAL),
            patch(
                "qwen_harness.measurement.judge.OllamaClient.chat",
                side_effect=[reply("{}"), OllamaError("down", False)],
            ),
        ):
            r = evaluate(EVIDENCE, LABELS, "both", MODEL)
        self.assertEqual(r["llm"]["statuses"], {"error": 2})
        self.assertIsNone(r["llm"]["fraction_of_graded"])
        self.assertEqual(r["code"]["graded"], 2)
        self.assertEqual(r["comparison"]["paired"], 0)

    def test_model_only(self) -> None:
        with (
            patch("qwen_harness.measurement.judge.local_model", return_value=LOCAL),
            patch(
                "qwen_harness.measurement.judge.OllamaClient.chat",
                return_value=reply('{"answer":{"passed":true,"reason":"matches"}}'),
            ),
            patch("qwen_harness.measurement.judge.exact", side_effect=AssertionError),
        ):
            r = evaluate(b'[{"test_id":"two","answer":"no"}]', LABELS, "llm", MODEL)
        self.assertNotIn("code", r)
        self.assertEqual(r["llm"]["statuses"], {"missing": 1, "pass": 1})

    def test_remote_model_refused_before_sending_evidence(self) -> None:
        with (
            patch("qwen_harness.measurement.judge.local_model", return_value={"installed": True, "remote": True}),
            patch("qwen_harness.measurement.judge.OllamaClient.chat", side_effect=AssertionError),
        ):
            r = evaluate(EVIDENCE, LABELS, "both", MODEL)
        self.assertEqual(r["llm"]["statuses"], {"error": 2})

    def test_invalid_and_duplicate_records(self) -> None:
        with self.assertRaises(ValueError):
            evaluate(b'[{"test_id":"a","test_id":"one"}]', LABELS, "code", None)
        with self.assertRaises(ValueError):
            evaluate(b'[{"test_id":"one"},{"test_id":"one"}]', LABELS, "code", None)
        r = evaluate(
            b'[{"test_id":"x","vulnerable":true,"cwe":0}]', b'[{"test_id":"x","is_real":false,"cwe":5}]', "code", None
        )
        self.assertEqual(r["code"]["statuses"], {"invalid": 1})

    def test_done_and_frozen_only(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            run, evidence, receipt = [Path(tmp) / name for name in ("run", "evidence", "receipt")]
            run.write_text('{"status":"running","results":[{"answer":"early"}]}')
            with self.assertRaises(ValueError):
                capture(run, "one", None, evidence)
            self.assertFalse(evidence.exists())
            run.write_text('{"status":"done","ended":1,"results":[{"answer":"early"},{"answer":"final"}]}')
            before = run.read_bytes()
            artifact = Path(tmp) / "notes.txt"
            artifact.write_text("final evidence")
            capture(run, "one", artifact, evidence)
            artifact.write_text("post-submission change")
            self.assertEqual(json.loads(evidence.read_text())[0]["evidence_text"], "final evidence")
            held = freeze(evidence, receipt)
            self.assertEqual(json.loads(verified_bytes(evidence, receipt, held))[0]["answer"], "final")
            self.assertEqual(run.read_bytes(), before)
            evidence.write_bytes(EVIDENCE)
            with self.assertRaises(ValueError):
                verified_bytes(evidence, receipt, held)
