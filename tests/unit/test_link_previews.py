from __future__ import annotations

import base64
import ipaddress
import socket
import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from gofer.core.public_fetch import PublicFetchError, public_address
from gofer.ui import link_previews
from gofer.ui.link_previews import (
    LinkPreviews,
    PreviewError,
    PrivateAddressError,
    page_metadata,
    youtube_id,
)

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 40
# A public address the named test hosts resolve to; the real connection goes to the local server.
PUBLIC = "93.184.216.34"


def resolver(*addresses: str):
    def resolve(_host, port, type=None):  # noqa: A002
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (a, port)) for a in addresses]

    return resolve


@pytest.mark.parametrize(
    "url",
    [
        "https://www.youtube.com/watch?v=dQw4w9WgXcQ&t=10",
        "https://youtu.be/dQw4w9WgXcQ",
        "https://m.youtube.com/shorts/dQw4w9WgXcQ",
        "https://www.youtube-nocookie.com/embed/dQw4w9WgXcQ",
    ],
)
def test_youtube_links_name_their_video(url: str) -> None:
    assert youtube_id(url) == "dQw4w9WgXcQ"


def test_other_links_are_not_videos() -> None:
    assert youtube_id("https://www.youtube.com/channel/abc") is None
    assert youtube_id("https://example.com/watch?v=dQw4w9WgXcQ") is None
    assert youtube_id("https://youtu.be/short") is None


def test_page_metadata_prefers_open_graph_and_resolves_the_image() -> None:
    html = """<html><head><title>Plain title</title>
    <meta property="og:title" content="Card  title">
    <meta name="description" content="Plain summary">
    <meta property="og:site_name" content="Example">
    <meta property="og:image" content="/img/card.png">
    </head><body><meta property="og:title" content="Ignored"></body></html>"""

    assert page_metadata(html, "https://example.com/post/1") == {
        "title": "Card title",
        "description": "Plain summary",
        "siteName": "Example",
        "image": "https://example.com/img/card.png",
        "type": "",
    }


@pytest.mark.parametrize("address", ["127.0.0.1", "10.0.0.5", "192.168.1.2", "169.254.169.254"])
def test_previews_never_reach_local_addresses(address: str) -> None:
    with pytest.raises(PreviewError, match="public web addresses"):
        link_previews.fetch("https://example.com/", "text/html", 100, resolver=resolver(address))


def test_previews_reject_other_schemes_and_ports() -> None:
    with pytest.raises(PreviewError):
        link_previews.fetch("file:///etc/passwd", "text/html", 100, resolver=resolver("1.1.1.1"))
    with pytest.raises(PreviewError, match="standard web ports"):
        link_previews.fetch(
            "https://example.com:8443/", "text/html", 100, resolver=resolver("1.1.1.1")
        )


def test_page_preview_inlines_a_small_thumbnail(monkeypatch) -> None:
    png = b"\x89PNG\r\n\x1a\n" + b"0" * 20
    pages = {
        "https://example.com/a": (
            "https://example.com/a",
            "text/html",
            b'<head><meta property="og:title" content="A"><meta property="og:image" '
            b'content="https://cdn.example.com/a.png"></head>',
            False,
        ),
        "https://cdn.example.com/a.png": ("https://cdn.example.com/a.png", "image/png", png, False),
    }
    calls: list[str] = []

    def fake_fetch(url, _accept, _limit, **_kwargs):
        calls.append(url)
        return pages[url]

    monkeypatch.setattr(link_previews, "fetch", fake_fetch)
    previews = LinkPreviews()

    preview = previews.get("https://example.com/a")

    assert preview["title"] == "A"
    assert preview["kind"] == "page"
    assert preview["image"] == "data:image/png;base64," + base64.b64encode(png).decode()
    # A second request is served from memory.
    assert previews.get("https://example.com/a") == preview
    assert calls == ["https://example.com/a", "https://cdn.example.com/a.png"]


def test_oversized_or_non_image_thumbnails_are_left_out(monkeypatch) -> None:
    monkeypatch.setattr(
        link_previews, "fetch", lambda *_a, **_k: ("u", "image/svg+xml", b"<svg/>", False)
    )
    assert link_previews.thumbnail("https://example.com/a.svg") == ""
    monkeypatch.setattr(link_previews, "fetch", lambda *_a, **_k: ("u", "image/png", b"x", True))
    assert link_previews.thumbnail("https://example.com/big.png") == ""


