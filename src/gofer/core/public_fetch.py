"""One GET of a public web address, pinned to an address checked before connecting.

Link previews, read-web-page and Second Brain capture all fetch pages through ``fetch``.
Every hop, redirects included, resolves the host once, refuses it when any answer is on
this computer, a private network, link-local, multicast or otherwise not public (unless a
network-allowlist entry admits it), and connects a socket to that one checked address, so
a later DNS answer can't swap it. The workflow HTTP step checks with the same rule,
``network_policy.checked_address``. TLS
checks the certificate against the URL's host. The status line, headers and body all
arrive before one deadline. No cookies, proxy or credentials are used.

Failures raise ``PublicFetchError`` with a ``code``; each caller turns the code into its
own error type and wording. A timeout, TLS or connection failure keeps the network error
as its ``__cause__``.
"""

from __future__ import annotations

import http.client
import re
import socket
import ssl
import threading
import time
from collections.abc import Callable, Collection, Iterable
from dataclasses import dataclass
from typing import Any
from urllib.parse import urljoin, urlsplit

from gofer.core.network_policy import AddressRefused, checked_address
from gofer.utils.http_read import read_before, response_before

Resolver = Callable[..., Any]

REDIRECT_STATUSES = frozenset({301, 302, 303, 307, 308})
SUCCESS_STATUSES = range(200, 300)

# The codes PublicFetchError carries.
BAD_URL = "bad_url"
NOT_FOUND = "not_found"
PRIVATE_ADDRESS = "private_address"
TOO_MANY_REDIRECTS = "too_many_redirects"
NO_LOCATION = "no_location"
HTTP_STATUS = "http_status"
TIMEOUT = "timeout"
TLS = "tls"
UNREACHABLE = "unreachable"
CANCELLED = "cancelled"


class PublicFetchError(Exception):
    """Why a fetch failed: ``code`` is one of the codes above.

    ``url`` is the hop that failed (it can hold tokens, so callers show only its origin),
    ``host`` its host, ``address`` the refused address for ``private_address``,
    ``status`` the HTTP status for ``http_status`` and ``no_location``, ``reason`` which
    URL check failed for ``bad_url`` (``invalid``, ``scheme``, ``credentials`` or
    ``port``), and ``detail`` a short cause for ``tls`` and ``unreachable``.
    """

    def __init__(
        self,
        code: str,
        message: str,
        *,
        url: str = "",
        host: str = "",
        address: str = "",
        status: int = 0,
        reason: str = "",
        detail: str = "",
    ) -> None:
        super().__init__(message)
        self.code = code
        self.url = url
        self.host = host
        self.address = address
        self.status = status
        self.reason = reason
        self.detail = detail


@dataclass(frozen=True)
class Target:
    scheme: str
    host: str
    port: int
    path: str


@dataclass(frozen=True)
class PublicResponse:
    url: str
    status: int
    mime: str
    charset: str | None
    headers: http.client.HTTPMessage
    body: bytes
    truncated: bool


def check_url(url: str, *, ports: Collection[int] | None = None) -> Target:
    """The scheme, host, port and path of an http or https URL without credentials.

    ``ports``, when given, lists the only ports allowed.
    """
    try:
        parsed = urlsplit(url.strip())
        host = parsed.hostname
        explicit = parsed.port
    except ValueError:
        raise PublicFetchError(
            BAD_URL, "The URL is not valid.", url=url, reason="invalid"
        ) from None
    scheme = parsed.scheme.lower()
    if scheme not in {"http", "https"} or not host:
        raise PublicFetchError(
            BAD_URL, "The URL needs http or https and a host.", url=url, reason="scheme"
        )
    if parsed.username or parsed.password:
        raise PublicFetchError(
            BAD_URL, "The URL contains a user name or password.", url=url, reason="credentials"
        )
    if explicit == 0:
        raise PublicFetchError(BAD_URL, "The URL is not valid.", url=url, reason="invalid")
    port = explicit or (443 if scheme == "https" else 80)
    if ports is not None and port not in ports:
        raise PublicFetchError(
            BAD_URL, f"Port {port} isn't allowed.", url=url, host=host, reason="port"
        )
    path = (parsed.path or "/") + (f"?{parsed.query}" if parsed.query else "")
    return Target(scheme, host, port, path)


def public_address(
    host: str, port: int, resolver: Resolver | None = None, *, allowlist: Iterable[str] = ()
) -> str:
    """One address to connect to, after checking every address the host resolves to.

    ``network_policy.checked_address`` does the lookup and the check, the same rule the
    workflow HTTP step uses: every address must be public unless ``allowlist``
    (network-allowlist entries: host names, ``*.domain`` patterns, addresses or networks)
    admits the host or that address. ``resolver`` is ``socket.getaddrinfo`` or a stand-in.
    """
    resolve = resolver or socket.getaddrinfo

    def addresses(name: str, number: int | None) -> list[str]:
        records = resolve(name, number, type=socket.SOCK_STREAM)
        return [str(record[4][0]) for record in records if record[4]]

    try:
        return checked_address(host, port, addresses, allowlist)
    except AddressRefused as refused:
        if not refused.address:
            raise PublicFetchError(NOT_FOUND, f"{host} could not be found.", host=host) from None
        raise PublicFetchError(
            PRIVATE_ADDRESS,
            f"{host} resolves to the private or loopback address {refused.address}.",
            host=host,
            address=refused.address,
        ) from None


