"""When a model reviewer keeps objecting, the result is still accepted so the job can finish, but the step
is recorded as 'disputed', not 'verified', so a review that never passed is not counted as one that did."""

import json
import unittest

from fake_ollama import submit
from test_app import AppCase

from qwen_harness import state

REVIEW_CRITERIA = "You are a reviewer. Object to every result; nothing here is ever proven."
REVIEWED_AGENT = (
    "---\ntitle: Reviewed\ndescription: d\n"
    "checks: [always_object]\n"
    "tools: [write_file, read_file, list_files]\n"
    "---\nYou are a test agent whose results are always reviewed."
)


class DisputedTests(AppCase):
    def setUp(self) -> None:
        super().setUp()
        (self.project / "checks/always_object.md").write_text(REVIEW_CRITERIA)
        (self.project / "agents/reviewed.md").write_text(REVIEWED_AGENT)

    def _step_statuses(self, run_id: str) -> list[str]:
        db = state.connect(self.manager.trace_path(run_id).parent / "state.db")
        try:
            return [step.status for step in state.steps(db)]
        finally:
            db.close()

    def test_exhausted_review_is_accepted_but_recorded_disputed(self) -> None:
        def script(body, n):
            if "tools" not in body:  # the reviewer runs as its own call with no tools
                return {"content": json.dumps({"problems": ["the finding is not proven"]})}
            return submit()

        self.model(script)
        run_id = self.launch("do it", agent="reviewed")
        run = self.finished(run_id)

        self.assertEqual(run["status"], "done")  # the job still finishes, so Continue is not needed
        self.assertEqual(self._step_statuses(run_id), ["disputed"])  # but review never passed
        # The reviewer was called twice and then skipped: 3 submits + 2 reviews.
        self.assertEqual(len(self.fake.requests), 5)

    def test_a_result_the_reviewer_accepts_is_verified(self) -> None:
        def script(body, n):
            if "tools" not in body:
                return {"content": json.dumps({"problems": []})}
            return submit()

        self.model(script)
        run_id = self.launch("do it", agent="reviewed")
        run = self.finished(run_id)

        self.assertEqual(run["status"], "done")
        self.assertEqual(self._step_statuses(run_id), ["verified"])


if __name__ == "__main__":
    unittest.main()
