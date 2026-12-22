from __future__ import annotations

import http.client
import io
import json
import select
import socket
import threading
import time
from http.server import ThreadingHTTPServer
from typing import Any
from urllib.parse import urlsplit

import pytest

from gofer.ui import tool_server as tool_server_module
from gofer.ui.tool_server import MAX_REQUEST_BYTES, ToolServer


@pytest.fixture
def tool_server() -> Any:
    server = ToolServer()
    yield server
    server.close()


def request(
    url: str, body: Any, headers: dict[str, str] | None = None, *, method: str = "POST"
) -> tuple[int, Any]:
    """Send one request; a body of None sends no body at all."""
    endpoint = urlsplit(url)
    # A deadline, not a wait: a tool call such as save_report writes the store twice, and
    # under a full parallel run 2 s timed out on clean dev too (2026-12-04). The tests of
    # the server's own timeouts open their own connections below.
    connection = http.client.HTTPConnection(endpoint.hostname, endpoint.port, timeout=30)
    try:
        sent = None if body is None else json.dumps(body)
        connection.request(method, endpoint.path, sent, headers or {})
        response = connection.getresponse()
        data = response.read()
        return response.status, json.loads(data) if data else None
    finally:
        connection.close()


def raw_request(url: str, header_lines: list[str], body: bytes = b"", path: str = "") -> int:
    """Send bytes http.client won't: repeated or missing lengths, chunked bodies, odd paths.

    Headers and body go out in one write, so the server never closes with unread
    bytes and resets the reply.
    """
    endpoint = urlsplit(url)
    head = f"POST {path or endpoint.path} HTTP/1.1\r\nHost: {endpoint.netloc}\r\n"
    head += "".join(f"{line}\r\n" for line in header_lines) + "\r\n"
    with socket.create_connection((str(endpoint.hostname), int(endpoint.port)), timeout=2) as s:
        s.sendall(head.encode() + body)
        reply = b""
        while b"\r\n" not in reply and (chunk := s.recv(4096)):
            reply += chunk
    return int(reply.split(b" ")[1])


@pytest.fixture
def memory_tool_server(monkeypatch: pytest.MonkeyPatch) -> Any:
    """Run the HTTP parser and handler without opening an OS socket."""

    def initialize(server: Any, address: Any, handler: Any) -> None:
        server.server_address = address
        server.server_port = 12345
        server.RequestHandlerClass = handler

    monkeypatch.setattr(ThreadingHTTPServer, "__init__", initialize)
    for method in ("serve_forever", "shutdown", "server_close"):
        monkeypatch.setattr(ThreadingHTTPServer, method, lambda *_args, **_kw: None)
    server = ToolServer()
    yield server
    server.close()


def memory_request(server: ToolServer, url: str, body: bytes) -> tuple[int, Any]:
    endpoint = urlsplit(url)

    class Connection:
        def __init__(self) -> None:
            self.output = bytearray()

        def settimeout(self, _timeout: float) -> None:
            pass

        def makefile(self, _mode: str, _buffering: int) -> io.BytesIO:
            return io.BytesIO(
                f"POST {endpoint.path} HTTP/1.1\r\nHost: {endpoint.netloc}\r\n"
                f"Content-Length: {len(body)}\r\n\r\n".encode()
                + body
            )

        def sendall(self, data: bytes) -> None:
            self.output.extend(data)

    connection = Connection()
    server._server.RequestHandlerClass(connection, ("127.0.0.1", 12346), server._server)
    headers, raw = bytes(connection.output).split(b"\r\n\r\n", 1)
    return int(headers.split(b" ")[1]), json.loads(raw) if raw else None


