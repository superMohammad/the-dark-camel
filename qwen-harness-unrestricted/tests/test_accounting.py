"""Cumulative resource accounting: every model call is counted, auxiliary (review) calls included, and the
totals survive a stop and continue rather than restarting from zero."""

import unittest

from fake_ollama import call, submit
from test_app import AppCase

from qwen_harness import state

REVIEWED_AGENT = (
    "---\ntitle: Reviewed\ndescription: d\n"
    "checks: [always_object]\n"
    "tools: [write_file, read_file, list_files]\n"
    "---\nYou are a test agent whose results are always reviewed."
)


class AccountingTests(AppCase):
    def _usage(self, run_id: str) -> state.Usage:
        db = state.connect(self.manager.trace_path(run_id).parent / "state.db")
        try:
            return state.usage(db)
        finally:
            db.close()

    def test_every_call_is_counted_including_the_reviewer(self) -> None:
        (self.project / "checks/always_object.md").write_text("Object to everything; nothing is proven.")
        (self.project / "agents/reviewed.md").write_text(REVIEWED_AGENT)

        def script(body, n):
            if "tools" not in body:  # the reviewer's own call
                return {"content": '{"problems": ["not proven"]}'}
            return submit()

        self.model(script)
        run_id = self.launch("do it", agent="reviewed")
        self.assertEqual(self.finished(run_id)["status"], "done")

        usage = self._usage(run_id)
        self.assertEqual(usage.model_calls, 5)  # 3 submits + 2 reviews
        self.assertEqual(usage.aux_calls, 2)  # the two reviewer calls
        self.assertEqual(usage.input_tokens, 500)  # the fake reports 100 input per call
        self.assertEqual(usage.output_tokens, 50)  # and 10 output per call
        self.assertEqual(usage.calls_without_usage, 0)

    def test_totals_survive_a_continue_and_count_the_resume(self) -> None:
        def script(body, n):
            if any("RESUME_MARKER_42" in message["content"] for message in body["messages"]):
                return submit()
            return {"calls": [call("report_blocked", reason="x", tried=["y"], need="z")]}

        self.model(script)
        run_id = self.launch("do it")
        self.assertEqual(self.finished(run_id)["status"], "blocked")
        before = self._usage(run_id)
        self.assertEqual((before.model_calls, before.resumes), (2, 0))

        self.api("POST", f"/api/runs/{run_id}/resume", {"answer": "RESUME_MARKER_42"})
        self.assertEqual(self.finished(run_id)["status"], "done")

        after = self._usage(run_id)
        self.assertGreater(after.model_calls, before.model_calls)  # cumulative, not reset
        self.assertEqual(after.resumes, 1)


if __name__ == "__main__":
    unittest.main()