def test_youtube_preview_uses_oembed_and_the_video_thumbnail(monkeypatch) -> None:
    def fake_fetch(url, _accept, _limit, **_kwargs):
        if url.startswith("https://www.youtube.com/oembed"):
            return url, "application/json", b'{"title":"Talk","author_name":"Chan"}', False
        assert url == "https://i.ytimg.com/vi/dQw4w9WgXcQ/hqdefault.jpg"
        return url, "image/jpeg", b"jpg", False

    monkeypatch.setattr(link_previews, "fetch", fake_fetch)

    preview = link_previews.build_preview("https://youtu.be/dQw4w9WgXcQ")

    assert preview == {
        "url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
        "kind": "video",
        "title": "Talk",
        "description": "Chan",
        "siteName": "YouTube",
        "image": "data:image/jpeg;base64," + base64.b64encode(b"jpg").decode(),
    }


# A real fetch against a local server. Named hosts resolve to a public address and IP
# literals to themselves, so the address checks run as they would for real; every
# connection the fetcher makes is then sent to the local server instead.

Route = Callable[[BaseHTTPRequestHandler], None]


@dataclass
class Site:
    routes: dict[str, Route] = field(default_factory=dict)
    connects: list[tuple[str, int]] = field(default_factory=list)
    requests: list[str] = field(default_factory=list)
    stopped: threading.Event = field(default_factory=threading.Event)
    # Set when the fetcher closed a connection while a route was still writing to it.
    dropped: threading.Event = field(default_factory=threading.Event)


class _Handler(BaseHTTPRequestHandler):
    site: Site

    def do_GET(self) -> None:  # noqa: N802 - the http.server name
        self.site.requests.append(self.path)
        route = self.site.routes.get(self.path, respond(404, b"missing"))
        try:
            route(self)
        except (BrokenPipeError, ConnectionResetError):
            # The fetcher stopped reading, as it should past a limit or deadline.
            self.site.dropped.set()

    def log_message(self, *_args: object) -> None:
        pass


def respond(
    status: int,
    body: bytes = b"",
    content_type: str = "text/html",
    headers: tuple[tuple[str, str], ...] = (),
) -> Route:
    def send(handler: BaseHTTPRequestHandler) -> None:
        handler.send_response(status)
        handler.send_header("Content-Type", content_type)
        handler.send_header("Content-Length", str(len(body)))
        for name, value in headers:
            handler.send_header(name, value)
        handler.end_headers()
        handler.wfile.write(body)

    return send


def redirect(location: str | None) -> Route:
    return respond(302, headers=(("Location", location),) if location is not None else ())


def resolve_test_host(host: str, port: int, type=None):  # noqa: A002
    try:
        address = str(ipaddress.ip_address(host))
    except ValueError:
        address = PUBLIC
    return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (address, port))]


@pytest.fixture
def site(monkeypatch) -> Iterator[Site]:
    site = Site()
    server = ThreadingHTTPServer(("127.0.0.1", 0), type("Handler", (_Handler,), {"site": site}))
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    port = server.server_address[1]
    real_connect = socket.create_connection

    def connect(address, timeout=None, *_args, **_kwargs):
        site.connects.append(address)
        return real_connect(("127.0.0.1", port), timeout)

    monkeypatch.setattr(link_previews.socket, "create_connection", connect)
    yield site
    site.stopped.set()
    server.shutdown()
    server.server_close()
    thread.join(5)


def get(path: str, limit: int = 4096, *, url: str = "http://example.com"):
    return link_previews.fetch(url + path, "*/*", limit, resolver=resolve_test_host)


def test_fetch_reads_the_page_from_the_one_pinned_public_address(site: Site) -> None:
    site.routes["/"] = respond(200, b"<html>hi</html>", "Text/HTML; charset=utf-8")

    assert get("/") == ("http://example.com/", "text/html", b"<html>hi</html>", False)
    assert site.connects == [(PUBLIC, 80)]


@pytest.mark.parametrize(
    ("target", "address"),
    [
        ("http://127.0.0.1/", "127.0.0.1"),
        ("http://169.254.169.254/latest/meta-data/", "169.254.169.254"),
    ],
)
def test_redirects_to_this_computer_or_the_cloud_metadata_address_are_refused(
    site: Site, target: str, address: str
) -> None:
    site.routes["/go"] = redirect(target)

    with pytest.raises(PrivateAddressError) as refused:
        get("/go")

    assert refused.value.address == address
    # The redirect is checked before connecting: only the public first hop was reached.
    assert site.connects == [(PUBLIC, 80)]