def test_turn_mcp_lifecycle_and_scoped_tool_calls(tool_server: ToolServer) -> None:
    calls: list[tuple[str, dict[str, Any]]] = []

    def call(name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        calls.append((name, arguments))
        return {"messages": [{"text": "Ready for review"}]}

    definitions = [{"name": "read_board", "inputSchema": {"type": "object"}}]
    url = tool_server.register(call, definitions, "You are the reviewer.")
    status, result = request(url, {"jsonrpc": "2.0", "id": 1, "method": "initialize"})
    assert status == 200
    assert result["result"]["instructions"] == "You are the reviewer."
    assert result["result"]["capabilities"] == {"tools": {}}
    assert request(url, {"jsonrpc": "2.0", "method": "notifications/initialized"}) == (202, None)
    _, result = request(url, {"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
    assert result["result"]["tools"] == definitions
    _, result = request(
        url,
        {
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {"name": "read_board", "arguments": {}},
        },
    )
    assert (
        json.loads(result["result"]["content"][0]["text"])["messages"][0]["text"]
        == "Ready for review"
    )
    assert calls == [("read_board", {})]
    tool_server.revoke(url)
    assert request(url, {"jsonrpc": "2.0", "id": 4, "method": "tools/list"}) == (401, None)


def test_turn_capability_is_not_interchangeable(tool_server: ToolServer) -> None:
    tools = [{"name": "identity", "inputSchema": {"type": "object"}}]
    a = tool_server.register(lambda _name, _args: "a", tools)
    b = tool_server.register(lambda _name, _args: "b", tools)
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "identity"}}
    assert json.loads(request(a, body)[1]["result"]["content"][0]["text"]) == "a"
    assert json.loads(request(b, body)[1]["result"]["content"][0]["text"]) == "b"
    tool_server.revoke(a)
    assert request(a, body)[0] == 401
    assert request(b, body)[0] == 200


def test_bearer_header_authorizes_the_tokenless_url(tool_server: ToolServer) -> None:
    tools = [{"name": "identity", "inputSchema": {"type": "object"}}]
    url = tool_server.register(lambda _name, _args: "granted", tools)
    other = tool_server.register(lambda _name, _args: "other", tools)
    base, token = url.rsplit("/", 1)
    base += "/"
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "identity"}}

    status, result = request(base, body, {"Authorization": f"Bearer {token}"})
    assert status == 200
    assert json.loads(result["result"]["content"][0]["text"]) == "granted"
    # The scheme name is case-insensitive.
    assert request(base, body, {"Authorization": f"bearer {token}"})[0] == 200

    for header in (
        {},
        {"Authorization": "Bearer wrong-token"},
        {"Authorization": f"Bearer {token[:-1]}"},
        {"Authorization": f"Basic {token}"},
        {"Authorization": "Bearer "},
        {"Authorization": f"Bearer {token} extra"},
    ):
        assert request(base, body, header) == (401, None), header
    # One token source per request: a path token plus any header is refused, even
    # when both name live grants.
    other_token = other.rsplit("/", 1)[1]
    assert request(url, body, {"Authorization": f"Bearer {other_token}"}) == (401, None)
    assert request(url, body, {"Authorization": f"Bearer {token}"}) == (401, None)
    # Claude Code's path-token URL keeps working.
    assert request(url, body)[0] == 200

    tool_server.revoke(url)
    assert request(base, body, {"Authorization": f"Bearer {token}"}) == (401, None)
    assert request(other, body)[0] == 200


def test_tools_reject_browser_origin_and_unknown_tools(tool_server: ToolServer) -> None:
    url = tool_server.register(lambda _name, _args: pytest.fail("must not be called"), [])
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "anything"}}
    assert request(url, body, {"Origin": "https://example.com"})[0] == 403
    assert request(url, body, {"Host": "evil.example"})[0] == 403
    assert request(url, body)[1]["error"]["code"] == -32602
    assert request(url, [], {})[0] == 400
    assert request(url, body, {"Content-Length": str(MAX_REQUEST_BYTES + 1)})[0] == 413


def test_tools_refuse_other_methods_and_unframed_bodies(tool_server: ToolServer) -> None:
    url = tool_server.register(lambda _name, _args: pytest.fail("must not be called"), [])
    for method in ("GET", "DELETE"):
        assert request(url, None, method=method) == (405, None), method
    # The body must be framed by exactly one Content-Length.
    chunked = ["Transfer-Encoding: chunked"]
    assert raw_request(url, chunked, b"2\r\n{}\r\n0\r\n\r\n") == 400
    assert raw_request(url, ["Content-Length: 2", "Content-Length: 2"], b"{}") == 411
    assert raw_request(url, []) == 411
    assert request(url, None, {"Content-Length": "-1"}) == (413, None)
    # The grant is still usable after every refusal.
    assert request(url, {"jsonrpc": "2.0", "id": 1, "method": "ping"})[0] == 200


