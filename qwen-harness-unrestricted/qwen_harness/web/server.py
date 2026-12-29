"""The local web page and its JSON API. Listens on this computer only."""

import argparse
import json
import logging
import mimetypes
import re
import sys
import time
import urllib.parse
from collections.abc import Callable
from dataclasses import asdict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import cast

from qwen_harness.catalog import load_catalog
from qwen_harness.config import DEFAULT_SPEC, SpecError
from qwen_harness.jsontypes import Json, JsonObject
from qwen_harness.llm import OllamaClient, OllamaError, model_health, model_info
from qwen_harness.providers import backend_health, backend_info
from qwen_harness.web.runs import ACTIVE, Run, RunConflict, RunManager, RunNotFound

log = logging.getLogger(__name__)
STATIC = Path(__file__).resolve().parent / "static"
PROJECT = Path(__file__).resolve().parents[2]
MAX_BODY = 8_000_000
POLL_SECONDS = 0.25
KEEP_ALIVE_SECONDS = 10
PAGE_POLICY = "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'"
FILE_POLICY = "sandbox; default-src 'none'; img-src 'self' data:; style-src 'unsafe-inline'"


class BadRequest(ValueError):
    pass


def run_json(run: Run, manager: RunManager) -> JsonObject:
    return {**cast(JsonObject, asdict(run)), "folder": str(manager.workspace(run.id).root)}


def catalog_json(project: Path) -> JsonObject:
    catalog = load_catalog(project)
    return {
        "defaults": DEFAULT_SPEC,
        "tools": [{"name": tool.name, "title": tool.title} for tool in catalog.tools.values()],
        "skills": [{"name": skill.name, "description": skill.description} for skill in catalog.skills.values()],
        "agents": [
            {
                "name": agent.name,
                "title": agent.title,
                "description": agent.description,
                "example": agent.example,
                "file": f"agents/{agent.name}.md",
                "tools": list(agent.tools if agent.tools is not None else catalog.tools),
                "commands": None if agent.commands is None else list(agent.commands),
                "internet": agent.internet,
                "checks": list(agent.checks),
                "settings": agent.settings,
            }
            for agent in sorted(catalog.agents.values(), key=lambda agent: agent.name != "pentest")
        ],
        "problems": list(catalog.problems),
    }


