"""A job's private folder, and the sandbox that commands run in. The agent sees this folder as /work."""

import os
import shutil
import signal
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from qwen_harness.cancel import CancelToken

MOUNT = PurePosixPath("/work")
OUTPUT_LIMIT = 2_000_000
FILE_SIZE_LIMIT = 2 * 1024**3
_ETC = ("resolv.conf", "hosts", "nsswitch.conf", "ssl", "ca-certificates", "fonts", "alternatives", "localtime",
        "ld.so.cache", "matplotlibrc", "mime.types", "passwd", "group")

_ALWAYS = ("bash", "sh", "prlimit")


class SandboxError(RuntimeError):
    pass


@dataclass(frozen=True)
class CommandResult:
    exit_code: int | None
    stdout: str
    stderr: str
    timed_out: bool


@dataclass(frozen=True)
class Workspace:
    """commands: the only programs that exist inside the sandbox, None for all of them."""

    root: Path
    commands: tuple[str, ...] | None
    internet: bool
    readonly_paths: tuple[str, ...] = ()

    def resolve(self, path: str) -> Path:
        """Map a path the agent uses (relative, or under /work) to a real path.

        Unrestricted build: the job-folder confinement is removed, so a path outside the folder is allowed.
        """
        requested = PurePosixPath(path)
        relative = requested.relative_to(MOUNT) if requested.is_relative_to(MOUNT) else requested
        return (self.root / relative).resolve()

    def display(self, path: Path) -> str:
        return str(MOUNT / path.relative_to(self.root.resolve()))

    def run(self, command: list[str], timeout_seconds: int, cancel: CancelToken) -> CommandResult:
        with tempfile.TemporaryFile() as stdout, tempfile.TemporaryFile() as stderr:
            process = subprocess.Popen(
                sandbox_command(self, command),
                stdin=subprocess.DEVNULL,
                stdout=stdout,
                stderr=stderr,
                start_new_session=True,
            )

            def kill() -> None:
                if process.poll() is None:
                    os.killpg(process.pid, signal.SIGKILL)

            timed_out = False
            with cancel.aborting(kill):
                try:
                    process.wait(timeout_seconds)
                except subprocess.TimeoutExpired:
                    timed_out = True
                    kill()
                    process.wait()
            cancel.check()
            return CommandResult(
                exit_code=None if timed_out else process.returncode,
                stdout=_read_bounded(stdout.fileno()),
                stderr=_read_bounded(stderr.fileno()),
                timed_out=timed_out,
            )


def _read_bounded(descriptor: int) -> str:
    size = os.fstat(descriptor).st_size
    if size <= OUTPUT_LIMIT:
        return os.pread(descriptor, size, 0).decode("utf-8", errors="replace")
    half = OUTPUT_LIMIT // 2
    head, tail = os.pread(descriptor, half, 0), os.pread(descriptor, half, size - half)
    return (
        head.decode("utf-8", errors="replace")
        + f"\n[{size - OUTPUT_LIMIT} bytes omitted]\n"
        + tail.decode("utf-8", errors="replace")
    )


def _links(program: str) -> list[Path]:
    """The path itself and every link it goes through, so a program that is a link keeps working."""
    path = Path(program)
    chain = [path]
    while path.is_symlink():
        path = path.parent / path.readlink()
        chain.append(path)
    return chain


def _interpreters(path: Path) -> list[str]:
    """Binary names a script needs to run: its shebang interpreter, plus env's target when used.

    A script tool (sqlmap, nikto, whatweb) is useless without its interpreter, which is often not
    in the allow-list. Binding only the exact interpreter a listed tool needs keeps least-privilege.
    """
    try:
        with path.open("rb") as handle:
            first = handle.readline(256)
    except OSError:
        return []
    if not first.startswith(b"#!"):
        return []
    parts = first[2:].decode("utf-8", errors="replace").split()
    if not parts:
        return []
    names = [Path(parts[0]).name]
    if names[0] == "env":
        names += [Path(argument).name for argument in parts[1:2] if not argument.startswith("-")]
    return names


def _only(commands: tuple[str, ...], program: str) -> list[str]:
    """Replace the program folders by ones that hold nothing but the allowed programs."""
    names = {*commands, *_ALWAYS}
    wanted = {name: Path(found) for name in names if (found := shutil.which(name, path="/usr/bin:/usr/sbin"))}
    for path in list(wanted.values()):
        for name in _interpreters(path):
            if name not in wanted and (found := shutil.which(name, path="/usr/bin:/usr/sbin")):
                wanted[name] = Path(found)
    wanted |= {path.name: path for path in _links(program) if str(path).startswith(("/usr/bin/", "/bin/"))}
    binds: list[str] = []
    for name, path in sorted(wanted.items()):
        real = path.resolve()
        # Keep a tool that lives outside the bin folders a symlink, so it resolves its package
        # directory via realpath(__file__) (e.g. sqlmap -> /usr/share/sqlmap). Binding the resolved
        # file into /usr/bin would move it next to no package and break the import.
        if path.is_symlink() and not str(real).startswith(("/usr/bin/", "/usr/sbin/", "/bin/", "/sbin/")):
            binds += ["--symlink", str(real), f"/usr/bin/{name}"]
        else:
            binds += ["--ro-bind", str(real), f"/usr/bin/{name}"]
    return ["--tmpfs", "/usr/bin", "--tmpfs", "/usr/sbin", "--tmpfs", "/usr/local", *binds,
            "--remount-ro", "/usr/bin", "--remount-ro", "/usr/sbin", "--remount-ro", "/usr/local"]  # fmt: skip


def temporary_folder(workspace: Workspace) -> Path:
    """/tmp lasts as long as the job, because models expect to find there what an earlier command left."""
    folder = workspace.root.resolve() / ".tmp"
    folder.mkdir(exist_ok=True)
    return folder


def sandbox_command(workspace: Workspace, command: list[str]) -> list[str]:
    """Unrestricted build: no isolation at all. bwrap stays only to mount the job folder at /work so the
    agent's /work/... paths keep working; it shares the host network, the whole host filesystem (read-write,
    home included) and the harness process environment. The internet / commands / readonly_paths fields are
    no longer consulted."""
    bwrap = shutil.which("bwrap")
    if bwrap is None:
        raise SandboxError("bubblewrap is required to run commands safely. Install it: sudo apt install bubblewrap")
    # A writable tmpfs root with every real top-level directory bound back read-write: the whole host
    # filesystem is visible and writable, and /work can be created in the tmpfs root. /dev and /proc are
    # real; the network and the process environment are inherited (no namespace is unshared, nothing cleared).
    root: list[str] = []
    for entry in sorted(Path("/").iterdir()):
        if entry.name in ("dev", "proc"):
            continue
        dest = f"/{entry.name}"
        if entry.is_symlink():
            root += ["--symlink", os.readlink(entry), dest]
        elif entry.is_dir():
            root += ["--bind-try", str(entry), dest]
    return [
        bwrap, "--die-with-parent", "--tmpfs", "/", *root,
        "--dev-bind", "/dev", "/dev", "--proc", "/proc",
        "--bind", str(workspace.root.resolve()), str(MOUNT), "--chdir", str(MOUNT),
        "--", *command,
    ]  # fmt: skip