def test_unknown_mcp_method_is_method_not_found(tool_server: ToolServer) -> None:
    url = tool_server.register(lambda _name, _args: pytest.fail("must not be called"), [])
    status, reply = request(url, {"jsonrpc": "2.0", "id": 7, "method": "resources/list"})
    assert status == 200
    assert reply["id"] == 7
    assert reply["error"]["code"] == -32601


def test_non_ascii_token_is_refused_without_breaking_the_server(tool_server: ToolServer) -> None:
    tools = [{"name": "identity", "inputSchema": {"type": "object"}}]
    url = tool_server.register(lambda _name, _args: "granted", tools)
    token = url.rsplit("/", 1)[1]
    # Raw bytes reach the handler as Latin-1 text, so the token is no longer ASCII.
    assert raw_request(url, ["Content-Length: 0"], path=f"/{token[:-1]}é") == 401
    assert (
        raw_request(url, ["Content-Length: 0", f"Authorization: Bearer {token}é"], path="/") == 401
    )
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "identity"}}
    assert request(url, body)[0] == 200


def test_full_callback_slots_refuse_one_more_request(tool_server: ToolServer) -> None:
    callback_slots = 8
    url = tool_server.register(lambda _name, _args: pytest.fail("must not be called"), [])
    endpoint = urlsplit(url)
    address = (str(endpoint.hostname), int(endpoint.port))
    held: list[socket.socket] = []
    try:
        # Each request sends its headers and withholds its body. The first eight take
        # the callback slots and wait for bodies; the rest are refused at once.
        for _ in range(tool_server_module.MAX_CONNECTIONS):
            connection = socket.create_connection(address, timeout=2)
            held.append(connection)
            connection.sendall(
                f"POST {endpoint.path} HTTP/1.1\r\nHost: {endpoint.netloc}\r\n"
                "Content-Length: 10\r\n\r\n".encode()
            )
        refused: list[bytes] = []
        waiting = list(held)
        deadline = time.monotonic() + 3
        while len(refused) < len(held) - callback_slots and time.monotonic() < deadline:
            ready, _, _ = select.select(waiting, [], [], 0.1)
            for connection in ready:
                waiting.remove(connection)
                refused.append(connection.recv(4096))
        assert len(refused) == len(held) - callback_slots
        assert all(reply.startswith(b"HTTP/1.0 503 ") for reply in refused)
        # Wait for a free connection slot, so the next request is read rather than
        # dropped while a refused handler finishes.
        handler_slots = tool_server._server._handler_slots
        assert handler_slots.acquire(timeout=2)
        handler_slots.release()
        assert request(url, {"jsonrpc": "2.0", "id": 1, "method": "ping"}) == (503, None)
    finally:
        for connection in held:
            connection.close()
    # Closing the held requests frees their slots.
    deadline = time.monotonic() + 3
    while request(url, {"jsonrpc": "2.0", "id": 2, "method": "ping"})[0] != 200:
        assert time.monotonic() < deadline
        time.sleep(0.05)


def test_register_refuses_past_the_grant_cap_and_after_close(tool_server: ToolServer) -> None:
    urls = [tool_server.register(lambda _name, _args: None, []) for _ in range(128)]
    with pytest.raises(ValueError, match="^Too many active Raticode tool sessions\\.$"):
        tool_server.register(lambda _name, _args: None, [])
    # Revoking one grant frees its place.
    tool_server.revoke(urls[0])
    tool_server.register(lambda _name, _args: None, [])
    tool_server.close()
    with pytest.raises(ValueError, match="^Raticode tools are closed\\.$"):
        tool_server.register(lambda _name, _args: None, [])


