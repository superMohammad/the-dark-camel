"""Hunting passes: step expansion and the spec fields that drive it."""

import unittest

from qwen_harness import sweeps
from qwen_harness.config import DEFAULT_SPEC, SpecError, parse_spec


class ExpandSteps(unittest.TestCase):
    def test_one_pass_is_unchanged(self) -> None:
        self.assertEqual(sweeps.expand_steps(("test the site",), 1), ("test the site",))

    def test_zero_or_negative_is_treated_as_one(self) -> None:
        self.assertEqual(sweeps.expand_steps(("a", "b"), 0), ("a", "b"))
        self.assertEqual(sweeps.expand_steps(("a",), -5), ("a",))

    def test_three_passes_adds_two_sweeps_and_a_final_report(self) -> None:
        out = sweeps.expand_steps(("test the site",), 3)
        self.assertEqual(len(out), 4)  # the user's step + 2 extra passes + 1 report
        self.assertEqual(out[0], "test the site")
        self.assertEqual(out[1], sweeps.SWEEP_STEP)
        self.assertEqual(out[2], sweeps.SWEEP_STEP)
        self.assertEqual(out[3], sweeps.FINAL_REPORT_STEP)

    def test_keeps_all_user_steps_before_the_sweeps(self) -> None:
        out = sweeps.expand_steps(("one", "two"), 2)
        self.assertEqual(out[:2], ("one", "two"))
        self.assertEqual(out[2], sweeps.SWEEP_STEP)
        self.assertEqual(out[-1], sweeps.FINAL_REPORT_STEP)
        self.assertEqual(len(out), 4)  # two user steps + one extra pass + report

    def test_report_mentions_the_report_file(self) -> None:
        self.assertIn("/work/report.json", sweeps.FINAL_REPORT_STEP)


class SpecFields(unittest.TestCase):
    def test_defaults_present(self) -> None:
        self.assertEqual(DEFAULT_SPEC["finding_sweeps"], 1)
        self.assertEqual(DEFAULT_SPEC["provider"], "ollama")

    def test_parse_accepts_sweeps_and_provider(self) -> None:
        spec = parse_spec({"steps": ["x"], "finding_sweeps": 4, "provider": "openai"}, {})
        self.assertEqual(spec.finding_sweeps, 4)
        self.assertEqual(spec.provider, "openai")

    def test_sweeps_out_of_range_is_rejected(self) -> None:
        with self.assertRaises(SpecError):
            parse_spec({"steps": ["x"], "finding_sweeps": 0}, {})
        with self.assertRaises(SpecError):
            parse_spec({"steps": ["x"], "finding_sweeps": 99}, {})

    def test_unknown_provider_is_rejected(self) -> None:
        with self.assertRaises(SpecError):
            parse_spec({"steps": ["x"], "provider": "anthropic"}, {})

    def test_api_key_is_not_a_spec_field(self) -> None:
        # additionalProperties is false, so a stray api_key in the spec body is refused — it is handled out of band.
        with self.assertRaises(SpecError):
            parse_spec({"steps": ["x"], "api_key": "secret"}, {})


if __name__ == "__main__":
    unittest.main()
