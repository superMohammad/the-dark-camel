"""Stateful headless-browser tools for the pentest agent: one real Chromium per job that renders
JavaScript, keeps cookies and storage across tool calls, captures the requests a page fires and its
console output, runs JS in the page, clicks and fills, and saves screenshots as evidence.

Why a plugin and not a sandbox command: plugins run in the harness process, outside the sandbox, so the
browser reaches local and internal targets directly (the web_fetch tool refuses private addresses, and a
fresh subprocess cannot keep a login across calls). The model's HTTP tools cannot run JavaScript, so a
single-page app's rendered DOM and its runtime API calls are invisible to them; this closes that gap.

Threading: every tool call runs on the harness's single run worker thread, so the Playwright sync API is
safe here as long as the browser is created and driven on that one thread, which it is. State is keyed by
the job folder, so one job cannot see another's browser. Chromium runs headless with --no-sandbox because
it is a trusted local process assessing authorized targets.

Security: it only visits and acts on what the agent asks, stores responses bounded and truncated, and
never executes anything it receives outside the page's own sandbox. The browser is registered with the
job-resource registry, so the run worker closes it when the job ends however it ends, and Chromium
subprocesses do not leak across the long-lived server process.
"""

import json
from dataclasses import dataclass, field

from playwright.sync_api import (
    Browser,
    BrowserContext,
    ConsoleMessage,
    Error,
    Page,
    Playwright,
    Request,
    Response,
    sync_playwright,
)

from qwen_harness import resources
from qwen_harness.catalog import Tool, ToolContext
from qwen_harness.jsontypes import JsonObject
from qwen_harness.workspace import Workspace

NAVIGATION_TIMEOUT_MS = 30_000
ACTION_TIMEOUT_MS = 15_000
MAX_EVENTS = 1_000
MAX_DETAIL_CHARS = 2_000
CAPTURE_DIR = "/work/.browser"
SHOTS_DIR = "/work/shots"


@dataclass(frozen=True)
class RequestEvent:
    method: str
    url: str
    resource_type: str


@dataclass(frozen=True)
class ResponseEvent:
    status: int
    url: str


@dataclass(frozen=True)
class ConsoleEvent:
    kind: str
    text: str


@dataclass
class Browser_:
    playwright: Playwright
    browser: Browser
    context: BrowserContext
    page: Page
    navigations: int = 0
    requests: list[RequestEvent] = field(default_factory=list)
    responses: list[ResponseEvent] = field(default_factory=list)
    console: list[ConsoleEvent] = field(default_factory=list)


_BROWSERS: dict[str, Browser_] = {}


def _key(workspace: Workspace) -> str:
    return str(workspace.root.resolve())


def _bind_capture(session: Browser_) -> None:
    def on_request(request: Request) -> None:
        if len(session.requests) < MAX_EVENTS:
            session.requests.append(RequestEvent(request.method, request.url, request.resource_type))

    def on_response(response: Response) -> None:
        if len(session.responses) < MAX_EVENTS:
            session.responses.append(ResponseEvent(response.status, response.url))

    def on_console(message: ConsoleMessage) -> None:
        if len(session.console) < MAX_EVENTS:
            session.console.append(ConsoleEvent(message.type, message.text[:MAX_DETAIL_CHARS]))

    def on_error(error: Error) -> None:
        if len(session.console) < MAX_EVENTS:
            session.console.append(ConsoleEvent("pageerror", str(error)[:MAX_DETAIL_CHARS]))

    session.page.on("request", on_request)
    session.page.on("response", on_response)
    session.page.on("console", on_console)
    session.page.on("pageerror", on_error)


def _start(workspace: Workspace) -> Browser_:
    playwright = sync_playwright().start()
    browser = playwright.chromium.launch(headless=True, args=["--no-sandbox"])
    context = browser.new_context(ignore_https_errors=True)
    context.set_default_timeout(ACTION_TIMEOUT_MS)
    context.set_default_navigation_timeout(NAVIGATION_TIMEOUT_MS)
    page = context.new_page()
    session = Browser_(playwright=playwright, browser=browser, context=context, page=page)
    _bind_capture(session)
    return session


def _session(workspace: Workspace) -> Browser_:
    key = _key(workspace)
    if key not in _BROWSERS:
        _BROWSERS[key] = _start(workspace)
        resources.register(key, lambda: _close(key))
    return _BROWSERS[key]


def _stop(session: Browser_) -> None:
    session.context.close()
    session.browser.close()
    session.playwright.stop()


def _close(key: str) -> None:
    session = _BROWSERS.pop(key, None)
    if session is not None:
        _stop(session)


def _bounded(text: str, room: int) -> str:
    if len(text) <= room:
        return text
    return text[:room] + f"\n[cut, {len(text) - room} more characters]"


def _browser_goto(arguments: JsonObject, context: ToolContext) -> str:
    context.cancel.check()
    session = _session(context.workspace)
    url = str(arguments["url"])
    if not url.startswith(("http://", "https://")):
        raise ValueError("url must be absolute and start with http:// or https://")
    session.requests.clear()
    session.responses.clear()
    session.console.clear()
    response = session.page.goto(url, wait_until="networkidle")
    session.navigations += 1
    folder = context.workspace.resolve(CAPTURE_DIR)
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{session.navigations:04d}.html"
    path.write_text(session.page.content(), encoding="utf-8")
    status = response.status if response is not None else 0
    head = (
        f"HTTP {status} {session.page.url}\n"
        f"Title: {session.page.title()}\n"
        f"[rendered HTML saved to {context.workspace.display(path)}; "
        f"{len(session.requests)} requests captured, see browser_network]\n\n"
    )
    body = session.page.inner_text("body") if session.page.query_selector("body") is not None else ""
    return head + _bounded(body, max(context.room - len(head), 200))