def test_a_redirect_to_another_port_is_refused(site: Site) -> None:
    site.routes["/go"] = redirect("http://example.com:8080/admin")

    with pytest.raises(PreviewError, match="standard web ports"):
        get("/go")
    assert site.connects == [(PUBLIC, 80)]


def test_a_redirect_to_a_local_file_is_refused(site: Site) -> None:
    site.routes["/go"] = redirect("file:///etc/passwd")

    with pytest.raises(PreviewError, match="public http or https link"):
        get("/go")
    assert site.connects == [(PUBLIC, 80)]


def test_a_redirect_without_a_destination_is_refused(site: Site) -> None:
    site.routes["/go"] = redirect(None)

    with pytest.raises(PreviewError, match="redirected without a destination"):
        get("/go")


def test_an_error_status_names_the_status(site: Site) -> None:
    with pytest.raises(PreviewError) as refused:
        get("/missing")

    assert str(refused.value) == "The site returned HTTP 404"


def test_four_redirects_are_followed_and_a_fifth_is_refused(site: Site) -> None:
    for hop in range(1, 6):
        site.routes[f"/hop/{hop}"] = redirect(f"/hop/{hop - 1}")
    site.routes["/hop/0"] = respond(200, b"arrived")

    assert get("/hop/4") == ("http://example.com/hop/0", "text/html", b"arrived", False)
    assert site.requests == ["/hop/4", "/hop/3", "/hop/2", "/hop/1", "/hop/0"]

    site.requests.clear()
    with pytest.raises(PreviewError, match="Too many redirects"):
        get("/hop/5")
    assert site.requests == ["/hop/5", "/hop/4", "/hop/3", "/hop/2", "/hop/1"]


def test_a_page_over_the_limit_is_cut_short(site: Site) -> None:
    limit = link_previews.PAGE_LIMIT
    site.routes["/big"] = respond(200, b"a" * (limit + 100))
    site.routes["/full"] = respond(200, b"a" * limit)

    _url, _mime, body, truncated = get("/big", limit)
    assert truncated is True and len(body) == limit
    assert get("/full", limit)[3] is False


def test_a_site_that_drips_bytes_is_dropped_at_the_deadline(site: Site, monkeypatch) -> None:
    def drip(handler: BaseHTTPRequestHandler) -> None:
        handler.send_response(200)
        handler.send_header("Content-Type", "text/html")
        handler.send_header("Content-Length", "1000000")
        handler.end_headers()
        # Each byte comes well inside the socket timeout; only the overall deadline ends it.
        until = time.monotonic() + 10
        while time.monotonic() < until and not site.stopped.is_set():
            handler.wfile.write(b"x")
            time.sleep(0.05)

    site.routes["/slow"] = drip
    monkeypatch.setattr(link_previews, "FETCH_DEADLINE_SECONDS", 1)
    started = time.monotonic()

    with pytest.raises(PreviewError, match="The site did not answer") as refused:
        get("/slow", link_previews.PAGE_LIMIT)

    assert time.monotonic() - started < 1 + 1
    assert isinstance(refused.value.__cause__, TimeoutError)


def drip_answer(site: Site, start: bytes, more: bytes, every: float = 0.05) -> Route:
    """Writes ``start``, then ``more`` again and again, each well inside the socket timeout.

    Nothing here ends the answer for ten seconds, so only the fetch deadline can.
    """

    def send(handler: BaseHTTPRequestHandler) -> None:
        handler.wfile.write(start)
        until = time.monotonic() + 10
        while time.monotonic() < until and not site.stopped.is_set():
            handler.wfile.write(more)
            time.sleep(every)

    return send


SLOW_ANSWERS = {
    # A status line that never ends: http.client reads up to 64 KiB of it.
    "status line": (b"HTTP/1.1 200 ", b"O"),
    # A header line that never ends, after a good status line.
    "header": (b"HTTP/1.1 200 OK\r\nContent-Type: text/html\r\nX-Slow: ", b"a"),
    # http.client skips interim answers without limit, however fast they come.
    "interim answers": (b"", b"HTTP/1.1 100 Continue\r\n\r\n"),
}


