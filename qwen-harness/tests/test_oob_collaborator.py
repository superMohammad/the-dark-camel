"""The oob_collaborator plugin: a live loopback listener records hits, and job-scoped cleanup shuts the
listeners down when the job ends so their sockets and threads do not leak across the server process."""

import shutil
import socket
import sys
import tempfile
import unittest
import urllib.request
from pathlib import Path

from qwen_harness import resources
from qwen_harness.cancel import CancelToken
from qwen_harness.catalog import ToolContext, load_catalog
from qwen_harness.workspace import Workspace

PROJECT = Path(__file__).resolve().parents[1]


class OobCleanupTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp())
        self.key = str(self.root.resolve())
        self.context = ToolContext(Workspace(self.root, None, True), CancelToken(), 100_000)
        self.tools = load_catalog(PROJECT).tools
        self.plugin = sys.modules["qwen_plugin_oob_collaborator"]

    def tearDown(self) -> None:
        resources.close(self.key)
        shutil.rmtree(self.root, ignore_errors=True)

    def _register(self) -> tuple[str, int]:
        before = set(self.plugin._STATE)
        self.tools["oob_register"].run({}, self.context)
        token = (set(self.plugin._STATE) - before).pop()
        return token, self.plugin._STATE[token].http_port

    def test_listener_records_a_hit_then_job_end_shuts_it_down(self) -> None:
        token, port = self._register()
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/{token}", timeout=2) as response:
            self.assertEqual(response.status, 200)
        self.assertIn("http", self.tools["oob_poll"].run({"token": token}, self.context))

        resources.close(self.key)  # the run worker does this in its finally when the job ends

        self.assertNotIn(token, self.plugin._STATE)
        with self.assertRaises(OSError):
            socket.create_connection(("127.0.0.1", port), timeout=1).close()


if __name__ == "__main__":
    unittest.main()
