import html
import ipaddress
import re
import socket
import urllib.error
import urllib.parse
import urllib.request
from html.parser import HTMLParser
from http.client import HTTPMessage
from typing import IO, cast

from qwen_harness.cancel import CancelToken
from qwen_harness.catalog import Tool, ToolContext
from qwen_harness.jsontypes import JsonObject

_HEADERS = {
    "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) qwen-harness/0.2",
    "Accept": "text/html,application/json,text/plain,*/*",
    "Accept-Language": "en-US,en;q=0.9",
}
_TIMEOUT_SECONDS = 30
_MAX_BYTES = 5_000_000
_RETRY_DELAYS = (1.0, 4.0)
_SKIPPED = {"script", "style", "noscript", "svg", "template"}
_BLOCKS = {"p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "section", "article", "table", "pre"}


class WebError(RuntimeError):
    pass


def check_public(url: str) -> None:
    """The agent may browse the internet, but not services on this computer or the home network."""
    parts = urllib.parse.urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ValueError("the address must start with http:// or https://")
    port = parts.port or (443 if parts.scheme == "https" else 80)
    for info in socket.getaddrinfo(parts.hostname, port, type=socket.SOCK_STREAM):
        if not ipaddress.ip_address(info[4][0]).is_global:
            raise PermissionError(f"{parts.hostname} is a private address, which web tools may not open")


class _PublicOnlyRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(
        self, req: urllib.request.Request, fp: IO[bytes], code: int, msg: str, headers: HTTPMessage, newurl: str
    ) -> urllib.request.Request | None:
        check_public(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_OPENER = urllib.request.build_opener(_PublicOnlyRedirects)


def _download(url: str, cancel: CancelToken) -> tuple[str, str]:
    check_public(url)
    for attempt in range(len(_RETRY_DELAYS) + 1):
        cancel.check()
        try:
            with _OPENER.open(urllib.request.Request(url, headers=_HEADERS), timeout=_TIMEOUT_SECONDS) as response:
                body = cast(bytes, response.read(_MAX_BYTES))
                charset = response.headers.get_content_charset() or "utf-8"
                return response.headers.get_content_type(), body.decode(charset, errors="replace")
        except urllib.error.HTTPError as error:
            if (error.code != 429 and error.code < 500) or attempt == len(_RETRY_DELAYS):
                raise WebError(f"{url} answered HTTP {error.code} {error.reason}. Try another source") from error
        except (urllib.error.URLError, TimeoutError, ConnectionError) as error:
            if attempt == len(_RETRY_DELAYS):
                raise WebError(f"could not load {url}: {error}") from error
        cancel.wait(_RETRY_DELAYS[attempt])
    raise AssertionError("unreachable")


class _TextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._skip_depth = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in _SKIPPED:
            self._skip_depth += 1
        elif tag in _BLOCKS:
            self.parts.append("\n")
        elif tag in ("td", "th"):
            self.parts.append(" | ")

    def handle_endtag(self, tag: str) -> None:
        if tag in _SKIPPED:
            self._skip_depth = max(self._skip_depth - 1, 0)
        elif tag in _BLOCKS:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if not self._skip_depth:
            self.parts.append(data)


def html_to_text(page: str) -> str:
    extractor = _TextExtractor()
    extractor.feed(page)
    extractor.close()
    lines = (re.sub(r"[ \t\r\f\v\xa0]+", " ", line).strip() for line in "".join(extractor.parts).split("\n"))
    return "\n".join(line for line in lines if line)


def parse_results(page: str) -> list[tuple[str, str, str]]:
    links = list(re.finditer(r'<a[^>]+class="result__a"[^>]+href="([^"]+)"[^>]*>(.*?)</a>', page, re.DOTALL))
    results: list[tuple[str, str, str]] = []
    for index, link in enumerate(links):
        end = links[index + 1].start() if index + 1 < len(links) else len(page)
        snippet = re.search(r'class="result__snippet"[^>]*>(.*?)</a>', page[link.end() : end], re.DOTALL)
        address = html.unescape(link.group(1))
        query = urllib.parse.parse_qs(urllib.parse.urlsplit(address).query)
        address = query["uddg"][0] if "uddg" in query else address
        if "duckduckgo.com/y.js" in address:
            continue
        results.append((address, html_to_text(link.group(2)), html_to_text(snippet.group(1)) if snippet else ""))
    return results


def _web_search(arguments: JsonObject, context: ToolContext) -> str:
    count = cast(int, arguments.get("max_results", 6))
    query = str(arguments["query"])
    address = "https://html.duckduckgo.com/html/?" + urllib.parse.urlencode({"q": query})
    for delay in (0.0, 5.0):
        context.cancel.wait(delay)
        _, page = _download(address, context.cancel)
        results = parse_results(page)[:count]
        if results:
            return "\n\n".join(f"{title}\n{link}\n{snippet}" for link, title, snippet in results)
        if "No results" in page:
            return "No results. Try different words."
    raise WebError("the search site refused the request, probably rate limiting. Wait, or open a known address")


def _web_fetch(arguments: JsonObject, context: ToolContext) -> str:
    url = str(arguments["url"])
    kind, body = _download(url, context.cancel)
    if kind == "text/html" or kind == "application/xhtml+xml":
        text = html_to_text(body)
        if not text:
            raise WebError(f"{url} has no readable text, it probably needs JavaScript. Try another source")
        return text
    if kind.startswith("text/") or "json" in kind or "xml" in kind:
        return body
    raise WebError(f"{url} is a {kind} file, not a page. Download it with run_python instead")


TOOLS = (
    Tool(
        name="web_search",
        title="Search the web",
        description="Search the web. Returns title, address and a snippet per result. Open the best with web_fetch.",
        parameters={
            "type": "object",
            "additionalProperties": False,
            "required": ["query"],
            "properties": {
                "query": {"type": "string", "minLength": 1},
                "max_results": {"type": "integer", "minimum": 1, "maximum": 20, "description": "Default 6"},
            },
        },
        run=_web_search,
    ),
    Tool(
        name="web_fetch",
        title="Open a web page",
        description="Open a web page and return its readable text.",
        parameters={
            "type": "object",
            "additionalProperties": False,
            "required": ["url"],
            "properties": {"url": {"type": "string", "description": "Full address starting with https://"}},
        },
        run=_web_fetch,
    ),
)
