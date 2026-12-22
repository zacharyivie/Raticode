from __future__ import annotations

import datetime
import http.client
import http.server
import io
import socket
import ssl
import threading
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from gofer.core import http as http_module
from gofer.core import network_policy
from gofer.core.http import HttpRequest, UrllibHttpClient, append_query_params
from gofer.core.network_policy import (
    NetworkPolicyViolation,
    resolve_http_request_target,
    validate_http_request_url,
)


def _install_recording_connection(
    monkeypatch: pytest.MonkeyPatch,
    *,
    status: int,
    headers: list[tuple[str, str]],
    body: bytes,
) -> dict[str, Any]:
    calls: dict[str, Any] = {}

    class RecordingConnection:
        def __init__(self, host: str, port: int, timeout: float) -> None:
            calls.update({"host": host, "port": port, "timeout": timeout})

        def set_policy_target(self, host: str, port: int) -> None:
            calls.update({"connect_host": host, "connect_port": port})

        def request(
            self,
            method: str,
            path: str,
            *,
            body: bytes | None,
            headers: dict[str, str],
        ) -> None:
            calls.update({"method": method, "path": path, "body": body, "headers": headers})

        def getresponse(self) -> SimpleNamespace:
            return SimpleNamespace(
                status=status,
                headers=SimpleNamespace(items=lambda: headers),
                length=None,
                read1=io.BytesIO(body).read1,
            )

        def close(self) -> None:
            calls["closed"] = True

    monkeypatch.setattr(http_module, "_PolicyHttpConnection", RecordingConnection)
    return calls


def test_append_query_params_returns_original_url_for_empty_params() -> None:
    url = "https://example.test/search?existing=1#results"

    assert append_query_params(url, {}) == url


@pytest.mark.parametrize("authority", ["alice:private-password@", "alice:private-password@:443"])
def test_network_policy_redacts_credentials_when_url_host_is_missing(authority: str) -> None:
    with pytest.raises(NetworkPolicyViolation, match="missing URL host") as caught:
        validate_http_request_url(
            f"https://{authority}/resource?token=private-query#private-fragment"
        )
    assert "alice" not in str(caught.value)
    assert "private-" not in str(caught.value)
    assert "<missing-host>" in caught.value.url


@pytest.mark.parametrize(
    "url",
    [
        "https://alice:private-password@example.test:private-port/resource?token=private-query",
        "https://alice:private-password@[private-address]/resource?token=private-query",
        "https://alice:private-password@example.test:99999/resource?token=private-query",
    ],
)
@pytest.mark.parametrize("operation", ["validate", "resolve", "send", "query"])
def test_malformed_http_authorities_never_expose_credentials(url: str, operation: str) -> None:
    with pytest.raises(NetworkPolicyViolation, match="invalid URL authority") as caught:
        if operation == "validate":
            validate_http_request_url(url)
        elif operation == "resolve":
            resolve_http_request_target(url)
        elif operation == "send":
            UrllibHttpClient()._send_sync(HttpRequest(method="GET", url=url))
        else:
            append_query_params(url, {"mode": "test"})
    assert "private-" not in str(caught.value)
    assert "alice" not in str(caught.value)


@pytest.mark.parametrize("host", ["127.0.0.1", "[::1]"])
def test_network_policy_errors_hide_credentials_in_url_paths(host: str) -> None:
    with pytest.raises(NetworkPolicyViolation) as caught:
        validate_http_request_url(
            f"http://alice:private-password@{host}/services/private-path?token=private-query"
        )
    assert caught.value.url == f"http://{host}/"
    assert "private-" not in str(caught.value)
    assert "alice" not in str(caught.value)


def test_append_query_params_preserves_existing_repeated_and_blank_values() -> None:
    url = "https://example.test/search?tag=one&empty=&tag=two"

    assert (
        append_query_params(url, {"tag": "three", "q": ""})
        == "https://example.test/search?tag=one&empty=&tag=two&tag=three&q="
    )


def test_append_query_params_encodes_spaces_special_characters_and_keeps_fragment() -> None:
    url = "https://example.test/search?existing=value#section"

    assert (
        append_query_params(url, {"phrase": "hello world", "symbols": "a/b?&="})
        == "https://example.test/search?existing=value&phrase=hello+world&symbols=a%2Fb%3F%26%3D#section"
    )


