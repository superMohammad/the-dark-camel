"""Regression: interpreter- and symlink-based tools must run inside the restricted sandbox,
and restricting commands must not widen the sandbox beyond the allow-list."""

import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from qwen_harness.workspace import Workspace, sandbox_command

# The pentest command set: nmap/ffuf are ELF, sqlmap is a python symlink into /usr/share,
# nikto is a perl script, whatweb a ruby script. All five must work once the sandbox binds
# each tool's interpreter and keeps symlinked tools as symlinks.
PENTEST_COMMANDS = ("curl", "ffuf", "nikto", "nmap", "sqlmap", "whatweb")
VERSION_FLAG = {
    "nmap": ["nmap", "--version"],
    "ffuf": ["ffuf", "-V"],
    "sqlmap": ["sqlmap", "--version"],
    "nikto": ["nikto", "-Version"],
    "whatweb": ["whatweb", "--version"],
}


def _installed(name: str) -> bool:
    return shutil.which(name, path="/usr/bin:/usr/sbin") is not None


@unittest.skipUnless(shutil.which("bwrap"), "bubblewrap is required")
class SandboxTools(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root, True)
        # nikto's config and signature databases live outside /usr, so the agent declares them.
        # /usr/share/nikto is a symlink into /var/lib/nikto; listing it must be skipped, not crash.
        self.workspace = Workspace(
            root=self.root, commands=PENTEST_COMMANDS, internet=True,
            readonly_paths=("/etc/nikto", "/var/lib/nikto", "/usr/share/nikto", "/usr/share/wordlists"),
        )

    def _run(self, argv: list[str], timeout: int = 60) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            sandbox_command(self.workspace, argv),
            capture_output=True, text=True, timeout=timeout, check=False,
        )  # fmt: skip

    def test_interpreter_and_symlink_tools_run(self) -> None:
        for name, argv in VERSION_FLAG.items():
            if not _installed(name):
                self.skipTest(f"{name} is not installed on this host")
            with self.subTest(tool=name):
                outcome = self._run(argv)
                detail = (outcome.stdout + outcome.stderr).strip()[:300]
                self.assertEqual(outcome.returncode, 0, f"{name} failed in sandbox: {detail}")

    def test_restricting_commands_does_not_expose_extra_binaries(self) -> None:
        # gcc is not in the allow-list and must stay absent even though interpreters were bound.
        outcome = self._run(["bash", "-c", "command -v gcc || echo ABSENT"])
        self.assertIn("ABSENT", outcome.stdout + outcome.stderr)

    def test_home_folder_stays_hidden(self) -> None:
        home = str(Path.home())
        outcome = self._run(["bash", "-c", f"ls {home} 2>&1 || echo NO-HOME"])
        self.assertNotIn("Documents", outcome.stdout + outcome.stderr)


if __name__ == "__main__":
    unittest.main()