def assert_dropped_at_deadline(site: Site, started: float, deadline: float, error) -> None:
    assert time.monotonic() - started < deadline + 1
    assert isinstance(error.value.__cause__, TimeoutError)
    # The fetcher closed the connection: the site's next write failed.
    assert site.dropped.wait(2)


@pytest.mark.parametrize("answer", SLOW_ANSWERS, ids=str)
def test_a_site_that_drips_its_status_or_headers_is_dropped_at_the_deadline(
    site: Site, monkeypatch, answer: str
) -> None:
    site.routes["/slow"] = drip_answer(site, *SLOW_ANSWERS[answer])
    monkeypatch.setattr(link_previews, "FETCH_DEADLINE_SECONDS", 1)
    started = time.monotonic()

    with pytest.raises(PreviewError, match="The site did not answer") as refused:
        get("/slow")

    assert_dropped_at_deadline(site, started, 1, refused)


@pytest.mark.parametrize(
    "load",
    [
        pytest.param(lambda url: LinkPreviews(resolve_test_host).get(url), id="preview"),
        pytest.param(
            lambda url: link_previews.chat_image(url, resolver=resolve_test_host), id="chat image"
        ),
    ],
)
def test_previews_and_chat_images_stop_waiting_for_slow_headers(
    site: Site, monkeypatch, load: Callable[[str], object]
) -> None:
    site.routes["/slow"] = drip_answer(site, *SLOW_ANSWERS["header"])
    monkeypatch.setattr(link_previews, "FETCH_DEADLINE_SECONDS", 1)
    started = time.monotonic()

    with pytest.raises(PreviewError, match="The site did not answer") as refused:
        load("http://example.com/slow")

    assert_dropped_at_deadline(site, started, 1, refused)


def test_a_redirect_gets_only_the_time_left_not_a_fresh_deadline(site: Site, monkeypatch) -> None:
    def late_redirect(handler: BaseHTTPRequestHandler) -> None:
        time.sleep(1.5)
        redirect("/slow")(handler)

    site.routes["/go"] = late_redirect
    site.routes["/slow"] = drip_answer(site, *SLOW_ANSWERS["header"])
    monkeypatch.setattr(link_previews, "FETCH_DEADLINE_SECONDS", 2)
    started = time.monotonic()

    with pytest.raises(PreviewError, match="The site did not answer") as refused:
        get("/go")

    # A fresh deadline for the second hop would end near 1.5 + 2 seconds.
    assert site.requests == ["/go", "/slow"]
    assert_dropped_at_deadline(site, started, 2, refused)


def test_a_redirect_that_comes_after_the_deadline_is_not_followed(site: Site, monkeypatch) -> None:
    def late_redirect(handler: BaseHTTPRequestHandler) -> None:
        time.sleep(1.2)
        redirect("/next")(handler)

    site.routes["/go"] = late_redirect
    site.routes["/next"] = respond(200, b"too late")
    monkeypatch.setattr(link_previews, "FETCH_DEADLINE_SECONDS", 1)

    with pytest.raises(PreviewError, match="The site did not answer") as refused:
        get("/go")

    assert isinstance(refused.value.__cause__, TimeoutError)
    assert site.requests == ["/go"]
    assert site.connects == [(PUBLIC, 80)]


def test_a_page_on_a_kept_alive_connection_is_read_whole(site: Site) -> None:
    def keep_alive(handler: BaseHTTPRequestHandler) -> None:
        # HTTP/1.1 without Connection: close leaves the socket to the fetcher to close.
        handler.protocol_version = "HTTP/1.1"
        respond(200, b"<html>kept</html>")(handler)

    site.routes["/"] = keep_alive

    assert get("/") == ("http://example.com/", "text/html", b"<html>kept</html>", False)


def test_https_needs_a_real_tls_handshake(site: Site) -> None:
    # The local server speaks plain HTTP, so the certificate check can't pass.
    site.routes["/"] = respond(200, b"plain")

    with pytest.raises(PreviewError, match="The site did not answer"):
        get("/", url="https://example.com")
    assert site.connects == [(PUBLIC, 443)]