def test_urllib_http_client_sends_request_and_maps_success_response(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = _install_recording_connection(
        monkeypatch,
        status=201,
        headers=[("Content-Type", "application/json"), ("X-Gofer-Test", "success")],
        body=b'{"ok": true}',
    )

    response = UrllibHttpClient()._send_sync(
        HttpRequest(
            method="post",
            url="http://127.0.0.1:8080/ok?x=1",
            headers={"X-Request": "gofer"},
            body=b"payload",
            timeout_seconds=3.5,
            network_allowlist=["127.0.0.1"],
        )
    )

    assert response.status == 201
    assert response.headers["content-type"] == "application/json"
    assert response.headers["x-gofer-test"] == "success"
    assert response.body == b'{"ok": true}'
    assert calls == {
        "host": "127.0.0.1",
        "port": 8080,
        "timeout": 3.5,
        "connect_host": "127.0.0.1",
        "connect_port": 8080,
        "method": "POST",
        "path": "/ok?x=1",
        "body": b"payload",
        "headers": {"X-Request": "gofer"},
        "closed": True,
    }


def test_urllib_http_client_looks_up_the_host_once_per_request(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = _install_recording_connection(monkeypatch, status=200, headers=[], body=b"ok")
    lookups: list[tuple[str, int | None]] = []

    def counting_resolver(host: str, port: int | None) -> list[str]:
        lookups.append((host, port))
        # A rebinding server would answer loopback the second time.
        return ["93.184.216.34"] if len(lookups) == 1 else ["127.0.0.1"]

    monkeypatch.setattr(network_policy, "resolve_host_addresses", counting_resolver)

    response = UrllibHttpClient()._send_sync(HttpRequest(method="GET", url="http://api.example/"))

    assert response.status == 200
    assert lookups == [("api.example", 80)]
    assert (calls["host"], calls["connect_host"], calls["connect_port"]) == (
        "api.example",
        "93.184.216.34",
        80,
    )


@pytest.mark.parametrize("address", ["239.255.255.250", "ff02::1"])
def test_urllib_http_client_refuses_a_host_that_resolves_to_multicast(
    monkeypatch: pytest.MonkeyPatch, address: str
) -> None:
    calls = _install_recording_connection(monkeypatch, status=200, headers=[], body=b"")
    monkeypatch.setattr(network_policy, "resolve_host_addresses", lambda _host, _port: [address])

    with pytest.raises(NetworkPolicyViolation, match="blocked private or local address"):
        UrllibHttpClient()._send_sync(HttpRequest(method="GET", url="http://ssdp.example/"))
    assert calls == {}


def test_urllib_http_client_maps_non_2xx_response_without_raising(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install_recording_connection(
        monkeypatch,
        status=418,
        headers=[("X-Error", "teapot")],
        body=b"request failed",
    )

    response = UrllibHttpClient()._send_sync(
        HttpRequest(
            method="POST",
            url="http://127.0.0.1:8080/error",
            body=b"bad request",
            network_allowlist=["127.0.0.1"],
        )
    )

    assert response.status == 418
    assert response.headers["x-error"] == "teapot"
    assert response.body == b"request failed"


def test_urllib_http_client_passes_timeout_to_http_connection(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = _install_recording_connection(
        monkeypatch,
        status=204,
        headers=[("X-Test", "ok")],
        body=b"",
    )

    response = UrllibHttpClient()._send_sync(
        HttpRequest(
            method="patch",
            url="http://127.0.0.1:8080/path?x=1",
            headers={"X-Request": "gofer"},
            body=b"body",
            timeout_seconds=1.25,
            network_allowlist=["127.0.0.1"],
        )
    )

    assert response.status == 204
    assert calls == {
        "host": "127.0.0.1",
        "port": 8080,
        "timeout": 1.25,
        "connect_host": "127.0.0.1",
        "connect_port": 8080,
        "method": "PATCH",
        "path": "/path?x=1",
        "body": b"body",
        "headers": {"X-Request": "gofer"},
        "closed": True,
    }


def test_urllib_http_client_propagates_lower_level_network_errors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def raise_network_error(
        _address: tuple[str, int],
        _timeout: float | object = socket._GLOBAL_DEFAULT_TIMEOUT,
        _source_address: tuple[str, int] | None = None,
    ) -> socket.socket:
        raise OSError("connection refused")

    monkeypatch.setattr(http_module.socket, "create_connection", raise_network_error)

    with pytest.raises(OSError, match="connection refused"):
        UrllibHttpClient()._send_sync(
            HttpRequest(
                method="GET",
                url="http://127.0.0.1:9/status",
                network_allowlist=["127.0.0.1"],
            )
        )


@pytest.mark.parametrize(
    "http_request,error_type,message",
    [
        (
            HttpRequest("GET", "https://1.1.1.1/", {"Authorization": "Bearer private-token\rBAD"}),
            ValueError,
            "Invalid HTTP request method, headers or encoding",
        ),
        (
            HttpRequest("GET", "https://1.1.1.1/", {"private-header\n": "private-token"}),
            ValueError,
            "Invalid HTTP request method, headers or encoding",
        ),
        (
            HttpRequest("GET", "https://1.1.1.1/private-path invalid?token=private-token"),
            http.client.InvalidURL,
            "Invalid HTTP request URL path",
        ),
        (
            HttpRequest("GET\rprivate-method", "https://1.1.1.1/"),
            ValueError,
            "Invalid HTTP request method, headers or encoding",
        ),
        (
            HttpRequest("GET", "https://1.1.1.1/", {"Authorization": "Bearer private-token\u2603"}),
            ValueError,
            "Invalid HTTP request method, headers or encoding",
        ),
    ],
)
def test_invalid_http_requests_never_expose_credentials(
    monkeypatch: pytest.MonkeyPatch,
    http_request: HttpRequest,
    error_type: type[Exception],
    message: str,
) -> None:
    def unexpected_connection(*args: Any, **kwargs: Any) -> None:
        pytest.fail("Invalid request must be rejected before connecting")

    monkeypatch.setattr(http_module.socket, "create_connection", unexpected_connection)
    with pytest.raises(error_type, match=message) as caught:
        UrllibHttpClient()._send_sync(http_request)
    assert "private-" not in str(caught.value)
    assert caught.value.__suppress_context__


def _send_wire_response(
    monkeypatch: pytest.MonkeyPatch, wire: bytes, *, method: str = "GET"
) -> http_module.HttpResponse:
    # Exercise the real parser and read1 EOF semantics without a network service.
    response = http.client.HTTPResponse(
        SimpleNamespace(makefile=lambda _mode: io.BytesIO(wire)), method=method
    )
    response.begin()
    _install_recording_connection(monkeypatch, status=200, headers=[], body=b"")
    monkeypatch.setattr(http_module._PolicyHttpConnection, "getresponse", lambda self: response)
    return UrllibHttpClient()._send_sync(
        HttpRequest(method, "http://127.0.0.1/", network_allowlist=["127.0.0.1"])
    )


def test_http_client_keeps_repeated_response_headers_by_lowercase_name(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    response = _send_wire_response(
        monkeypatch,
        b"HTTP/1.1 200 OK\r\nSet-Cookie: a=1\r\nset-cookie: b=2\r\nVia: one\r\n"
        b"VIA: two\r\nContent-Length: 0\r\n\r\n",
    )

    assert response.headers == {
        "set-cookie": "a=1\nb=2",
        "via": "one, two",
        "content-length": "0",
    }


def test_http_client_rejects_truncated_content_length(monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(http.client.IncompleteRead):
        _send_wire_response(monkeypatch, b"HTTP/1.1 200 OK\r\nContent-Length: 10\r\n\r\nshort")


@pytest.mark.parametrize("method,status", [("HEAD", 200), ("GET", 304)])
def test_http_client_accepts_large_metadata_length_without_body(
    monkeypatch: pytest.MonkeyPatch, method: str, status: int
) -> None:
    response = _send_wire_response(
        monkeypatch,
        f"HTTP/1.1 {status} OK\r\nContent-Length: 99999999\r\n\r\n".encode(),
        method=method,
    )
    assert response.status == status
    assert response.body == b""


@pytest.mark.parametrize(
    "headers,body,expected",
    [
        (b"Content-Length: 5\r\n", b"whole", b"whole"),
        (b"", b"until EOF", b"until EOF"),
        (b"Transfer-Encoding: chunked\r\n", b"5\r\nwhole\r\n0\r\n\r\n", b"whole"),
    ],
)
def test_http_client_preserves_complete_response_framing(
    monkeypatch: pytest.MonkeyPatch, headers: bytes, body: bytes, expected: bytes
) -> None:
    response = _send_wire_response(monkeypatch, b"HTTP/1.1 200 OK\r\n" + headers + b"\r\n" + body)
    assert response.body == expected


@pytest.mark.parametrize(
    "headers,body",
    [
        (b"Content-Length: 9\r\n", b"123456789"),
        (b"", b"123456789"),
        (b"Transfer-Encoding: chunked\r\n", b"9\r\n123456789\r\n0\r\n\r\n"),
    ],
)
def test_http_client_enforces_body_limit_for_each_framing_mode(
    monkeypatch: pytest.MonkeyPatch, headers: bytes, body: bytes
) -> None:
    monkeypatch.setattr(http_module, "HTTP_RESPONSE_MAX_BYTES", 8)
    with pytest.raises(ValueError, match="response limit"):
        _send_wire_response(monkeypatch, b"HTTP/1.1 200 OK\r\n" + headers + b"\r\n" + body)


def test_http_client_rejects_truncated_chunked_response(monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(http.client.IncompleteRead):
        _send_wire_response(
            monkeypatch, b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n5\r\nshort\r\n"
        )


@pytest.mark.parametrize("host", ["100.64.0.1", "100.127.255.254", "[::ffff:100.64.0.1]"])
def test_network_policy_blocks_shared_address_space(host: str) -> None:
    with pytest.raises(NetworkPolicyViolation):
        resolve_http_request_target(f"http://{host}/")


def test_network_policy_blocks_dns_resolving_to_shared_address_space() -> None:
    with pytest.raises(NetworkPolicyViolation):
        resolve_http_request_target(
            "http://internal.example.test/", resolver=lambda _host, _port: ["100.64.0.1"]
        )


def test_network_policy_allows_explicitly_approved_shared_address() -> None:
    target = resolve_http_request_target("http://100.64.0.1/", allowlist=["100.64.0.0/10"])
    assert target.allowed_by == "100.64.0.0/10"


@pytest.mark.parametrize("host", ["100.63.255.254", "100.128.0.1"])
def test_network_policy_preserves_public_neighbors_of_shared_range(host: str) -> None:
    assert resolve_http_request_target(f"http://{host}/").connect_host == host


TLS_TEST_HOST = "tls-test.example"


def _test_certificate(
    subject: str,
    key: ec.EllipticCurvePrivateKey,
    issuer: str,
    issuer_key: ec.EllipticCurvePrivateKey,
    *,
    ca: bool,
) -> x509.Certificate:
    now = datetime.datetime.now(datetime.UTC)
    builder = (
        x509.CertificateBuilder()
        .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, subject)]))
        .issuer_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, issuer)]))
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(minutes=5))
        .not_valid_after(now + datetime.timedelta(hours=1))
        .add_extension(x509.BasicConstraints(ca=ca, path_length=None), critical=True)
    )
    if ca:
        builder = builder.add_extension(
            x509.KeyUsage(
                digital_signature=True,
                content_commitment=False,
                key_encipherment=False,
                data_encipherment=False,
                key_agreement=False,
                key_cert_sign=True,
                crl_sign=True,
                encipher_only=False,
                decipher_only=False,
            ),
            critical=True,
        ).add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
    else:
        builder = builder.add_extension(
            x509.SubjectAlternativeName([x509.DNSName(subject)]), critical=False
        ).add_extension(
            x509.AuthorityKeyIdentifier.from_issuer_public_key(issuer_key.public_key()),
            critical=False,
        )
    return builder.sign(issuer_key, hashes.SHA256())