def content_type(value: str) -> tuple[str, str | None]:
    """The lower-case MIME type of a Content-Type header and its charset, if any."""
    parts = [part.strip() for part in value.split(";")]
    mime = parts[0].lower()
    charset = None
    for part in parts[1:]:
        key, _, raw = part.partition("=")
        if key.strip().lower() == "charset" and raw.strip():
            charset = raw.strip().strip("\"'")
    return mime, charset


_META_CHARSET = re.compile(rb"<meta[^>]+charset=[\"']?([\w-]+)", re.IGNORECASE)


def decode_text(body: bytes, charset: str | None = None) -> str:
    """Text from a body: the header's charset, then a UTF-8 byte order mark, then a
    ``<meta>`` charset, then UTF-8. Names Python doesn't know are skipped."""
    candidates: list[str] = []
    if charset:
        candidates.append(charset)
    if body.startswith(b"\xef\xbb\xbf"):
        candidates.append("utf-8-sig")
    meta = _META_CHARSET.search(body[:4096])
    if meta:
        candidates.append(meta.group(1).decode("ascii", "ignore"))
    for candidate in candidates:
        try:
            return body.decode(candidate, errors="replace")
        except (LookupError, ValueError):
            continue
    return body.decode("utf-8", errors="replace")


def fetch(
    url: str,
    *,
    headers: dict[str, str],
    limit: int,
    deadline_seconds: float,
    idle_seconds: float,
    max_redirects: int,
    resolver: Resolver | None = None,
    allowlist: Iterable[str] = (),
    ports: Collection[int] | None = None,
    statuses: Collection[int] = SUCCESS_STATUSES,
    check_type: Callable[[str], None] | None = None,
    cancel: threading.Event | None = None,
) -> PublicResponse:
    """GET ``url``, following up to ``max_redirects`` redirects before one deadline.

    Each socket read waits at most ``idle_seconds`` and none runs past
    ``deadline_seconds`` from the start. ``check_type`` sees the response's MIME type
    (empty when the site sent none) before the body is read, and can raise to refuse it.
    The body holds at most ``limit`` bytes; ``truncated`` says the site had more.
    """
    entries = tuple(str(entry) for entry in allowlist)
    deadline = time.monotonic() + deadline_seconds
    current = url.strip()
    for hop in range(max_redirects + 1):
        if cancel is not None and cancel.is_set():
            raise PublicFetchError(CANCELLED, "The fetch was cancelled.", url=current)
        target = check_url(current, ports=ports)
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise PublicFetchError(
                TIMEOUT, "The site took too long to answer.", url=current, host=target.host
            ) from TimeoutError("The site took too long to answer")
        address = public_address(target.host, target.port, resolver, allowlist=entries)
        sock: socket.socket | None = None
        connection: http.client.HTTPConnection | None = None
        try:
            # The connection gets a socket pinned to the checked address and never
            # resolves the host itself; its class only sets the Host header's default port.
            connection_class = (
                http.client.HTTPSConnection
                if target.scheme == "https"
                else http.client.HTTPConnection
            )
            connection = connection_class(target.host, port=target.port, timeout=idle_seconds)
            # getresponse() reads the status line and headers a socket read at a time; each
            # of those reads, like the body's, waits only for the time left.
            connection.response_class = response_before(deadline, idle_seconds)
            sock = socket.create_connection(
                (address, target.port), timeout=min(idle_seconds, remaining)
            )
            if target.scheme == "https":
                sock = ssl.create_default_context().wrap_socket(sock, server_hostname=target.host)
            connection.sock = sock
            connection.request("GET", target.path, headers=headers)
            response = connection.getresponse()
            if response.status in REDIRECT_STATUSES:
                location = (response.getheader("Location") or "").strip()
                if not location:
                    raise PublicFetchError(
                        NO_LOCATION,
                        f"The site answered HTTP {response.status} without a Location.",
                        url=current,
                        host=target.host,
                        status=response.status,
                    )
                if hop == max_redirects:
                    raise PublicFetchError(
                        TOO_MANY_REDIRECTS,
                        f"The page redirected more than {max_redirects} times.",
                        url=current,
                        host=target.host,
                    )
                current = urljoin(current, location)
                continue
            if response.status not in statuses:
                raise PublicFetchError(
                    HTTP_STATUS,
                    f"The site answered HTTP {response.status}.",
                    url=current,
                    host=target.host,
                    status=response.status,
                )
            mime, charset = content_type(response.getheader("Content-Type") or "")
            if check_type is not None:
                check_type(mime)
            # http.client closes its socket object after a Connection: close response, and
            # the response keeps reading through its own file, each read limited to the
            # time left. The deadline is also checked between chunks.
            live_sock = None if response.will_close else sock
            raw = read_before(response, limit + 1, deadline, live_sock)
            return PublicResponse(
                current,
                response.status,
                mime,
                charset,
                response.msg,
                raw[:limit],
                len(raw) > limit,
            )
        except TimeoutError as exc:
            raise PublicFetchError(
                TIMEOUT, "The site took too long to answer.", url=current, host=target.host
            ) from exc
        except ssl.SSLError as exc:
            raise PublicFetchError(
                TLS,
                f"The secure connection to {target.host} failed.",
                url=current,
                host=target.host,
                detail=str(exc.reason or "TLS error"),
            ) from exc
        except (OSError, http.client.HTTPException, UnicodeError) as exc:
            raise PublicFetchError(
                UNREACHABLE,
                f"{target.host} did not answer.",
                url=current,
                host=target.host,
                detail=type(exc).__name__,
            ) from exc
        finally:
            # Closing the connection closes the socket it was given; a socket that never
            # reached it (a failed TLS handshake) is closed here.
            if connection is not None:
                connection.close()
            if sock is not None:
                sock.close()
    raise AssertionError("unreachable")  # pragma: no cover
