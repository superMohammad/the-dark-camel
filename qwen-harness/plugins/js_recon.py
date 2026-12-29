"""Static recon of a saved JavaScript or HTML file: pull out the endpoints it talks to and any secrets
left in it. Reads the file inside the harness process so a large bundle never travels through the model's
context; the model saves the file first (with curl, or browser_goto's rendered HTML) and passes its path.

Pure functions, regex only. It never runs the file. Every match is a lead to confirm, not a finding.
"""

import re
from collections.abc import Iterable

from qwen_harness.catalog import Tool, ToolContext
from qwen_harness.jsontypes import JsonObject

MAX_PER_CATEGORY = 200
MAX_FILE_BYTES = 10_000_000

_ABSOLUTE_URL = re.compile(r"""https?://[^\s'"`<>()\\]+""")
_PATH = re.compile(r"""['"`](/[a-zA-Z0-9_./-]*(?:api|graphql|rest|v\d|admin|auth|token|login|user)[a-zA-Z0-9_./?=-]*)['"`]""", re.IGNORECASE)
_CALL_URL = re.compile(r"""(?:fetch|axios(?:\.\w+)?|\.(?:get|post|put|delete|patch)|open)\s*\(\s*['"`]([^'"`]+)['"`]""", re.IGNORECASE)

_SECRET_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("AWS access key id", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("Google API key", re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b")),
    ("Slack token", re.compile(r"\bxox[baprs]-[0-9A-Za-z-]{10,}\b")),
    ("GitHub token", re.compile(r"\bgh[pousr]_[0-9A-Za-z]{36,}\b")),
    ("JSON Web Token", re.compile(r"\beyJ[0-9A-Za-z_-]{10,}\.[0-9A-Za-z_-]{10,}\.[0-9A-Za-z_-]{10,}\b")),
    ("private key block", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |DSA |PGP )?PRIVATE KEY-----")),
    ("generic secret assignment", re.compile(
        r"""['"]?(?:api[_-]?key|apikey|secret|access[_-]?token|auth[_-]?token|password|passwd|client[_-]?secret)['"]?\s*[:=]\s*['"]([^'"\s]{6,})['"]""",
        re.IGNORECASE,
    )),
)


def _dedupe(values: Iterable[str]) -> list[str]:
    seen: dict[str, None] = {}
    for value in values:
        seen.setdefault(value.strip(), None)
    return [value for value in seen if value]


def _find_endpoints(text: str) -> list[str]:
    found = _ABSOLUTE_URL.findall(text) + _PATH.findall(text) + _CALL_URL.findall(text)
    return _dedupe(found)[:MAX_PER_CATEGORY]


def _find_secrets(text: str) -> list[str]:
    results: list[str] = []
    for label, pattern in _SECRET_PATTERNS:
        for match in pattern.finditer(text):
            value = match.group(1) if match.groups() else match.group(0)
            results.append(f"{label}: {value}")
    return _dedupe(results)[:MAX_PER_CATEGORY]


def _render(endpoints: list[str], secrets: list[str]) -> str:
    sections: list[str] = []
    if endpoints:
        sections.append("Endpoints and URLs (leads, confirm each):\n" + "\n".join(f"  {item}" for item in endpoints))
    if secrets:
        sections.append("Possible secrets (verify before reporting):\n" + "\n".join(f"  {item}" for item in secrets))
    return "\n\n".join(sections) if sections else "No endpoints or secrets matched in this file."


def _js_extract(arguments: JsonObject, context: ToolContext) -> str:
    path = context.workspace.resolve(str(arguments["path"]))
    if not path.is_file():
        raise FileNotFoundError(f"{arguments['path']} is not a file under /work")
    if path.stat().st_size > MAX_FILE_BYTES:
        raise ValueError(f"{arguments['path']} is larger than {MAX_FILE_BYTES} bytes; split it before scanning")
    text = path.read_text(encoding="utf-8", errors="replace")
    return _render(_find_endpoints(text), _find_secrets(text))


TOOLS: tuple[Tool, ...] = (
    Tool(
        name="js_extract",
        title="Mine JS/HTML for endpoints and secrets",
        description=(
            "Scan a saved JavaScript or HTML file under /work for the URLs and API paths it references and for "
            "leaked secrets (API keys, tokens, JWTs, private keys). Save the file first (curl or browser_goto), "
            "then pass its path. Every match is a lead to confirm, not a finding."
        ),
        parameters={
            "type": "object",
            "additionalProperties": False,
            "required": ["path"],
            "properties": {
                "path": {"type": "string", "description": "Path under /work, e.g. /work/main.js or /work/.browser/0001.html"},
            },
        },
        run=_js_extract,
    ),
)
