"""Parses OWASP Benchmark's benchmark-crawler-http.xml into per-case request templates.

The crawler file is how the Benchmark records the exact HTTP request that drives each test endpoint
to the code under test. Its shape (v1.2):

    <benchmarkSuite testsuite="benchmark" version="1.2">
      <benchmarkTest URL="https://localhost:8443/benchmark/pathtraver-00/BenchmarkTest00001"
                     tcName="BenchmarkTest00001" tcType="SERVLET">
        <cookie name="BenchmarkTest00001" value="FileName" />
      </benchmarkTest>
      ...

The request input lives in child elements: getparam (query string), formparam (POST body),
header, and cookie. There is no method attribute - a case is POST when it has any formparam,
otherwise GET. Supplying this to the probe is not leakage: it is only how to reach the endpoint,
the same information any crawler or scanner is given, and says nothing about the true verdict.
"""

from dataclasses import dataclass
from pathlib import Path
from xml.etree import ElementTree

Pair = tuple[str, str]


@dataclass(frozen=True)
class RequestTemplate:
    test_id: str
    url: str
    method: str
    get_params: tuple[Pair, ...]
    form_params: tuple[Pair, ...]
    headers: tuple[Pair, ...]
    cookies: tuple[Pair, ...]


def _pairs(element: ElementTree.Element, tag: str) -> tuple[Pair, ...]:
    return tuple(
        (child.get("name", ""), child.get("value", "")) for child in element.findall(tag) if child.get("name")
    )


def parse_crawler(path: Path) -> dict[str, RequestTemplate]:
    root = ElementTree.parse(path).getroot()
    templates: dict[str, RequestTemplate] = {}
    for entry in root.findall("benchmarkTest"):
        test_id = entry.get("tcName", "")
        url = entry.get("URL", "")
        if not test_id or not url:
            continue
        form_params = _pairs(entry, "formparam")
        templates[test_id] = RequestTemplate(
            test_id=test_id,
            url=url,
            method="POST" if form_params else "GET",
            get_params=_pairs(entry, "getparam"),
            form_params=form_params,
            headers=_pairs(entry, "header"),
            cookies=_pairs(entry, "cookie"),
        )
    return templates


def _query(params: tuple[Pair, ...]) -> str:
    return "&".join(f"{name}={value}" for name, value in params)


def curl_hint(template: RequestTemplate) -> str:
    """A ready-to-adapt curl command that reaches this endpoint's sink."""
    url = template.url
    if template.get_params:
        url = f"{url}?{_query(template.get_params)}"
    parts = ["curl", "-k", "-s", "-i"]
    if template.method == "POST":
        parts.append("-X POST")
    for name, value in template.headers:
        parts.append(f"-H '{name}: {value}'")
    for name, value in template.cookies:
        parts.append(f"-b '{name}={value}'")
    for name, value in template.form_params:
        parts.append(f"--data-urlencode '{name}={value}'")
    parts.append(f"'{url}'")
    return " ".join(parts)
