import html
import json
import re
import urllib.parse
import urllib.request
from typing import Optional

from qwen_harness.registry import Tool

_USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
    "qwen-harness/0.1"
)


def _get(url: str, timeout: int) -> str:
    request = urllib.request.Request(url, headers={"User-Agent": _USER_AGENT, "Accept": "*/*"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        charset = response.headers.get_content_charset() or "utf-8"
        return response.read().decode(charset, errors="replace")


def _strip_html(text: str) -> str:
    text = re.sub(r"<script[^>]*>.*?</script>", " ", text, flags=re.IGNORECASE | re.DOTALL)
    text = re.sub(r"<style[^>]*>.*?</style>", " ", text, flags=re.IGNORECASE | re.DOTALL)
    text = re.sub(r"<[^>]+>", " ", text)
    text = html.unescape(text)
    return re.sub(r"\s+", " ", text).strip()


def make_web_search_tool(timeout_seconds: int = 20, backend: str = "duckduckgo", api_key: Optional[str] = None) -> Tool:
    """Minimal web search using DuckDuckGo's HTML endpoint. No API key needed.
    If a different backend is wanted, swap this whole plugin."""
    if backend != "duckduckgo":
        raise NotImplementedError(f"only duckduckgo is wired; got {backend!r}")

    def web_search(query: str, max_results: int = 5) -> list[dict]:
        max_results = max(min(int(max_results), 10), 1)
        url = "https://duckduckgo.com/html/?" + urllib.parse.urlencode({"q": query})
        body = _get(url, timeout_seconds)
        pattern = re.compile(
            r'<a[^>]+class="result__a"[^>]+href="([^"]+)"[^>]*>(.*?)</a>'
            r'.*?<a[^>]+class="result__snippet"[^>]*>(.*?)</a>',
            re.IGNORECASE | re.DOTALL,
        )
        results: list[dict] = []
        for match in pattern.finditer(body):
            raw_url = html.unescape(match.group(1))
            if "duckduckgo.com" in raw_url and "uddg=" in raw_url:
                parsed = urllib.parse.parse_qs(urllib.parse.urlparse(raw_url).query)
                if "uddg" in parsed:
                    raw_url = parsed["uddg"][0]
            results.append(
                {
                    "url": raw_url,
                    "title": _strip_html(match.group(2))[:200],
                    "snippet": _strip_html(match.group(3))[:400],
                }
            )
            if len(results) >= max_results:
                break
        return results

    return Tool(
        name="web_search",
        description="Search the web and return a list of {url, title, snippet}. Follow up with web_fetch to read a page.",
        parameters={
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "max_results": {"type": "integer", "minimum": 1, "maximum": 10},
            },
            "required": ["query"],
        },
        run=web_search,
        returns_json=True,
    )


def make_web_fetch_tool(timeout_seconds: int = 30, max_chars: int = 20_000) -> Tool:
    def web_fetch(url: str, as_text: bool = True) -> str:
        if not url.startswith(("http://", "https://")):
            raise ValueError("url must start with http:// or https://")
        body = _get(url, timeout_seconds)
        content = _strip_html(body) if as_text else body
        if len(content) > max_chars:
            content = content[:max_chars] + f"\n[truncated at {max_chars} chars]"
        return content

    return Tool(
        name="web_fetch",
        description=(
            "Fetch a URL and return its text content (HTML stripped by default). "
            "Content is truncated for context safety; use read_file on an offloaded version for the full page."
        ),
        parameters={
            "type": "object",
            "properties": {
                "url": {"type": "string"},
                "as_text": {"type": "boolean", "description": "True: strip HTML. False: raw bytes decoded as text."},
            },
            "required": ["url"],
        },
        run=web_fetch,
    )
