"""Stateful HTTP client for the pentest agent: one session per job that keeps cookies and default
headers (e.g. a bearer token) across tool calls, sends any method/header/body, captures the exact
request and response, and turns any past exchange into a replayable curl PoC.

Why a plugin and not curl: plugins run in the harness process, outside the sandbox, so this reaches
local and internal targets directly (the web_search/web_fetch tools refuse private addresses, and a
fresh curl cannot carry a login cookie from one call to the next). Redirects are never followed, so a
3xx and its Location stay visible. TLS is not verified, because assessment targets are often self-signed.

Security: it only sends what the agent asks, stores responses bounded and truncated, and never executes
anything it receives. State is keyed by the job folder, so one job cannot see another's session, and the
session is registered with the job-resource registry so the run worker drops its cookies and headers when
the job ends rather than letting them live on in the long-lived server process.
"""

import http.client
import ssl
import urllib.parse
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import cast

from qwen_harness import resources
from qwen_harness.catalog import Tool, ToolContext
from qwen_harness.jsontypes import JsonObject
from qwen_harness.workspace import Workspace

TIMEOUT_SECONDS = 30
MAX_RESPONSE_BYTES = 2_000_000
CAPTURE_DIR = "/work/.http"
POC_DIR = "/work/pocs"
_UNVERIFIED = ssl.create_default_context()
_UNVERIFIED.check_hostname = False
_UNVERIFIED.verify_mode = ssl.CERT_NONE


@dataclass(frozen=True)
class Exchange:
    method: str
    url: str
    request_headers: tuple[tuple[str, str], ...]
    request_body: str
    status: int
    reason: str
    response_headers: tuple[tuple[str, str], ...]
    response_body: str


@dataclass
class Session:
    default_headers: dict[str, str] = field(default_factory=dict)
    cookies: dict[str, str] = field(default_factory=dict)
    history: list[Exchange] = field(default_factory=list)


_SESSIONS: dict[str, Session] = {}


def _forget(key: str) -> None:
    _SESSIONS.pop(key, None)


def _session(workspace: Workspace) -> Session:
    key = str(workspace.root.resolve())
    if key not in _SESSIONS:
        _SESSIONS[key] = Session()
        resources.register(key, lambda: _forget(key))
    return _SESSIONS[key]


def _string_map(value: object) -> dict[str, str]:
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise TypeError("headers must be an object of name to value")
    return {str(name): str(content) for name, content in value.items()}


def _merge_headers(session: Session, explicit: Mapping[str, str]) -> dict[str, str]:
    """Explicit headers win over the session defaults; the cookie jar fills Cookie only if unset."""
    sent = {**session.default_headers, **explicit}
    if session.cookies and not any(name.lower() == "cookie" for name in sent):
        sent["Cookie"] = "; ".join(f"{name}={value}" for name, value in session.cookies.items())
    return sent


def _store_cookies(session: Session, response_headers: tuple[tuple[str, str], ...]) -> list[str]:
    captured: list[str] = []
    for name, value in response_headers:
        if name.lower() != "set-cookie":
            continue
        first = value.split(";", 1)[0].strip()
        cookie_name, _, cookie_value = first.partition("=")
        if cookie_name:
            session.cookies[cookie_name] = cookie_value
            captured.append(cookie_name)
    return captured


def _send(method: str, url: str, headers: Mapping[str, str], body: str) -> Exchange:
    parts = urllib.parse.urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ValueError("url must be absolute and start with http:// or https://")
    target = parts.path or "/"
    if parts.query:
        target = f"{target}?{parts.query}"
    port = parts.port or (443 if parts.scheme == "https" else 80)
    if parts.scheme == "https":
        connection: http.client.HTTPConnection = http.client.HTTPSConnection(
            parts.hostname, port, timeout=TIMEOUT_SECONDS, context=_UNVERIFIED
        )
    else:
        connection = http.client.HTTPConnection(parts.hostname, port, timeout=TIMEOUT_SECONDS)
    try:
        connection.request(method.upper(), target, body.encode("utf-8") if body else None, dict(headers))
        response = connection.getresponse()
        response_headers = tuple((name, value) for name, value in response.getheaders())
        raw = response.read(MAX_RESPONSE_BYTES)
        return Exchange(
            method=method.upper(),
            url=url,
            request_headers=tuple(headers.items()),
            request_body=body,
            status=response.status,
            reason=response.reason,
            response_headers=response_headers,
            response_body=raw.decode("utf-8", errors="replace"),
        )
    finally:
        connection.close()


def _capture(workspace: Workspace, index: int, exchange: Exchange) -> str:
    folder = workspace.resolve(CAPTURE_DIR)
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{index:04d}.txt"
    request = [f"{exchange.method} {exchange.url}"]
    request += [f"> {name}: {value}" for name, value in exchange.request_headers]
    if exchange.request_body:
        request += ["", exchange.request_body]
    response = [f"{exchange.status} {exchange.reason}"]
    response += [f"< {name}: {value}" for name, value in exchange.response_headers]
    response += ["", exchange.response_body]
    path.write_text("\n".join(request) + "\n\n" + "\n".join(response), encoding="utf-8")
    return workspace.display(path)


def _view(exchange: Exchange, captured: list[str], index: int, capture_path: str, room: int) -> str:
    head = [f"{exchange.status} {exchange.reason}"]
    head += [f"< {name}: {value}" for name, value in exchange.response_headers]
    if captured:
        head.append(f"[cookie jar updated: {', '.join(captured)}]")
    head.append(f"[request #{index}, full exchange saved to {capture_path}]")
    prefix = "\n".join(head)
    room_for_body = max(room - len(prefix) - 2, 200)
    body = exchange.response_body
    if len(body) > room_for_body:
        body = body[:room_for_body] + f"\n[body cut, {len(exchange.response_body) - room_for_body} more characters in {capture_path}]"
    return f"{prefix}\n\n{body}"


