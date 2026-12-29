import json
import sqlite3
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from pathlib import Path
from unittest.mock import patch

from fake_ollama import call, submit
from test_app import AppCase

from qwen_harness import state
from qwen_harness.benchmark.groundtruth import TestCase
from qwen_harness.benchmark.metrics import Confusion
from qwen_harness.benchmark.sample import choose_sample
from qwen_harness.measurement.audit import Label, scored
from qwen_harness.measurement.evidence import freeze, grade
from qwen_harness.measurement.stats import metrics
from qwen_harness.measurement.telemetry import recording, response, summarize
from qwen_harness.trace import Trace
from qwen_harness.web.runs import Run, RunManager


class AuditTests(unittest.TestCase):
    def test_unbalanced_full_dataset(self) -> None:
        rows = {str(i): TestCase(str(i), "class", i < 1415, 1) for i in range(2740)}
        for n in (100, 500, 2740, 3000):
            sample = choose_sample(rows, n, 1337, 2)
            self.assertEqual(len(set(sample)), min(n, len(rows)))

    def test_missing_support(self) -> None:
        self.assertIsNone(metrics(Confusion(2, 0, 0, 0))["score"])
        self.assertIsNone(metrics(Confusion(0, 0, 0, 0))["f1"])
        self.assertEqual(metrics(Confusion(0, 0, 1, 2))["f1"], 0)

    def test_no_negative_credit(self) -> None:
        labels: list[Label] = [{"test_id": "a", "category": "class", "cwe": 1, "is_real": False}]
        self.assertEqual(scored(labels, [])["outcomes"], {"a": "missing"})
        self.assertEqual(
            scored(labels, [{"test_id": "a", "vulnerable": True, "cwe": 0}])["outcomes"], {"a": "inconsistent"}
        )
        with self.assertRaises(ValueError):
            scored(labels * 2, [])

    def test_optional_counters(self) -> None:
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.dict("os.environ", {"QWEN_MEASURE": "1"}),
            recording(Path(tmp)),
        ):
            response({"prompt_eval_count": 80})
            response({"prompt_eval_count": 80, "prompt_eval_cached_count": 60})
            lines = (Path(tmp) / "measurements.jsonl").read_text().splitlines()
            self.assertEqual([json.loads(line)["uncached"] for line in lines], [None, 20])

    def test_trace_integrity(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "test.jsonl"
            Trace(path).note("setup", "test", (), "", "")
            before = path.stat().st_mtime_ns
            Trace(path)
            self.assertEqual(path.stat().st_mtime_ns, before)
            with path.open("ab") as stream:
                stream.write(b'{"broken"')
            Trace(path)
            self.assertEqual(next(path.parent.glob("*.partial")).read_bytes(), b'{"broken"')


class RuntimeTests(AppCase):
    def test_measurement_preserves_requests(self) -> None:
        fake = self.model(lambda body, n: {"calls": [call("calculator", expression="43+55")]} if n % 2 else submit())
        for setting in ("0", "1"):
            with patch.dict("os.environ", {"QWEN_MEASURE": setting}):
                run_id = self.launch("private instruction")
                self.assertEqual(self.finished(run_id)["status"], "done")
                path = self.manager.trace_path(run_id).parent / "measurements.jsonl"
                self.assertEqual(path.exists(), setting == "1")
                if path.exists():
                    self.assertEqual(summarize(path)["ordinary_unresolved"], 0)
                    text = path.read_text()
                    self.assertNotIn("private instruction", text)
                    self.assertNotIn("43+55", text)
                    self.assertIn("call_completed", text)
        self.assertEqual(fake.requests[:2], fake.requests[2:])

    def test_resume_reservation(self) -> None:
        self.model(lambda body, n: {"hang": 100} if n == 1 else submit())
        run_id = self.launch()
        started = threading.Event()
        release = threading.Event()
        for _ in range(250):
            if self.fake.requests:
                break
            started.wait(0.02)
        self.assertTrue(self.fake.requests)
        self.manager.stop(run_id)
        self.assertEqual(self.finished(run_id)["status"], "stopped")
        original = state.reopen

        def pause(db: sqlite3.Connection, answer: str) -> None:
            started.set()
            self.assertTrue(release.wait(5))
            original(db, answer)

        url = f"/api/runs/{run_id}/resume"
        with patch.object(state, "reopen", pause), ThreadPoolExecutor(1) as pool:
            first = pool.submit(self.api, "POST", url, {})
            self.assertTrue(started.wait(5))
            self.assertEqual(self.api("POST", url, {})[0], 409)
            release.set()
            self.assertEqual(first.result()[0], 200)
        self.assertEqual(self.finished(run_id)["status"], "done")


class EvidenceTests(unittest.TestCase):
    def test_receipt_detects_replacement(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            labels, pred, receipt = root / "labels", root / "pred", root / "receipt"
            labels.write_text('[{"test_id":"a","category":"class","cwe":1,"is_real":false}]')
            pred.write_text('[{"test_id":"a","vulnerable":false,"cwe":0}]')
            held = freeze(pred, receipt)
            self.assertIn("results", grade(pred, labels, receipt, held))
            pred.write_text("[]")
            with self.assertRaises(ValueError):
                grade(pred, labels, receipt, held)

    def test_incomplete_measurement(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "events"
            path.write_text('{"event":"call_requested","key":"1","control":false}\n{"event":')
            with self.assertRaises(ValueError):
                summarize(path)

    def test_database_transaction_interruption(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "state.db"
            db = state.connect(path)
            state.save_progress(db, {"turn": 1})
            db.execute("BEGIN IMMEDIATE")
            state.save_progress(db, {"turn": 2})
            db.close()
            reopened = state.connect(path)
            self.addCleanup(reopened.close)
            item = state.load_conversation(reopened)
            assert item is not None
            self.assertEqual(item.session, {"turn": 1})

    def test_disk_full_does_not_replace_metadata(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "runs" / "abc"
            path.mkdir(parents=True)
            run = Run("abc", "done", 0.0, 0.0, 1.0, "", {}, [])
            (path / "run.json").write_text(json.dumps(asdict(run)))
            manager = RunManager(Path(tmp), Path(tmp))
            self.addCleanup(manager._lock_file.close)
            with patch.object(Path, "write_text", side_effect=OSError(28, "disk full")), self.assertRaises(OSError):
                manager._save(run)
            self.assertEqual(json.loads((path / "run.json").read_text()), asdict(run))

    def test_malformed_run_isolated(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "runs"
            for name in ("a", "b"):
                (folder / name).mkdir(parents=True)
            (folder / "a" / "run.json").write_text("{")
            (folder / "b" / "run.json").write_text(json.dumps(asdict(Run("b", "done", 0.0, 0.0, 1.0, "", {}, []))))
            with self.assertLogs("qwen_harness.web.runs", level="ERROR"):
                manager = RunManager(Path(tmp), Path(tmp))
            self.addCleanup(manager._lock_file.close)
            self.assertEqual([r.id for r in manager.all()], ["b"])