@pytest.mark.parametrize("identifier", ["\ud800", "\udfff", "café 🐀"])
def test_mcp_unicode_ids_remain_recoverable(
    memory_tool_server: ToolServer, identifier: str
) -> None:
    tool_server = memory_tool_server
    url = tool_server.register(lambda _name, _args: "Ready", [{"name": "read"}])
    status, reply = memory_request(
        tool_server,
        url,
        json.dumps({"jsonrpc": "2.0", "id": identifier, "method": "ping"}).encode(),
    )
    assert status == 200
    assert reply == {"jsonrpc": "2.0", "id": identifier, "result": {}}
    status, reply = memory_request(
        tool_server,
        url,
        json.dumps(
            {
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/call",
                "params": {"name": "read"},
            }
        ).encode(),
    )
    assert status == 200
    assert reply["id"] == 2
    assert json.loads(reply["result"]["content"][0]["text"]) == "Ready"


@pytest.mark.parametrize("depth", [65, 2000])
def test_deep_mcp_requests_release_slots_without_dispatch(
    memory_tool_server: ToolServer, depth: int
) -> None:
    server = memory_tool_server
    calls: list[str] = []
    url = server.register(lambda name, _args: calls.append(name), [{"name": "write"}])
    nested = "[" * depth + "0" + "]" * depth
    body = (
        '{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"write",'
        '"arguments":{"nested":' + nested + "}}}"
    ).encode()
    assert memory_request(server, url, body) == (400, None)
    assert not calls
    assert memory_request(server, url, b'{"jsonrpc":"2.0","id":2,"method":"ping"}') == (
        200,
        {"jsonrpc": "2.0", "id": 2, "result": {}},
    )
    for _ in range(8):
        assert server._slots.acquire(blocking=False)
    for _ in range(8):
        server._slots.release()


def test_tool_validation_failure_remains_a_tool_result(tool_server: ToolServer) -> None:
    def denied(_name: str, _args: dict[str, Any]) -> None:
        raise ValueError("Only the owner may accept this.")

    url = tool_server.register(denied, [{"name": "accept"}])
    status, result = request(
        url, {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "accept"}}
    )
    assert status == 200
    assert result["result"]["isError"] is True
    assert result["result"]["content"][0]["text"] == "Only the owner may accept this."


def test_unexpected_failures_name_their_service_without_private_detail(
    tool_server: ToolServer, caplog: pytest.LogCaptureFixture
) -> None:
    def broken(_name: str, _args: dict[str, Any]) -> None:
        raise PermissionError("[Errno 13] Permission denied: '/home/someone/private'")

    default = tool_server.register(broken, [{"name": "accept"}])
    report = tool_server.register(
        broken,
        [{"name": "save_report"}],
        label="Report",
        failure_hint="Ask the user.",
    )
    call = {"jsonrpc": "2.0", "id": 1, "method": "tools/call"}
    with caplog.at_level("ERROR", logger="gofer.ui.tool_server"):
        text = request(report, {**call, "params": {"name": "save_report"}})[1]["result"]
        default_text = request(default, {**call, "params": {"name": "accept"}})[1]["result"]
    assert text["isError"] is True
    message = text["content"][0]["text"]
    # Each grant names its own service and hint in unexpected failures.
    assert message == "Report tool save_report failed (PermissionError). Ask the user."
    assert "/home/someone" not in message
    assert default_text["content"][0]["text"] == (
        "Raticode tool accept failed (PermissionError). " + tool_server_module.TOOL_FAILURE_HINT
    )
    # The local log keeps the cause, but never the capability in the request path.
    assert "/home/someone/private" in caplog.text
    assert report.rsplit("/", 1)[-1] not in caplog.text


