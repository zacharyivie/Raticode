"""Read an HTTP response within an overall deadline.

``HTTPResponse.read(n)`` only bounds each socket read, so a server that sends a byte
just before every timeout can hold a fetch open for hours (CWE-400). This reads in
chunks and gives up once the whole fetch has run past its deadline.

The status line and headers have the same gap: ``getresponse()`` reads them one socket
read at a time, so a server can drip a 64 KiB header line, a hundred header lines or
endless ``100 Continue`` answers. ``response_before`` makes every socket read of the
response, headers included, wait no longer than the time left.
"""

from __future__ import annotations

import http.client
import io
import socket
import time
from typing import Any

CHUNK_BYTES = 64 * 1024


class _ReadBefore(io.RawIOBase):
    """A socket's reads, each waiting at most ``idle`` seconds and never past ``deadline``."""

    def __init__(self, sock: socket.socket, deadline: float, idle: float) -> None:
        super().__init__()
        self._sock = sock
        # Like any response file this holds the socket open until the response closes it,
        # so the connection closing itself after a Connection: close answer is safe.
        self._file = sock.makefile("rb", buffering=0)
        self._deadline = deadline
        self._idle = idle

    def readable(self) -> bool:
        return True

    def fileno(self) -> int:
        return self._file.fileno()

    def readinto(self, buffer: Any) -> int | None:
        remaining = self._deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("The site took too long to answer")
        self._sock.settimeout(min(self._idle, remaining))
        return self._file.readinto(buffer)

    def close(self) -> None:
        if not self.closed:
            self._file.close()
        super().close()


class _SocketBefore:
    """What ``HTTPResponse`` needs of a socket: a file for reading it."""

    def __init__(self, sock: socket.socket, deadline: float, idle: float) -> None:
        self._sock = sock
        self._deadline = deadline
        self._idle = idle

    def makefile(self, _mode: str = "rb") -> io.BufferedReader:
        return io.BufferedReader(_ReadBefore(self._sock, self._deadline, self._idle))


def response_before(deadline: float, idle: float) -> type[http.client.HTTPResponse]:
    """A response class whose status line, headers and body must arrive before ``deadline``.

    Set it as a connection's ``response_class``. Each socket read waits at most ``idle``
    seconds, and a read once ``deadline`` (monotonic) has passed raises TimeoutError, so
    the caller's ``finally: connection.close()`` drops the connection.
    """

    class ResponseBefore(http.client.HTTPResponse):
        def __init__(self, sock: socket.socket, *args: Any, **kwargs: Any) -> None:
            super().__init__(_SocketBefore(sock, deadline, idle), *args, **kwargs)  # type: ignore[arg-type]

    return ResponseBefore


def read_before(
    response: http.client.HTTPResponse,
    limit: int,
    deadline: float,
    sock: socket.socket | None = None,
) -> bytes:
    """Up to ``limit`` bytes of the body, or TimeoutError once ``deadline`` (monotonic) passes."""
    data = bytearray()
    while len(data) < limit:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("The site took too long to send the page")
        # After a Connection: close response's whole body arrives, the response closes
        # its file and with it the socket, so there is nothing left to time.
        if sock is not None and not response.isclosed():
            sock.settimeout(remaining)
        chunk = response.read1(min(CHUNK_BYTES, limit - len(data)))
        if not chunk:
            break
        data += chunk
    return bytes(data)