def _browser_screenshot(arguments: JsonObject, context: ToolContext) -> str:
    session = _session(context.workspace)
    name = str(arguments["name"]).removesuffix(".png")
    folder = context.workspace.resolve(SHOTS_DIR)
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{name}.png"
    session.page.screenshot(path=str(path), full_page=True)
    return f"Saved a full-page screenshot of {session.page.url} to {context.workspace.display(path)}"


def _browser_eval(arguments: JsonObject, context: ToolContext) -> str:
    session = _session(context.workspace)
    expression = str(arguments["expression"])
    result = session.page.evaluate(expression)
    try:
        rendered = json.dumps(result, indent=2, default=str)
    except (TypeError, ValueError):
        rendered = str(result)
    return _bounded(rendered, context.room)


def _browser_click(arguments: JsonObject, context: ToolContext) -> str:
    session = _session(context.workspace)
    selector = str(arguments["selector"])
    session.page.click(selector)
    return f"Clicked {selector}. Page is now {session.page.url} (title: {session.page.title()})."


def _browser_fill(arguments: JsonObject, context: ToolContext) -> str:
    session = _session(context.workspace)
    selector = str(arguments["selector"])
    value = str(arguments["value"])
    session.page.fill(selector, value)
    return f"Filled {selector} with the given value ({len(value)} characters)."


def _browser_network(arguments: JsonObject, context: ToolContext) -> str:
    session = _session(context.workspace)
    if not session.requests:
        return "No requests captured. Navigate with browser_goto first."
    status_of = {response.url: response.status for response in session.responses}
    lines = [
        f"{request.method} {request.url} -> {status_of.get(request.url, '?')} [{request.resource_type}]"
        for request in session.requests
    ]
    return _bounded("\n".join(lines), context.room)


def _browser_console(arguments: JsonObject, context: ToolContext) -> str:
    session = _session(context.workspace)
    if not session.console:
        return "No console messages or page errors captured."
    return _bounded("\n".join(f"[{event.kind}] {event.text}" for event in session.console), context.room)


def _browser_close(arguments: JsonObject, context: ToolContext) -> str:
    key = _key(context.workspace)
    if key not in _BROWSERS:
        return "No browser was open for this job."
    _close(key)
    return "Closed the browser for this job."


TOOLS: tuple[Tool, ...] = (
    Tool(
        name="browser_goto",
        title="Open a page in a real browser",
        description=(
            "Navigate a real headless Chromium to a URL, run its JavaScript, and return the status, final "
            "URL, title and rendered text. Keeps cookies and storage across calls and reaches local/internal "
            "targets. Use this instead of web_fetch when a page needs JavaScript (single-page apps)."
        ),
        parameters={
            "type": "object",
            "additionalProperties": False,
            "required": ["url"],
            "properties": {
                "url": {"type": "string", "description": "Absolute URL, e.g. http://127.0.0.1:3000/#/login"},
            },
        },
        run=_browser_goto,
    ),
    Tool(
        name="browser_screenshot",
        title="Screenshot the page",
        description="Save a full-page PNG of the current page to /work/shots/<name>.png as evidence for a finding.",
        parameters={
            "type": "object",
            "additionalProperties": False,
            "required": ["name"],
            "properties": {
                "name": {"type": "string", "description": "File name without a path, e.g. xss_popup"},
            },
        },
        run=_browser_screenshot,
    ),
    Tool(
        name="browser_eval",
        title="Run JavaScript in the page",
        description=(
            "Evaluate a JavaScript expression in the current page and return the result as JSON. Use it to "
            "inspect the DOM, read localStorage/sessionStorage, or prove a DOM-based issue. "
            "Example: 'document.cookie' or 'Object.keys(localStorage)'."
        ),
        parameters={
            "type": "object",
            "additionalProperties": False,
            "required": ["expression"],
            "properties": {
                "expression": {"type": "string", "description": "A JavaScript expression evaluated in the page"},
            },
        },
        run=_browser_eval,
    ),
    Tool(
        name="browser_click",
        title="Click an element",
        description="Click the first element matching a CSS selector, e.g. to step through a single-page-app flow.",
        parameters={
            "type": "object",
            "additionalProperties": False,
            "required": ["selector"],
            "properties": {
                "selector": {"type": "string", "description": "CSS selector, e.g. button#loginButton"},
            },
        },
        run=_browser_click,
    ),
    Tool(
        name="browser_fill",
        title="Fill an input",
        description="Type a value into the input matching a CSS selector, e.g. to fill a login form before clicking.",
        parameters={
            "type": "object",
            "additionalProperties": False,
            "required": ["selector", "value"],
            "properties": {
                "selector": {"type": "string", "description": "CSS selector of the input, e.g. input#email"},
                "value": {"type": "string", "description": "The text to type into it"},
            },
        },
        run=_browser_fill,
    ),
    Tool(
        name="browser_network",
        title="List captured requests",
        description=(
            "List the requests the page fired since the last browser_goto, with method, URL, status and type. "
            "Reveals the API endpoints a single-page app calls at runtime that are not in the HTML."
        ),
        parameters={"type": "object", "additionalProperties": False, "properties": {}},
        run=_browser_network,
    ),
    Tool(
        name="browser_console",
        title="List console output",
        description="List the console messages and page errors captured since the last browser_goto.",
        parameters={"type": "object", "additionalProperties": False, "properties": {}},
        run=_browser_console,
    ),
    Tool(
        name="browser_close",
        title="Close the browser",
        description="Close this job's browser and free the Chromium process. A later browser_goto opens a fresh one.",
        parameters={"type": "object", "additionalProperties": False, "properties": {}},
        run=_browser_close,
    ),
)
