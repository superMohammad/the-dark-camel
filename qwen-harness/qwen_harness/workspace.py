"""A job's private folder, and the sandbox that commands run in. The agent sees this folder as /work."""

import os
import shutil
import signal
import subprocess
import sys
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
        """Map a path the agent uses (relative, or under /work) to a real path inside the folder."""
        requested = PurePosixPath(path)
        relative = requested.relative_to(MOUNT) if requested.is_relative_to(MOUNT) else requested
        target = (self.root / relative).resolve()
        if not target.is_relative_to(self.root.resolve()):
            raise ValueError(f"{path} is outside the job folder. Use a path under {MOUNT}")
        return target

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
    """Only the job folder is writable, and the home folder does not exist inside."""
    bwrap = shutil.which("bwrap")
    if bwrap is None:
        raise SandboxError("bubblewrap is required to run commands safely. Install it: sudo apt install bubblewrap")
    etc = [part for name in _ETC for part in ("--ro-bind-try", f"/etc/{name}", f"/etc/{name}")]
    # Read-only data a tool needs outside /usr (e.g. nikto's /etc/nikto and /var/lib/nikto), declared by
    # the agent. Mounted if present; least-privilege because only what is listed appears. Paths under /usr
    # are already covered by the /usr bind above and are skipped: binding onto a /usr symlink that points
    # into an unmounted tree (e.g. /usr/share/nikto -> /var/lib/nikto) would fail.
    extra = [part for path in workspace.readonly_paths if not path.startswith("/usr/")
             for part in ("--ro-bind-try", path, path)]  # fmt: skip
    environment = {
        "PATH": f"{sys.prefix}/bin:/usr/bin:/bin",
        "HOME": "/tmp",
        "LANG": "C.UTF-8",
        "MPLBACKEND": "Agg",
        "MPLCONFIGDIR": "/tmp/matplotlib",
        # pip belongs to the system Python and python3 to the project, so both are pointed at one folder.
        "PIP_TARGET": "/tmp/packages",
        "PYTHONPATH": "/tmp/packages",
        "PIP_BREAK_SYSTEM_PACKAGES": "1",
        "PIP_DISABLE_PIP_VERSION_CHECK": "1",
    }
    # Python installed under /usr is there already, and binding /usr again would undo the limits on programs.
    python = [] if sys.base_prefix.startswith("/usr") else ["--ro-bind", sys.base_prefix, sys.base_prefix]
    setenv = [part for name, value in environment.items() for part in ("--setenv", name, value)]
    return [
        bwrap, "--unshare-all", *(["--share-net"] if workspace.internet else []), "--die-with-parent", "--new-session", "--clearenv", *setenv,
        "--ro-bind", "/usr", "/usr",
        *([] if workspace.commands is None else _only(workspace.commands, command[0])),
        "--symlink", "usr/bin", "/bin", "--symlink", "usr/sbin", "/sbin",
        "--symlink", "usr/lib", "/lib", "--symlink", "usr/lib64", "/lib64",
        *etc,
        *extra,
        "--proc", "/proc", "--dev", "/dev", "--bind", str(temporary_folder(workspace)), "/tmp",
        *python, "--ro-bind", sys.prefix, sys.prefix,
        "--bind", str(workspace.root.resolve()), str(MOUNT), "--chdir", str(MOUNT),
        "--", "/usr/bin/prlimit", f"--fsize={FILE_SIZE_LIMIT}", "--core=0", "--", *command,
    ]  # fmt: skip
