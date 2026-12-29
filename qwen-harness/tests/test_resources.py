"""The job-resource registry: closers run on close, are isolated from each other's failures, and are idempotent."""

import logging
import unittest

from qwen_harness import resources


class ResourcesTests(unittest.TestCase):
    def tearDown(self) -> None:
        resources.close_all()

    def test_close_runs_only_this_jobs_closers(self) -> None:
        closed: list[str] = []
        resources.register("job-a", lambda: closed.append("a1"))
        resources.register("job-a", lambda: closed.append("a2"))
        resources.register("job-b", lambda: closed.append("b"))
        resources.close("job-a")
        self.assertEqual(closed, ["a1", "a2"])
        resources.close("job-b")
        self.assertEqual(closed, ["a1", "a2", "b"])

    def test_close_is_idempotent(self) -> None:
        calls: list[int] = []
        resources.register("job", lambda: calls.append(1))
        resources.close("job")
        resources.close("job")
        self.assertEqual(calls, [1])

    def test_close_unknown_key_is_safe(self) -> None:
        resources.close("never-registered")

    def test_one_failure_does_not_stop_the_others(self) -> None:
        done: list[str] = []

        def boom() -> None:
            raise RuntimeError("cleanup exploded")

        resources.register("job", boom)
        resources.register("job", lambda: done.append("after"))
        with self.assertLogs("qwen_harness.resources", level=logging.ERROR):
            resources.close("job")
        self.assertEqual(done, ["after"])

    def test_close_all_drains_every_job(self) -> None:
        closed: list[str] = []
        resources.register("one", lambda: closed.append("one"))
        resources.register("two", lambda: closed.append("two"))
        resources.close_all()
        self.assertCountEqual(closed, ["one", "two"])
        resources.close_all()
        self.assertCountEqual(closed, ["one", "two"])


if __name__ == "__main__":
    unittest.main()