class _TlsTestServer:
    def __init__(self, server: http.server.HTTPServer, host_headers: list[str | None]) -> None:
        self.server = server
        self.host_headers = host_headers

    @property
    def port(self) -> int:
        return int(self.server.server_address[1])


@pytest.fixture
def tls_server(
    request: pytest.FixtureRequest, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[_TlsTestServer]:
    """An HTTPS server on 127.0.0.1 whose certificate names request.param, signed by a
    test CA that the default HTTPS context trusts for this test only."""
    certificate_host: str = request.param
    ca_key = ec.generate_private_key(ec.SECP256R1())
    ca_cert = _test_certificate("Raticode test CA", ca_key, "Raticode test CA", ca_key, ca=True)
    server_key = ec.generate_private_key(ec.SECP256R1())
    server_cert = _test_certificate(
        certificate_host, server_key, "Raticode test CA", ca_key, ca=False
    )
    cert_file = tmp_path / "server.pem"
    key_file = tmp_path / "server.key"
    cert_file.write_bytes(server_cert.public_bytes(serialization.Encoding.PEM))
    key_file.write_bytes(
        server_key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    ca_pem = ca_cert.public_bytes(serialization.Encoding.PEM).decode()
    default_https_context = ssl._create_default_https_context

    def trusting_test_ca() -> ssl.SSLContext:
        context = default_https_context()
        context.load_verify_locations(cadata=ca_pem)
        return context

    monkeypatch.setattr(ssl, "_create_default_https_context", trusting_test_ca)

    host_headers: list[str | None] = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            host_headers.append(self.headers.get("Host"))
            body = b"secure ok"
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format: str, *args: Any) -> None:
            pass

    server_context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server_context.load_cert_chain(cert_file, key_file)
    server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    # A failed handshake raises from accept(), which the server drops quietly.
    server.socket = server_context.wrap_socket(server.socket, server_side=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield _TlsTestServer(server, host_headers)
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def _resolve_tls_test_host(
    monkeypatch: pytest.MonkeyPatch,
) -> list[tuple[str, int | None]]:
    lookups: list[tuple[str, int | None]] = []

    def resolver(host: str, port: int | None) -> list[str]:
        lookups.append((host, port))
        return ["127.0.0.1"] if host == TLS_TEST_HOST else []

    monkeypatch.setattr(network_policy, "resolve_host_addresses", resolver)
    return lookups


@pytest.mark.parametrize("tls_server", [TLS_TEST_HOST], indirect=True)
def test_https_request_verifies_the_certificate_for_the_requested_host(
    tls_server: _TlsTestServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    lookups = _resolve_tls_test_host(monkeypatch)

    response = UrllibHttpClient()._send_sync(
        HttpRequest(
            "GET",
            f"https://{TLS_TEST_HOST}:{tls_server.port}/status",
            timeout_seconds=10,
            network_allowlist=[TLS_TEST_HOST],
        )
    )

    assert response.status == 200
    assert response.body == b"secure ok"
    assert tls_server.host_headers == [f"{TLS_TEST_HOST}:{tls_server.port}"]
    assert lookups == [(TLS_TEST_HOST, tls_server.port)]


@pytest.mark.parametrize("tls_server", ["other-host.example"], indirect=True)
def test_https_certificate_for_another_host_says_the_certificate_failed(
    tls_server: _TlsTestServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    lookups = _resolve_tls_test_host(monkeypatch)

    with pytest.raises(ssl.SSLCertVerificationError) as caught:
        UrllibHttpClient()._send_sync(
            HttpRequest(
                "GET",
                f"https://{TLS_TEST_HOST}:{tls_server.port}/private-path?token=private-query",
                headers={"Authorization": "Bearer private-token"},
                timeout_seconds=10,
                network_allowlist=[TLS_TEST_HOST],
            )
        )

    message = str(caught.value)
    assert message.startswith("The server's HTTPS certificate couldn't be verified")
    assert "Invalid HTTP request method, headers or encoding" not in message
    assert "private-" not in message
    assert caught.value.__suppress_context__
    assert tls_server.host_headers == []
    assert lookups == [(TLS_TEST_HOST, tls_server.port)]


def test_https_to_a_plain_http_server_says_the_connection_failed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _resolve_tls_test_host(monkeypatch)
    listener = socket.create_server(("127.0.0.1", 0))

    def answer_in_plain_text() -> None:
        connection, _address = listener.accept()
        with connection:
            connection.recv(4096)
            connection.sendall(b"HTTP/1.1 400 Bad Request\r\nContent-Length: 0\r\n\r\n")

    thread = threading.Thread(target=answer_in_plain_text, daemon=True)
    thread.start()
    try:
        with pytest.raises(ssl.SSLError) as caught:
            UrllibHttpClient()._send_sync(
                HttpRequest(
                    "GET",
                    f"https://{TLS_TEST_HOST}:{listener.getsockname()[1]}/private-path",
                    headers={"Authorization": "Bearer private-token"},
                    timeout_seconds=10,
                    network_allowlist=[TLS_TEST_HOST],
                )
            )
    finally:
        thread.join(timeout=5)
        listener.close()

    message = str(caught.value)
    assert message.startswith("The HTTPS connection to the server failed")
    assert not isinstance(caught.value, ssl.SSLCertVerificationError)
    assert "private-" not in message