def test_chat_images_need_a_text_address_of_at_most_2048_characters(site: Site) -> None:
    base = "http://example.com/"
    too_long = base + "a" * (2049 - len(base))
    assert len(too_long) == 2049
    for url in (too_long, "", None, 12345):
        with pytest.raises(PreviewError, match="at most 2,048 characters"):
            link_previews.chat_image(url, resolver=resolve_test_host)  # type: ignore[arg-type]
    assert site.requests == []

    longest = base + "a" * (2048 - len(base))
    site.routes["/" + "a" * (2048 - len(base))] = respond(200, PNG, "image/png")
    assert link_previews.chat_image(longest, resolver=resolve_test_host)["mime"] == "image/png"


def test_a_chat_image_over_the_limit_is_refused(site: Site) -> None:
    site.routes["/big.png"] = respond(
        200, PNG + b"\x00" * (link_previews.CHAT_IMAGE_LIMIT + 1 - len(PNG)), "image/png"
    )

    with pytest.raises(link_previews.ImageTooLargeError, match="too large"):
        link_previews.chat_image("http://example.com/big.png", resolver=resolve_test_host)


def test_a_chat_image_type_comes_from_its_bytes_not_the_header(site: Site) -> None:
    svg = b"<svg xmlns='http://www.w3.org/2000/svg'/>"
    site.routes["/trick.png"] = respond(200, svg, "image/png")
    site.routes["/cat"] = respond(200, PNG, "text/html")

    with pytest.raises(PreviewError, match="isn't a JPEG, PNG, GIF or WebP image"):
        link_previews.chat_image("http://example.com/trick.png", resolver=resolve_test_host)
    assert link_previews.chat_image("http://example.com/cat", resolver=resolve_test_host) == {
        "url": "http://example.com/cat",
        "mime": "image/png",
        "data": base64.b64encode(PNG).decode("ascii"),
    }


def test_a_host_must_resolve_and_only_the_allowlist_admits_a_private_address() -> None:
    def unknown(*_args, **_kwargs):
        raise socket.gaierror("no such host")

    def nothing(*_args, **_kwargs):
        return []

    for resolve in (unknown, nothing):
        with pytest.raises(PreviewError, match="could not be found"):
            link_previews.fetch("https://nowhere.test/", "*/*", 100, resolver=resolve)
    private = resolver("10.0.0.5")
    assert public_address("intranet.test", 443, private, allowlist=["10.0.0.0/8"]) == "10.0.0.5"
    with pytest.raises(PublicFetchError) as refused:
        public_address("intranet.test", 443, private, allowlist=["other.test"])
    assert refused.value.code == "private_address"


def test_a_direct_image_link_previews_as_the_image_and_other_files_have_none(site: Site) -> None:
    site.routes["/cat.png"] = respond(200, PNG, "image/png")
    site.routes["/paper.pdf"] = respond(200, b"%PDF-1.7", "application/pdf")

    preview = link_previews.build_preview("http://example.com/cat.png", resolver=resolve_test_host)
    assert preview["kind"] == "image"
    assert preview["image"] == "data:image/png;base64," + base64.b64encode(PNG).decode()
    with pytest.raises(PreviewError, match="Only web pages have previews"):
        link_previews.build_preview("http://example.com/paper.pdf", resolver=resolve_test_host)


def test_a_page_with_an_unknown_charset_and_a_broken_image_still_previews(site: Site) -> None:
    site.routes["/post"] = respond(
        200,
        '<head><meta charset="x-unknown"><title>Café notes</title>'
        '<meta property="og:image" content="/gone.png"></head>'.encode(),
    )

    preview = link_previews.build_preview("http://example.com/post", resolver=resolve_test_host)

    assert preview["title"] == "Café notes"
    assert preview["image"] == ""
    assert site.requests == ["/post", "/gone.png"]


def test_the_preview_cache_keeps_only_the_newest_pages(monkeypatch) -> None:
    calls: list[str] = []

    def fake_fetch(url, _accept, _limit, **_kwargs):
        calls.append(url)
        return url, "text/html", b"<title>t</title>", False

    monkeypatch.setattr(link_previews, "fetch", fake_fetch)
    monkeypatch.setattr(link_previews, "CACHE_SIZE", 2)
    previews = LinkPreviews()
    for name in ("a", "b", "c", "a"):
        previews.get(f"https://example.com/{name}")

    # "a" fell out when "c" arrived, so it was fetched again.
    assert calls == [f"https://example.com/{name}" for name in ("a", "b", "c", "a")]
    with pytest.raises(PreviewError, match="public http or https link"):
        previews.get(None)  # type: ignore[arg-type]