@pytest.mark.parametrize("invalidate", ["revoke", "close"])
def test_pending_request_cannot_outlive_its_grant(
    tool_server: ToolServer, monkeypatch: pytest.MonkeyPatch, invalidate: str
) -> None:
    calls: list[str] = []
    url = tool_server.register(lambda name, _args: calls.append(name), [{"name": "write"}])
    authorized = threading.Event()
    original = tool_server._grant

    def observe_grant(path: str) -> Any:
        grant = original(path)
        authorized.set()
        return grant

    monkeypatch.setattr(tool_server, "_grant", observe_grant)
    endpoint = urlsplit(url)
    body = json.dumps(
        {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "write"}}
    ).encode()
    connection = http.client.HTTPConnection(endpoint.hostname, endpoint.port, timeout=2)
    try:
        connection.putrequest("POST", endpoint.path)
        connection.putheader("Content-Length", str(len(body)))
        connection.endheaders()
        assert authorized.wait(timeout=2)
        if invalidate == "revoke":
            tool_server.revoke(url)
        else:
            tool_server.close()
        connection.send(body)
        response = connection.getresponse()
        response.read()
        assert response.status == 401
        assert calls == []
    finally:
        connection.close()


def test_truncated_request_cannot_dispatch_valid_json(tool_server: ToolServer) -> None:
    calls: list[str] = []
    url = tool_server.register(lambda name, _args: calls.append(name), [{"name": "write"}])
    endpoint = urlsplit(url)
    body = json.dumps(
        {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "write"}}
    ).encode()
    connection = http.client.HTTPConnection(endpoint.hostname, endpoint.port, timeout=2)
    try:
        connection.request("POST", endpoint.path, body, {"Content-Length": str(len(body) + 1)})
        assert connection.sock is not None
        connection.sock.shutdown(socket.SHUT_WR)
        response = connection.getresponse()
        response.read()
        assert response.status == 400
        assert calls == []
    finally:
        connection.close()


@pytest.mark.parametrize("phase", ["headers", "body"])
def test_trickled_request_releases_connection_and_callback_slots(
    monkeypatch: pytest.MonkeyPatch, phase: str
) -> None:
    monkeypatch.setattr(tool_server_module, "REQUEST_READ_DEADLINE_SECONDS", 0.2)
    server = ToolServer()
    calls: list[str] = []
    url = server.register(lambda name, _args: calls.append(name), [{"name": "write"}])
    endpoint = urlsplit(url)
    connection = socket.create_connection((str(endpoint.hostname), int(endpoint.port)), timeout=2)
    stop = threading.Event()

    def trickle() -> None:
        while not stop.wait(0.02):
            try:
                connection.sendall(b" ")
            except OSError:
                return

    sender = threading.Thread(target=trickle)
    try:
        prefix = f"POST {endpoint.path} HTTP/1.1\r\nHost: {endpoint.netloc}\r\n"
        if phase == "headers":
            prefix += "X-Slow: "
        else:
            prefix += "Content-Length: 100000\r\n\r\n"
        connection.sendall(prefix.encode())
        sender.start()
        # No inactivity timeout can fire while the sender supplies bytes.
        connection.settimeout(1)
        try:
            while connection.recv(4096):
                pass
        except ConnectionResetError:
            pass
        except TimeoutError:
            pytest.fail("Trickled request outlived its absolute read deadline")
        stop.set()
        sender.join(timeout=2)
        assert calls == []
        # Acquire the complete capacity to prove the stalled reader released it.
        for slots, count in [
            (server._slots, 8),
            (server._server._handler_slots, tool_server_module.MAX_CONNECTIONS),
        ]:
            acquired = 0
            try:
                for _ in range(count):
                    assert slots.acquire(timeout=1)
                    acquired += 1
            finally:
                for _ in range(acquired):
                    slots.release()
        assert request(url, {"jsonrpc": "2.0", "id": 1, "method": "ping"})[0] == 200
    finally:
        stop.set()
        if sender.ident is not None:
            sender.join(timeout=2)
        connection.close()
        server.close()


def test_read_deadline_does_not_interrupt_a_dispatched_tool(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(tool_server_module, "REQUEST_READ_DEADLINE_SECONDS", 0.1)
    server = ToolServer()

    def call(_name: str, _args: dict[str, Any]) -> str:
        time.sleep(0.3)
        return "completed"

    try:
        url = server.register(call, [{"name": "wait"}])
        status, response = request(
            url,
            {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "wait"}},
        )
        assert status == 200
        assert json.loads(response["result"]["content"][0]["text"]) == "completed"
    finally:
        server.close()
