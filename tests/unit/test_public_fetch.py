"""The one pinned public fetch behind link previews, read-web-page and Second Brain capture."""

from __future__ import annotations

import ast
import socket
import threading
from collections.abc import Callable, Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

from gofer.core import public_fetch
from gofer.core.public_fetch import PublicFetchError, decode_text
from gofer.rattish import web_page
from gofer.ui import brain_research, link_previews

SOURCE_ROOT = Path(__file__).parents[2] / "src" / "gofer"
# A public address the test host resolves to; the real connection goes to the local server.
PUBLIC = "93.184.216.34"
PAGE = "<html><head><title>Café notes</title></head><body><p>Café notes</p></body></html>"
ROUTES: dict[str, tuple[int, dict[str, str], bytes]] = {
    "/bogus-charset": (200, {"Content-Type": "text/html; charset=bogus-xx"}, PAGE.encode()),
    "/moved": (302, {}, b""),
}


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def do_GET(self) -> None:  # noqa: N802
        status, headers, body = ROUTES.get(self.path, (404, {}, b"missing"))
        self.send_response(status)
        for name, value in headers.items():
            self.send_header(name, value)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_args: Any) -> None:
        pass


SYSTEM_RESOLVER = socket.getaddrinfo


def resolve(host: str, port: int, *args: Any, **kwargs: Any) -> list[Any]:
    if host == "site.example":
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (PUBLIC, port))]
    if host == "127.0.0.1":
        # The loopback server the test connects to in place of the public address.
        return SYSTEM_RESOLVER(host, port, *args, **kwargs)
    raise socket.gaierror("no such host")


@pytest.fixture
def site(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[tuple[str, int]]]:
    """Every connection to the public address reaches a loopback server instead."""
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    server.daemon_threads = True
    # A fetch that stops reading at its limit closes the connection mid-answer.
    server.handle_error = lambda *_args: None  # type: ignore[method-assign]
    thread = threading.Thread(target=server.serve_forever, args=(0.05,), daemon=True)
    thread.start()
    port = server.server_address[1]
    connects: list[tuple[str, int]] = []
    real_connect = socket.create_connection

    def connect(address: tuple[str, int], timeout: float | None = None, *_a: Any, **_k: Any):
        connects.append(address)
        return real_connect(("127.0.0.1", port), timeout)

    monkeypatch.setattr(socket, "create_connection", connect)
    # Second Brain capture resolves with the system resolver.
    monkeypatch.setattr(socket, "getaddrinfo", resolve)
    try:
        yield connects
    finally:
        server.shutdown()
        server.server_close()
        thread.join(5)


def _preview(url: str) -> str:
    return str(link_previews.build_preview(url, resolver=resolve)["title"])


def _read_web_page(url: str) -> str:
    return str(web_page.read_web_page(url, resolver=resolve)["title"])


def _capture(url: str) -> str:
    return brain_research.fetch_public_page(url, threading.Event())


FETCHERS: dict[str, tuple[Callable[[str], str], Callable[[BaseException], bool]]] = {
    "link preview": (_preview, lambda exc: isinstance(exc, link_previews.PreviewError)),
    "read-web-page": (_read_web_page, lambda exc: isinstance(exc, web_page.WebPageError)),
    # Capture's own error is a plain ValueError, which a PreviewError also is.
    "Second Brain capture": (_capture, lambda exc: type(exc) is ValueError),
}


@pytest.mark.parametrize("fetcher", FETCHERS)
def test_each_fetcher_decodes_or_raises_only_its_own_error(
    fetcher: str, site: list[tuple[str, int]]
) -> None:
    read, own_error = FETCHERS[fetcher]

    # An unknown charset name in the header falls back to the page's UTF-8.
    assert "Café notes" in read("http://site.example/bogus-charset")
    for url in (
        "http://site.example/moved",  # a 302 without a Location
        "http://nowhere.example/",  # a host that doesn't resolve
        "http://site.example:99999/",  # a port out of range
    ):
        with pytest.raises(Exception) as caught:
            read(url)
        assert own_error(caught.value), f"{fetcher} raised {caught.type.__name__} for {url}"
        assert not isinstance(caught.value, PublicFetchError)
    # Only the page and the one redirect were requested, each from the checked address.
    assert site == [(PUBLIC, 80), (PUBLIC, 80)]


