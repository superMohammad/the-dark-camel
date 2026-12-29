"""A configured inference seed reaches every model request; with no seed configured, none is sent."""

import unittest

from fake_ollama import submit
from test_app import AppCase


class SeedTests(AppCase):
    def test_a_configured_seed_is_sent_on_every_request(self) -> None:
        self.model(lambda body, n: submit())
        run = self.finished(self.launch("one", "two", seed=1234))
        self.assertEqual(run["status"], "done")
        self.assertEqual(len(self.fake.requests), 2)
        for request in self.fake.requests:
            self.assertEqual(request["options"]["seed"], 1234)

    def test_no_seed_is_sent_when_none_is_configured(self) -> None:
        self.model(lambda body, n: submit())
        self.finished(self.launch("do it"))
        self.assertNotIn("seed", self.fake.requests[0]["options"])


if __name__ == "__main__":
    unittest.main()