def _http_request(arguments: JsonObject, context: ToolContext) -> str:
    context.cancel.check()
    session = _session(context.workspace)
    method = str(arguments["method"])
    url = str(arguments["url"])
    body = str(arguments.get("body", ""))
    headers = _merge_headers(session, _string_map(arguments.get("headers")))
    try:
        exchange = _send(method, url, headers, body)
    except OSError as error:
        raise ConnectionError(f"{method} {url} failed: {error}") from error
    captured = _store_cookies(session, exchange.response_headers)
    session.history.append(exchange)
    index = len(session.history) - 1
    capture_path = _capture(context.workspace, index, exchange)
    return _view(exchange, captured, index, capture_path, context.room)


def _http_set_header(arguments: JsonObject, context: ToolContext) -> str:
    session = _session(context.workspace)
    name = str(arguments["name"])
    value = str(arguments.get("value", ""))
    if value:
        session.default_headers[name] = value
    else:
        session.default_headers.pop(name, None)
    if not session.default_headers:
        return "No default headers set."
    return "Default headers now sent on every request:\n" + "\n".join(
        f"  {header}: {content}" for header, content in session.default_headers.items()
    )


def _http_history(arguments: JsonObject, context: ToolContext) -> str:
    session = _session(context.workspace)
    if not session.history:
        return "No requests sent yet."
    return "\n".join(
        f"#{index}  {exchange.method} {exchange.url} -> {exchange.status} ({len(exchange.response_body)} bytes)"
        for index, exchange in enumerate(session.history)
    )


def _quote(value: str) -> str:
    return "'" + value.replace("'", "'\\''") + "'"


def _http_save_poc(arguments: JsonObject, context: ToolContext) -> str:
    session = _session(context.workspace)
    if not session.history:
        raise ValueError("no requests to save yet; send one with http_request first")
    index = cast(int, arguments.get("index", len(session.history) - 1))
    if not -len(session.history) <= index < len(session.history):
        raise IndexError(f"no request #{index}; history has {len(session.history)} (0..{len(session.history) - 1})")
    exchange = session.history[index]
    name = str(arguments["name"]).removesuffix(".sh")
    lines = ["#!/usr/bin/env bash", "set -euo pipefail", f"curl -ski -X {exchange.method} {_quote(exchange.url)} \\"]
    lines += [f"  -H {_quote(f'{header}: {content}')} \\" for header, content in exchange.request_headers]
    if exchange.request_body:
        lines.append(f"  --data-binary {_quote(exchange.request_body)} \\")
    lines[-1] = lines[-1].rstrip(" \\")
    folder = context.workspace.resolve(POC_DIR)
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{name}.sh"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    path.chmod(0o755)
    return f"Saved a replayable PoC of request #{index} ({exchange.method} -> {exchange.status}) to {context.workspace.display(path)}"


TOOLS: tuple[Tool, ...] = (
    Tool(
        name="http_request",
        title="Send an HTTP request",
        description=(
            "Send one HTTP request and get the status, response headers and body. Keeps cookies and any default "
            "headers across calls, reaches local/internal targets, and does not follow redirects. Use this instead "
            "of curl when a finding needs session state (login, then act) or exact control of method/headers/body."
        ),
        parameters={
            "type": "object",
            "additionalProperties": False,
            "required": ["method", "url"],
            "properties": {
                "method": {"type": "string", "description": "GET, POST, PUT, DELETE, PATCH, ..."},
                "url": {"type": "string", "description": "Absolute URL, e.g. http://127.0.0.1:3000/rest/user/login"},
                "headers": {"type": "object", "description": "Extra headers for this request; override the defaults"},
                "body": {"type": "string", "description": "Raw request body. Set Content-Type in headers yourself"},
            },
        },
        run=_http_request,
    ),
    Tool(
        name="http_set_header",
        title="Set a default header",
        description=(
            "Set a header sent on every later http_request in this job, e.g. Authorization after a login. "
            "An empty value removes it. The cookie jar is handled automatically and needs no header here."
        ),
        parameters={
            "type": "object",
            "additionalProperties": False,
            "required": ["name"],
            "properties": {
                "name": {"type": "string", "description": "Header name, e.g. Authorization or X-API-Key"},
                "value": {"type": "string", "description": "Header value, e.g. 'Bearer <token>'. Empty to remove the header"},
            },
        },
        run=_http_set_header,
    ),
    Tool(
        name="http_history",
        title="List HTTP requests",
        description="List the requests sent this job with their index and status, to pick one to save as a PoC.",
        parameters={"type": "object", "additionalProperties": False, "properties": {}},
        run=_http_history,
    ),
    Tool(
        name="http_save_poc",
        title="Save an HTTP PoC",
        description=(
            "Write a past request (default the last) to /work/pocs/<name>.sh as a runnable curl command, "
            "so an auditor can reproduce the finding. Count these in confirmed_with_poc."
        ),
        parameters={
            "type": "object",
            "additionalProperties": False,
            "required": ["name"],
            "properties": {
                "name": {"type": "string", "description": "PoC file name without a path, e.g. idor_basket"},
                "index": {"type": "integer", "description": "Request number from http_history; default the last"},
            },
        },
        run=_http_save_poc,
    ),
)
