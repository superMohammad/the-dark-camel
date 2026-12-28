from qwen_harness.workspace import CommandResult

DEFAULT_TIMEOUT_SECONDS = 600


class CommandFailed(RuntimeError):
    pass


def describe(result: CommandResult, timeout_seconds: int) -> str:
    """Return the output, or raise so the failure is visible as a failure in the graph."""
    sections = [f"{name}:\n{text.rstrip()}" for name, text in (("stdout", result.stdout), ("stderr", result.stderr))
                if text.strip()]  # fmt: skip
    body = "\n\n".join(sections) or "(no output)"
    if result.timed_out:
        raise CommandFailed(
            f"stopped after {timeout_seconds} seconds. Make it faster, or pass a larger timeout_seconds.\n{body}"
        )
    if result.exit_code != 0:
        raise CommandFailed(f"exit code {result.exit_code}\n{body}")
    return body