def _shared_fetch(url: str, **kwargs: Any) -> public_fetch.PublicResponse:
    options: dict[str, Any] = {
        "headers": {"Accept": "*/*"},
        "limit": 4096,
        "deadline_seconds": 5,
        "idle_seconds": 5,
        "max_redirects": 4,
        "resolver": resolve,
    }
    return public_fetch.fetch(url, **{**options, **kwargs})


@pytest.mark.parametrize(
    ("url", "code", "reason"),
    [
        ("http://site.example/moved", public_fetch.NO_LOCATION, ""),
        ("http://nowhere.example/", public_fetch.NOT_FOUND, ""),
        ("http://site.example:99999/", public_fetch.BAD_URL, "invalid"),
        ("http://site.example:0/", public_fetch.BAD_URL, "invalid"),
        ("ftp://site.example/", public_fetch.BAD_URL, "scheme"),
        ("http://user:pw@site.example/", public_fetch.BAD_URL, "credentials"),
        ("http://site.example/missing", public_fetch.HTTP_STATUS, ""),
    ],
)
def test_the_shared_fetch_names_each_failure_with_a_code(
    site: list[tuple[str, int]], url: str, code: str, reason: str
) -> None:
    with pytest.raises(PublicFetchError) as caught:
        _shared_fetch(url)
    assert caught.value.code == code
    assert caught.value.reason == reason
    if code in {public_fetch.NO_LOCATION, public_fetch.HTTP_STATUS}:
        assert caught.value.status == (302 if code == public_fetch.NO_LOCATION else 404)


def test_the_shared_fetch_keeps_to_the_port_set_and_checks_the_type_before_the_body(
    site: list[tuple[str, int]],
) -> None:
    with pytest.raises(PublicFetchError) as caught:
        _shared_fetch("https://site.example:8443/", ports=(80, 443))
    assert (caught.value.code, caught.value.reason) == (public_fetch.BAD_URL, "port")
    assert site == []

    seen: list[str] = []
    page = _shared_fetch("http://site.example/bogus-charset", check_type=seen.append)
    assert seen == ["text/html"]
    assert (page.mime, page.charset, page.truncated) == ("text/html", "bogus-xx", False)
    assert decode_text(page.body, page.charset) == PAGE

    cut = _shared_fetch("http://site.example/bogus-charset", limit=10)
    assert cut.body == PAGE.encode()[:10] and cut.truncated


def test_the_shared_fetch_stops_when_cancelled_and_refuses_private_addresses() -> None:
    cancelled = threading.Event()
    cancelled.set()
    with pytest.raises(PublicFetchError) as caught:
        _shared_fetch("http://site.example/", cancel=cancelled)
    assert caught.value.code == public_fetch.CANCELLED

    def private(host: str, port: int, *_a: Any, **_k: Any) -> list[Any]:
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.0.0.7", port))]

    with pytest.raises(PublicFetchError) as refused:
        _shared_fetch("http://site.example/", resolver=private)
    assert (refused.value.code, refused.value.address) == (public_fetch.PRIVATE_ADDRESS, "10.0.0.7")


@pytest.mark.parametrize("address", ["239.255.255.250", "ff02::1"])
def test_the_shared_fetch_refuses_a_host_that_resolves_to_multicast(address: str) -> None:
    # Python counts multicast as global; the shared address rule refuses it anyway.
    family = socket.AF_INET6 if ":" in address else socket.AF_INET
    lookups: list[str] = []

    def multicast(host: str, port: int, *_a: Any, **_k: Any) -> list[Any]:
        lookups.append(host)
        return [(family, socket.SOCK_STREAM, 6, "", (address, port))]

    with pytest.raises(PublicFetchError) as refused:
        _shared_fetch("http://ssdp.example/", resolver=multicast)
    assert (refused.value.code, refused.value.address) == (public_fetch.PRIVATE_ADDRESS, address)
    assert str(refused.value) == (
        f"ssdp.example resolves to the private or loopback address {address}."
    )
    assert lookups == ["ssdp.example"]


