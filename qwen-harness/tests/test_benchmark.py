"""Tests for the OWASP Benchmark integration: sampling, parsing, scoring, reporting.

Everything here runs without a live model or the real 2,740-case app. It exercises the whole
pipeline against the real CSV/XML formats using a small fixture answer key and synthetic verdicts,
which is exactly how the deterministic parts stay trustworthy before a real run.
"""

import json
import tempfile
import unittest
from pathlib import Path

from qwen_harness.benchmark.crawler import curl_hint, parse_crawler
from qwen_harness.benchmark.groundtruth import load_ground_truth
from qwen_harness.benchmark.metrics import Confusion, benchmark_score, f1, false_positive_rate, precision, recall
from qwen_harness.benchmark.parse import Finding, Prediction, dedupe, finding_from_result
from qwen_harness.benchmark.report import to_dict, write_json, write_pdf
from qwen_harness.benchmark.run import build_task, stats_from_trace
from qwen_harness.benchmark.sample import choose_sample
from qwen_harness.benchmark.score import Evaluation, RunStats, classify, evaluate
from qwen_harness.trace import NodeRecord

DATA = Path(__file__).parent / "data"
CSV = DATA / "expectedresults-sample.csv"
CRAWLER = DATA / "crawler-sample.xml"


class GroundTruth(unittest.TestCase):
    def test_parses_labels_and_skips_header(self) -> None:
        cases = load_ground_truth(CSV)
        self.assertEqual(len(cases), 30)
        self.assertTrue(cases["BenchmarkTest00001"].is_real)
        self.assertFalse(cases["BenchmarkTest00002"].is_real)
        self.assertEqual(cases["BenchmarkTest00001"].category, "sqli")
        self.assertEqual(cases["BenchmarkTest00001"].cwe, 89)


class Sampling(unittest.TestCase):
    def setUp(self) -> None:
        self.cases = load_ground_truth(CSV)

    def test_deterministic_and_sized(self) -> None:
        first = choose_sample(self.cases, 14, seed=1337, per_category_floor=2)
        again = choose_sample(self.cases, 14, seed=1337, per_category_floor=2)
        self.assertEqual(first, again)
        self.assertEqual(len(first), 14)
        self.assertEqual(list(first), sorted(first, key=lambda case: case.name))

    def test_exact_fifty_fifty(self) -> None:
        sample = choose_sample(self.cases, 20, seed=1337, per_category_floor=2)
        self.assertEqual(len(sample), 20)
        self.assertEqual(sum(case.is_real for case in sample), 10)
        self.assertEqual(sum(not case.is_real for case in sample), 10)

    def test_every_category_both_halves(self) -> None:
        # 7 categories, floor 2, 14 real + 14 decoy -> exactly 2 real and 2 decoy per category
        sample = choose_sample(self.cases, 28, seed=1337, per_category_floor=2)
        categories = {case.category for case in sample}
        self.assertEqual(categories, {"sqli", "xss", "cmdi", "pathtraver", "crypto", "ldapi", "weakrand"})
        for category in categories:
            picked = [case for case in sample if case.category == category]
            self.assertEqual(sum(case.is_real for case in picked), 2)
            self.assertEqual(sum(not case.is_real for case in picked), 2)

    def test_oversized_returns_everything(self) -> None:
        sample = choose_sample(self.cases, 999, seed=1, per_category_floor=2)
        self.assertEqual(len(sample), 30)

    def test_proportional_respects_availability(self) -> None:
        sample = choose_sample(self.cases, 20, seed=7, per_category_floor=2)
        self.assertEqual(len(sample), 20)
        for category in {case.category for case in sample}:
            available = sum(case.category == category for case in self.cases.values())
            picked = sum(case.category == category for case in sample)
            self.assertLessEqual(picked, available)


class Parsing(unittest.TestCase):
    def test_strict_verdict_shapes(self) -> None:
        self.assertEqual(finding_from_result({"vulnerable": True, "cwe": 89}, "t"), Finding("t", 89, True))
        for value in (
            {"vulnerable": "yes", "cwe": "CWE-89"},
            {"vulnerable": 0, "cwe": 0},
            {},
            {"vulnerable": True, "cwe": 0},
        ):
            with self.assertRaises(ValueError):
                finding_from_result(value, "t")

    def test_duplicate_rejected(self) -> None:
        with self.assertRaises(ValueError):
            dedupe([Finding("a", 89, True), Finding("a", 0, False)])

    def test_inconsistent_verdict_unscored(self) -> None:
        with self.assertRaises(ValueError):
            dedupe([Finding("b", 0, True)])
        self.assertEqual(dedupe([Finding("c", 0, False)])["c"], Prediction("c", False, None))


class Metrics(unittest.TestCase):
    def test_known_confusion(self) -> None:
        confusion = Confusion(tp=8, fp=2, tn=8, fn=2)
        self.assertAlmostEqual(precision(confusion), 0.8)
        self.assertAlmostEqual(recall(confusion), 0.8)
        self.assertAlmostEqual(false_positive_rate(confusion), 0.2)
        self.assertAlmostEqual(f1(confusion), 0.8)
        self.assertAlmostEqual(benchmark_score(confusion), 0.6)

    def test_empty_has_undefined_rates(self) -> None:
        empty = Confusion(0, 0, 0, 0)
        self.assertIsNone(precision(empty))
        self.assertIsNone(recall(empty))
        self.assertIsNone(false_positive_rate(empty))
        self.assertIsNone(f1(empty))
        self.assertIsNone(benchmark_score(empty))


