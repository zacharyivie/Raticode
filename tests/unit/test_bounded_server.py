from __future__ import annotations

import socket
import socketserver
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler
from typing import Any

import pytest

from gofer.utils.bounded_server import BoundedThreadingHTTPServer


def _sockets_available() -> bool:
    try:
        probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        probe.bind(("127.0.0.1", 0))
    except OSError:
        return False
    probe.close()
    return True


needs_sockets = pytest.mark.skipif(not _sockets_available(), reason="Loopback sockets unavailable")


class _QuietServer(BoundedThreadingHTTPServer):
    daemon_threads = True
    block_on_close = False

    def handle_error(self, request: Any, client_address: Any) -> None:
        # A handler raising is part of the test, not a failure to print.
        return


class _Gate:
    """Counts handler starts, holds handlers until released, and can make them raise."""

    def __init__(self) -> None:
        self.started = 0
        self.lock = threading.Lock()
        self.changed = threading.Condition(self.lock)
        self.release = threading.Event()
        self.raise_error = False

    def wait_for(self, count: int) -> bool:
        with self.changed:
            return self.changed.wait_for(lambda: self.started >= count, timeout=5)


@pytest.fixture
def gated_server() -> Iterator[tuple[_QuietServer, _Gate]]:
    gate = _Gate()

    class Handler(BaseHTTPRequestHandler):
        def handle(self) -> None:
            with gate.changed:
                gate.started += 1
                gate.changed.notify_all()
            gate.release.wait(timeout=5)
            if gate.raise_error:
                raise RuntimeError("handler failed")

    server = _QuietServer(("127.0.0.1", 0), Handler, max_handlers=2)
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05})
    thread.daemon = True
    thread.start()
    try:
        yield server, gate
    finally:
        gate.release.set()
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def _connect(server: _QuietServer) -> socket.socket:
    connection = socket.create_connection(server.server_address[:2], timeout=5)
    connection.settimeout(5)
    return connection


def _all_slots_free(server: _QuietServer, count: int) -> bool:
    taken = 0
    try:
        for _ in range(count):
            if not server._handler_slots.acquire(timeout=5):
                return False
            taken += 1
        return not server._handler_slots.acquire(blocking=False)
    finally:
        for _ in range(taken):
            server._handler_slots.release()


@needs_sockets
def test_a_connection_past_the_cap_is_closed_before_any_handler_runs(gated_server):
    server, gate = gated_server
    first, second = _connect(server), _connect(server)
    try:
        assert gate.wait_for(2)
        third = _connect(server)
        try:
            # The server closes it unread: the client sees end of stream, not a hang.
            assert third.recv(1) == b""
        finally:
            third.close()
        assert gate.started == 2
    finally:
        gate.release.set()
        first.close()
        second.close()


@needs_sockets
def test_a_slot_is_free_again_after_a_handler_raises(gated_server):
    server, gate = gated_server
    gate.raise_error = True
    connections = [_connect(server), _connect(server)]
    try:
        assert gate.wait_for(2)
        gate.release.set()
        for connection in connections:
            assert connection.recv(1) == b""
    finally:
        for connection in connections:
            connection.close()
    assert _all_slots_free(server, 2)
    # The freed slots take new connections: both reach a handler.
    gate.raise_error = False
    again = [_connect(server), _connect(server)]
    try:
        assert gate.wait_for(4)
    finally:
        for connection in again:
            connection.close()


class _FakeRequest:
    def __init__(self) -> None:
        self.timeout: float | None = None
        self.closed = False

    def settimeout(self, value: float) -> None:
        self.timeout = value

    def shutdown(self, _how: int) -> None:
        pass

    def close(self) -> None:
        self.closed = True


def _unbound_server(**options: Any) -> BoundedThreadingHTTPServer:
    """A server object with its slots set but no socket, for calling process_request."""
    server = BoundedThreadingHTTPServer.__new__(BoundedThreadingHTTPServer)
    server._handler_slots = threading.BoundedSemaphore(options["max_handlers"])
    server._request_timeout = options.get("request_timeout")
    return server


def test_a_failed_thread_start_gives_the_slot_back(monkeypatch):
    def fail(*_args: Any, **_kwargs: Any) -> None:
        raise RuntimeError("can't start new thread")

    monkeypatch.setattr(socketserver.ThreadingMixIn, "process_request", fail)
    server = _unbound_server(max_handlers=1, request_timeout=3.0)
    request = _FakeRequest()
    with pytest.raises(RuntimeError):
        server.process_request(request, ("127.0.0.1", 1))
    assert request.timeout == 3.0
    assert server._handler_slots.acquire(blocking=False)


def test_a_full_server_closes_the_request_without_setting_its_timeout():
    server = _unbound_server(max_handlers=1, request_timeout=3.0)
    assert server._handler_slots.acquire(blocking=False)
    request = _FakeRequest()
    server.process_request(request, ("127.0.0.1", 1))
    assert request.closed
    assert request.timeout is None


def test_max_handlers_must_be_positive():
    class Handler(BaseHTTPRequestHandler):
        pass

    with pytest.raises(ValueError):
        BoundedThreadingHTTPServer(("127.0.0.1", 0), Handler, max_handlers=0)