def test_decoding_tries_the_header_then_the_bom_then_meta_then_utf8() -> None:
    latin = "Café".encode("latin-1")
    assert decode_text(latin, "latin-1") == "Café"
    assert decode_text(b"\xef\xbb\xbfCaf\xc3\xa9", None) == "Café"
    meta = b'<meta charset="windows-1252"><p>\x93quoted\x94</p>'
    assert decode_text(meta, None) == '<meta charset="windows-1252"><p>“quoted”</p>'
    # The header wins over the page's own meta tag.
    assert decode_text(meta, "utf-8").endswith("<p>�quoted�</p>")
    # Unknown names, and names of codecs that aren't text encodings, are skipped.
    for charset in ("bogus-xx", "base64", "rot13", "utf\x008"):
        assert decode_text("Café".encode(), charset) == "Café"


# Only these modules may open an HTTP connection themselves. Every fetch of a page from
# the web goes through public_fetch, which pins the checked address.
HTTP_CONNECTION_MODULES = {
    "core/public_fetch.py",
    # The workflow HTTP step's connections, pinned by its network policy.
    "core/http.py",
    # MCP servers a workflow names, under the same policy.
    "rattish/mcp_tool.py",
    # The CLI talking to the local backend.
    "cli/client.py",
}
CONNECTION_CLASSES = {"HTTPConnection", "HTTPSConnection"}


def _annotation_nodes(tree: ast.AST) -> set[int]:
    """IDs of every node inside a type annotation, where naming a class builds nothing."""
    inside: set[int] = set()
    for node in ast.walk(tree):
        annotations: list[ast.AST | None] = []
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            arguments = node.args
            annotations.append(node.returns)
            for arg in [
                *arguments.posonlyargs,
                *arguments.args,
                *arguments.kwonlyargs,
                arguments.vararg,
                arguments.kwarg,
            ]:
                if arg is not None:
                    annotations.append(arg.annotation)
        elif isinstance(node, ast.AnnAssign):
            annotations.append(node.annotation)
        for annotation in annotations:
            if annotation is not None:
                inside.update(id(child) for child in ast.walk(annotation))
    return inside


def _connection_uses(path: Path) -> list[str]:
    text = path.read_text(encoding="utf-8")
    if not any(name in text for name in CONNECTION_CLASSES):
        return []
    tree = ast.parse(text, filename=str(path))
    skip = _annotation_nodes(tree)
    uses: list[str] = []
    for node in ast.walk(tree):
        if id(node) in skip:
            continue
        if isinstance(node, ast.ImportFrom) and node.module == "http.client":
            names = {alias.name for alias in node.names}
            if names & CONNECTION_CLASSES or "*" in names:
                uses.append(f"line {node.lineno}: imports {', '.join(sorted(names))}")
        elif isinstance(node, ast.Attribute) and node.attr in CONNECTION_CLASSES:
            uses.append(f"line {node.lineno}: {node.attr}")
    return uses


def test_only_the_listed_modules_construct_http_connections() -> None:
    found = {
        path.relative_to(SOURCE_ROOT).as_posix(): uses
        for path in sorted(SOURCE_ROOT.rglob("*.py"))
        if (uses := _connection_uses(path))
    }
    outside = {name: uses for name, uses in found.items() if name not in HTTP_CONNECTION_MODULES}
    assert outside == {}, (
        "Fetch web pages through gofer.core.public_fetch instead of opening an HTTP "
        f"connection: {outside}"
    )
    # The list stays exact: a module that stops opening connections leaves it.
    assert set(found) == HTTP_CONNECTION_MODULES


def test_the_guard_sees_construction_but_not_annotations(tmp_path: Path) -> None:
    source = tmp_path / "sample.py"
    source.write_text(
        "import http.client\n"
        "def typed(c: http.client.HTTPConnection) -> http.client.HTTPSConnection: ...\n"
        "holder: http.client.HTTPConnection | None = None\n",
        encoding="utf-8",
    )
    assert _connection_uses(source) == []
    source.write_text(
        "import http.client\nfrom http.client import HTTPSConnection\n"
        "conn = http.client.HTTPConnection('example.com')\n",
        encoding="utf-8",
    )
    assert _connection_uses(source) == [
        "line 2: imports HTTPSConnection",
        "line 3: HTTPConnection",
    ]