class Scoring(unittest.TestCase):
    def setUp(self) -> None:
        self.cases = load_ground_truth(CSV)
        self.sample = tuple(sorted(self.cases.values(), key=lambda case: case.name))

    def _evaluate(self, predictions: dict[str, Prediction]) -> Evaluation:
        return evaluate(self.sample, predictions, RunStats(0.0, 0, 0), "1.2", 1, "2026-12-27T00:00:00+00:00")

    def test_classify(self) -> None:
        self.assertEqual(classify(True, True), "TP")
        self.assertEqual(classify(True, False), "FN")
        self.assertEqual(classify(False, True), "FP")
        self.assertEqual(classify(False, False), "TN")

    def test_perfect_detector(self) -> None:
        predictions = {
            case.name: Prediction(case.name, case.is_real, case.cwe if case.is_real else None) for case in self.sample
        }
        evaluation = self._evaluate(predictions)
        self.assertEqual(evaluation.overall.fp, 0)
        self.assertEqual(evaluation.overall.fn, 0)
        self.assertAlmostEqual(benchmark_score(evaluation.overall), 1.0)
        self.assertEqual(evaluation.coverage.scored, 30)
        self.assertEqual(evaluation.coverage.skipped, 0)

    def test_wrong_cwe_is_not_a_true_positive(self) -> None:
        predictions = {"BenchmarkTest00001": Prediction("BenchmarkTest00001", True, 79)}
        evaluation = self._evaluate(predictions)
        self.assertEqual(evaluation.coverage.scored, 0)
        self.assertIn("BenchmarkTest00001", evaluation.coverage.skipped_ids)

    def test_missing_verdicts_are_skipped_not_scored(self) -> None:
        predictions = {"BenchmarkTest00001": Prediction("BenchmarkTest00001", True, 89)}
        evaluation = self._evaluate(predictions)
        self.assertEqual(evaluation.coverage.scored, 1)
        self.assertEqual(evaluation.coverage.skipped, 29)
        self.assertEqual(evaluation.overall.tp, 1)


class Crawler(unittest.TestCase):
    def setUp(self) -> None:
        self.templates = parse_crawler(CRAWLER)

    def test_parses_entries_and_method(self) -> None:
        self.assertEqual(
            set(self.templates),
            {"BenchmarkTest00001", "BenchmarkTest00007", "BenchmarkTest00011", "BenchmarkTest00015"},
        )
        self.assertEqual(self.templates["BenchmarkTest00001"].method, "GET")
        self.assertEqual(self.templates["BenchmarkTest00007"].method, "POST")
        self.assertIn("sqli-00", self.templates["BenchmarkTest00001"].url)
        self.assertEqual(self.templates["BenchmarkTest00015"].cookies, (("BenchmarkTest00015", "FileName"),))

    def test_curl_hint(self) -> None:
        get_hint = curl_hint(self.templates["BenchmarkTest00001"])
        self.assertIn("-k", get_hint)
        self.assertIn("username=", get_hint)
        self.assertIn("BenchmarkTest00001", get_hint)
        post_hint = curl_hint(self.templates["BenchmarkTest00007"])
        self.assertIn("-X POST", post_hint)
        self.assertIn("--data-urlencode", post_hint)


class Reporting(unittest.TestCase):
    def _evaluation(self) -> Evaluation:
        cases = load_ground_truth(CSV)
        sample = choose_sample(cases, 14, seed=1337, per_category_floor=2)
        predictions = {
            case.name: Prediction(case.name, case.is_real, case.cwe if case.is_real else None) for case in sample
        }
        return evaluate(sample, predictions, RunStats(600.0, 12000, 3400), "1.2", 1337, "2026-12-27T00:00:00+00:00")

    def test_to_dict_shape(self) -> None:
        data = to_dict(self._evaluation())
        self.assertEqual(set(data), {"benchmark", "sample", "overall", "per_cwe", "execution", "tokens", "cases"})
        self.assertEqual(data["tokens"], {"prompt": 12000, "output": 3400, "total": 15400})
        self.assertEqual(data["overall"]["benchmark_score"], 1.0)

    def test_write_json_and_pdf(self) -> None:
        evaluation = self._evaluation()
        with tempfile.TemporaryDirectory() as folder:
            json_path = Path(folder) / "out.json"
            pdf_path = Path(folder) / "out.pdf"
            write_json(json_path, evaluation)
            write_pdf(pdf_path, evaluation)
            self.assertEqual(json.loads(json_path.read_text())["sample"]["size"], 14)
            self.assertTrue(pdf_path.exists())
            self.assertTrue(pdf_path.read_bytes().startswith(b"%PDF"))


class RunHelpers(unittest.TestCase):
    def test_build_task_mentions_target_class_and_proof(self) -> None:
        cases = load_ground_truth(CSV)
        templates = parse_crawler(CRAWLER)
        task = build_task(cases["BenchmarkTest00001"], templates["BenchmarkTest00001"])
        for needle in ("BenchmarkTest00001", "CWE-89", "SQL injection", "curl -k", "submit_result", "vulnerable"):
            self.assertIn(needle, task)

    def test_stats_from_trace_sums_only_thinking(self) -> None:
        def node(node_type: str, read: int, written: int) -> NodeRecord:
            return NodeRecord(
                id="n",
                type=node_type,
                status="ok",
                title="t",
                parents=(),
                input="",
                output="",
                facts={"words_read": read, "words_written": written},
                started=0.0,
                ended=1.0,
            )  # type: ignore[arg-type]

        nodes = [node("think", 1000, 200), node("think", 1500, 300), node("tool", 9999, 9999)]
        self.assertEqual(stats_from_trace(nodes), (2500, 500))


if __name__ == "__main__":
    unittest.main()