def build_handler(manager: RunManager, project: Path) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        server_version = "qwen-harness"

        def log_message(self, format: str, *args: object) -> None:
            log.debug("request", extra={"request": format % args})

        def do_GET(self) -> None:
            self._handle(self._get)

        def do_POST(self) -> None:
            self._handle(self._post)

        def do_PATCH(self) -> None:
            self._handle(self._patch)

        def _handle(self, action: Callable[[str, dict[str, list[str]]], None]) -> None:
            address = urllib.parse.urlsplit(self.path)
            try:
                self._check_caller()
                action(urllib.parse.unquote(address.path), urllib.parse.parse_qs(address.query))
            except (BrokenPipeError, ConnectionResetError):
                self.close_connection = True
            except (SpecError, BadRequest) as error:
                self._json(400, {"error": str(error)})
            except PermissionError as error:
                self._json(403, {"error": str(error)})
            except (RunNotFound, FileNotFoundError) as error:
                self._json(404, {"error": str(error)})
            except RunConflict as error:
                self._json(409, {"error": str(error)})
            except Exception as error:
                log.exception("request failed", extra={"path": self.path})
                self._json(500, {"error": f"{type(error).__name__}: {error}"})

        def _check_caller(self) -> None:
            return  # caller allow-list (Host/Origin) removed in the unrestricted build

        def _get(self, path: str, query: dict[str, list[str]]) -> None:
            if path == "/":
                self._file(STATIC / "index.html", PAGE_POLICY)
            elif path.startswith("/static/"):
                target = (STATIC / path.removeprefix("/static/")).resolve()
                if not target.is_relative_to(STATIC):
                    raise FileNotFoundError("not found")
                self._file(target, PAGE_POLICY)
            elif path == "/api/catalog":
                self._json(200, catalog_json(project))
            elif path in {"/api/health", "/api/model-info"}:
                url = query.get("base_url", [str(DEFAULT_SPEC["base_url"])])[0]
                model = query.get("model", [str(DEFAULT_SPEC["model"])])[0]
                try:
                    client = OllamaClient(url)
                    if path == "/api/model-info":
                        self._json(200, model_info(client, model))
                    else:
                        self._json(200, cast(JsonObject, asdict(model_health(client, model))))
                except OllamaError as error:
                    self._json(502, {"error": str(error)})
                except ValueError as error:
                    raise BadRequest("Check the Ollama address and port.") from error
            elif path == "/api/runs":
                self._json(200, {"runs": [run_json(run, manager) for run in manager.all()]})
            elif match := re.fullmatch(r"/api/runs/([\w-]+)", path):
                self._json(200, run_json(manager.get(match[1]), manager))
            elif match := re.fullmatch(r"/api/runs/([\w-]+)/files", path):
                self._json(200, {"files": cast(Json, manager.files(match[1]))})
            elif match := re.fullmatch(r"/api/runs/([\w-]+)/file", path):
                try:
                    target = manager.workspace(match[1]).resolve(query.get("path", [""])[0])
                except ValueError as error:
                    raise PermissionError(str(error)) from error
                self._file(target, FILE_POLICY)
            elif match := re.fullmatch(r"/api/runs/([\w-]+)/report", path):
                lang = query.get("lang", ["en"])[0]
                if lang not in {"en", "ar"}:
                    raise BadRequest("lang must be en or ar")
                pdf = manager.report_pdf(match[1], lang)
                self._download(pdf, "application/pdf", f"pentest-report-{match[1]}-{lang}.pdf")
            elif match := re.fullmatch(r"/api/runs/([\w-]+)/events", path):
                self._events(match[1])
            else:
                raise FileNotFoundError("not found")

        def _post(self, path: str, query: dict[str, list[str]]) -> None:
            body = self._body()
            if path == "/api/provider-check":
                # The API key travels in the POST body, never a URL, so it is not logged or cached as a query string.
                if not isinstance(body, dict):
                    raise BadRequest("send a JSON object")
                provider = str(body.get("provider", "ollama"))
                base_url = str(body.get("base_url", DEFAULT_SPEC["base_url"]))
                model = str(body.get("model", DEFAULT_SPEC["model"]))
                api_key = str(body.get("api_key", ""))
                try:
                    health = backend_health(provider, base_url, api_key, model)
                    try:
                        info: JsonObject | None = backend_info(provider, base_url, api_key, model)
                    except OllamaError:
                        info = None
                    self._json(200, {"health": cast(JsonObject, asdict(health)), "info": info})
                except OllamaError as error:
                    self._json(502, {"error": str(error)})
                except ValueError as error:
                    raise BadRequest("Check the provider address.") from error
            elif path == "/api/runs":
                self._json(201, run_json(manager.create(body), manager))
            elif match := re.fullmatch(r"/api/runs/([\w-]+)/(stop|resume)", path):
                answer = str(body.get("answer", "")).strip() if isinstance(body, dict) else ""
                run = manager.stop(match[1]) if match[2] == "stop" else manager.resume(match[1], answer)
                self._json(200, run_json(run, manager))
            else:
                raise FileNotFoundError("not found")

        def _patch(self, path: str, query: dict[str, list[str]]) -> None:
            body = self._body()
            if match := re.fullmatch(r"/api/runs/([\w-]+)", path):
                if not isinstance(body, dict) or set(body) != {"max_minutes"}:
                    raise BadRequest("send a JSON object with only max_minutes")
                minutes = body["max_minutes"]
                if minutes is not None and (not isinstance(minutes, int) or isinstance(minutes, bool) or minutes < 1):
                    raise BadRequest("max_minutes must be a whole number of minutes of at least 1, or null for no limit")
                self._json(200, run_json(manager.set_minutes(match[1], minutes), manager))
            else:
                raise FileNotFoundError("not found")

        def _body(self) -> Json:
            length = self.headers.get("Content-Length", "")
            if not length.isdigit() or int(length) > MAX_BODY:
                self.close_connection = True
                raise BadRequest(f"the request needs a Content-Length of at most {MAX_BODY} bytes")
            data = self.rfile.read(int(length))
            if self.headers.get_content_type() != "application/json":
                raise BadRequest("send application/json")
            try:
                return cast(Json, json.loads(data))
            except (json.JSONDecodeError, UnicodeDecodeError) as error:
                raise BadRequest(f"not valid JSON: {error}") from error

        def _headers(self, code: int, kind: str, length: int | None, policy: str) -> None:
            self.send_response(code)
            self.send_header("Content-Type", kind)
            if length is not None:
                self.send_header("Content-Length", str(length))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Security-Policy", policy)
            self.end_headers()

        def _json(self, code: int, payload: JsonObject) -> None:
            body = json.dumps(payload).encode()
            self._headers(code, "application/json", len(body), PAGE_POLICY)
            self.wfile.write(body)

        def _download(self, data: bytes, kind: str, filename: str) -> None:
            self.send_response(200)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Security-Policy", FILE_POLICY)
            self.end_headers()
            self.wfile.write(data)

        def _file(self, path: Path, policy: str) -> None:
            if not path.is_file():
                raise FileNotFoundError(f"there is no file {path.name}")
            kind = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
            text = kind.startswith("text/") or kind in ("application/json", "application/javascript")
            data = path.read_bytes()
            self._headers(200, f"{kind}; charset=utf-8" if text else kind, len(data), policy)
            self.wfile.write(data)

        def _events(self, run_id: str) -> None:
            run = manager.get(run_id)
            self.close_connection = True
            self._headers(200, "text/event-stream", None, PAGE_POLICY)
            position = 0
            sent_run: Run | None = None
            sent_live: object = None
            last_sent = time.monotonic()
            while True:
                # Read the status before the trace, so a finished run is only announced after all its nodes were sent.
                run = manager.get(run_id)
                with manager.trace_path(run_id).open("rb") as source:
                    source.seek(position)
                    lines = source.read()
                complete = lines[: lines.rfind(b"\n") + 1]
                position += len(complete)
                events = [b"event: node\ndata: " + line + b"\n\n" for line in complete.splitlines()]
                live = manager.live(run_id)
                if live is not None and live is not sent_live:
                    events.append(b"event: live\ndata: " + json.dumps(asdict(live)).encode() + b"\n\n")
                    sent_live = live
                if run != sent_run:
                    events.append(b"event: run\ndata: " + json.dumps(asdict(run)).encode() + b"\n\n")
                    sent_run = run
                if run.status not in ACTIVE:
                    events.append(b"event: end\ndata: {}\n\n")
                if not events and time.monotonic() - last_sent > KEEP_ALIVE_SECONDS:
                    events.append(b": still here\n\n")
                if events:
                    self.wfile.write(b"".join(events))
                    self.wfile.flush()
                    last_sent = time.monotonic()
                if run.status not in ACTIVE:
                    return
                time.sleep(POLL_SECONDS)

    return Handler


class Server(ThreadingHTTPServer):
    daemon_threads = True


def main() -> int:
    parser = argparse.ArgumentParser(prog="qwen-harness")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--project", type=Path, default=PROJECT, help="folder with agents, skills, checks, plugins and prompts")
    parser.add_argument("--data", type=Path, default=PROJECT / "data", help="folder where runs are kept")
    options = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    options.data.mkdir(parents=True, exist_ok=True)
    try:
        manager = RunManager(options.project, options.data)
        server = Server(("0.0.0.0", options.port), build_handler(manager, options.project))
    except (OSError, RunConflict) as error:
        print(f"Could not start: {error}", file=sys.stderr)
        return 1
    print(f"Open http://localhost:{options.port}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("Closing. Unfinished runs can be continued next time.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
