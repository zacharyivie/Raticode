"""Network policy for outbound HTTP requests, checked with stub resolvers (no DNS)."""

from collections.abc import Callable, Iterable

import pytest

from gofer.core.network_policy import (
    AddressRefused,
    NetworkPolicyViolation,
    checked_address,
    resolve_http_request_target,
    validate_http_request_url,
)


def answers(*addresses: str) -> Callable[[str, int | None], Iterable[str]]:
    """A resolver that answers the same addresses for every lookup."""

    def resolve(host: str, port: int | None) -> Iterable[str]:
        return addresses

    return resolve


def answers_in_turn(*lookups: tuple[str, ...]) -> Callable[[str, int | None], Iterable[str]]:
    """A resolver whose nth lookup answers the nth tuple, like a DNS rebinding server."""
    calls: list[str] = []

    def resolve(host: str, port: int | None) -> Iterable[str]:
        calls.append(host)
        return lookups[min(len(calls), len(lookups)) - 1]

    resolve.calls = calls  # type: ignore[attr-defined]
    return resolve


def no_lookup(host: str, port: int | None) -> Iterable[str]:
    raise AssertionError(f"resolver should not be called for {host!r}")


PUBLIC = "93.184.216.34"


@pytest.mark.parametrize(
    ("url", "host"),
    [
        ("https://metadata.google.internal/computeMetadata/v1/", "metadata.google.internal"),
        ("http://metadata.azure.com/metadata/instance", "metadata.azure.com"),
        ("http://metadata/latest/meta-data/", "metadata"),
        ("http://METADATA.Google.Internal/", "metadata.google.internal"),
        ("http://metadata.google.internal./", "metadata.google.internal"),
        ("http://Metadata.Azure.COM./", "metadata.azure.com"),
        ("http://METADATA./", "metadata"),
    ],
)
def test_metadata_hosts_are_refused_before_any_lookup(url, host):
    with pytest.raises(NetworkPolicyViolation) as caught:
        validate_http_request_url(url, resolver=no_lookup)

    assert caught.value.reason == f"metadata host '{host}' is blocked"


def test_metadata_host_message_names_the_host():
    with pytest.raises(NetworkPolicyViolation) as caught:
        validate_http_request_url("http://metadata.google.internal/", resolver=no_lookup)

    assert "metadata host 'metadata.google.internal' is blocked" in str(caught.value)


@pytest.mark.parametrize(
    ("url", "reason"),
    [
        ("ftp://files.example.com/pub/file.txt", "unsupported URL scheme 'ftp'"),
        ("file:///etc/passwd", "unsupported URL scheme 'file'"),
        ("//example.com/no-scheme", "unsupported URL scheme '<missing>'"),
        ("https:///path-only", "missing URL host"),
        ("http://:8080/", "missing URL host"),
    ],
)
def test_non_http_schemes_and_missing_hosts_are_refused(url, reason):
    with pytest.raises(NetworkPolicyViolation) as caught:
        validate_http_request_url(url, resolver=no_lookup)

    assert caught.value.reason == reason


def test_name_resolving_to_cloud_metadata_address_is_refused():
    with pytest.raises(NetworkPolicyViolation) as caught:
        validate_http_request_url(
            "http://innocent.example.com/", resolver=answers("169.254.169.254")
        )

    assert caught.value.reason == "blocked private or local address '169.254.169.254'"


def test_name_resolving_to_public_and_loopback_is_refused():
    with pytest.raises(NetworkPolicyViolation) as caught:
        validate_http_request_url(
            "https://mixed.example.com/",
            resolver=answers(PUBLIC, "127.0.0.1"),
        )

    assert caught.value.reason == "blocked private or local address '127.0.0.1'"


@pytest.mark.parametrize("address", ["127.0.0.1", "10.1.2.3", "192.168.0.10", "::1", "100.64.0.1"])
def test_literal_private_addresses_are_refused(address):
    host = f"[{address}]" if ":" in address else address
    with pytest.raises(NetworkPolicyViolation):
        validate_http_request_url(f"http://{host}/", resolver=no_lookup)


def test_public_name_connects_to_the_address_it_checked():
    target = resolve_http_request_target("https://example.com/page", resolver=answers(PUBLIC))

    assert target.host == "example.com"
    assert target.connect_host == PUBLIC
    assert target.connect_port == 443
    assert target.allowed_by is None


def test_default_and_explicit_ports_carry_to_the_target():
    plain = resolve_http_request_target("http://example.com/", resolver=answers(PUBLIC))
    explicit = resolve_http_request_target("https://example.com:8443/", resolver=answers(PUBLIC))

    assert plain.connect_port == 80
    assert explicit.connect_port == 8443
    assert explicit.port == 8443


def test_name_that_resolves_to_nothing_is_refused():
    with pytest.raises(NetworkPolicyViolation) as caught:
        resolve_http_request_target("https://nowhere.example.com/", resolver=answers())

    assert "did not resolve to a usable address" in str(caught.value)
    assert caught.value.reason == "host 'nowhere.example.com' did not resolve to a usable address"


def test_name_that_resolves_only_to_garbage_is_refused():
    with pytest.raises(NetworkPolicyViolation) as caught:
        resolve_http_request_target("https://garbage.example.com/", resolver=answers("not-an-ip"))

    assert "did not resolve to a usable address" in str(caught.value)


def test_one_lookup_picks_the_address_it_connects_to_so_a_rebind_cannot_swap_it():
    resolver = answers_in_turn((PUBLIC,), ("127.0.0.1",))

    target = resolve_http_request_target("https://rebind.example.com/", resolver=resolver)

    # The host is looked up once; a second, rebound answer is never asked for.
    assert resolver.calls == ["rebind.example.com"]  # type: ignore[attr-defined]
    assert target.connect_host == PUBLIC


def test_a_loopback_answer_is_refused_from_the_single_lookup():
    resolver = answers_in_turn(("127.0.0.1",))

    with pytest.raises(NetworkPolicyViolation) as caught:
        resolve_http_request_target("https://rebind.example.com/", resolver=resolver)

    assert caught.value.reason == "blocked private or local address '127.0.0.1'"
    assert resolver.calls == ["rebind.example.com"]  # type: ignore[attr-defined]


@pytest.mark.parametrize("address", ["239.255.255.250", "ff02::1", "224.0.0.251", "ff0e::1"])
def test_multicast_answers_are_refused(address):
    # Python counts multicast as global, so is_global alone would let these through.
    with pytest.raises(NetworkPolicyViolation) as caught:
        resolve_http_request_target("http://ssdp.example.com/", resolver=answers(address))

    assert caught.value.reason == f"blocked private or local address '{address}'"
    with pytest.raises(AddressRefused) as refused:
        checked_address("ssdp.example.com", 80, answers(PUBLIC, address))
    assert refused.value.address == address


def test_ipv6_carrying_ipv4_is_judged_by_the_ipv4_address():
    # NAT64 of a public address passes, as it does for public_fetch.
    target = resolve_http_request_target(
        "https://v6only.example.com/", resolver=answers("64:ff9b::5db8:d70e")
    )
    assert target.connect_host == "64:ff9b::5db8:d70e"
    for address in ("::ffff:239.255.255.250", "64:ff9b::a00:1", "::ffff:127.0.0.1"):
        with pytest.raises(AddressRefused):
            checked_address("sneaky.example.com", 443, answers(address))


def test_multicast_answer_passes_only_when_the_allowlist_admits_it():
    assert (
        checked_address("ssdp.lan.example", 1900, answers("239.255.255.250"), ["239.0.0.0/8"])
        == "239.255.255.250"
    )
    assert (
        checked_address("ssdp.lan.example", 1900, answers("ff02::1"), ["ssdp.lan.example"])
        == "ff02::1"
    )


def test_checked_address_pins_the_first_answer_and_skips_lookups_for_literals():
    assert checked_address("example.com", 443, answers(PUBLIC, "2606:4700::1111")) == PUBLIC
    assert checked_address("[2606:4700::1111]", 443, no_lookup) == "2606:4700::1111"
    with pytest.raises(AddressRefused) as refused:
        checked_address("127.0.0.1", 80, no_lookup)
    assert refused.value.address == "127.0.0.1"
    with pytest.raises(AddressRefused) as missing:
        checked_address("nowhere.example.com", 443, answers("not-an-ip"))
    assert missing.value.address == ""


def test_host_allowlist_admits_its_host_and_connects_to_the_resolved_private_address():
    # Intended: a hostname allowlist entry overrides the private-address block (as in n8n).
    target = resolve_http_request_target(
        "http://nas.home.example/api",
        allowlist=["nas.home.example"],
        resolver=answers("192.168.1.20"),
    )

    assert target.allowed_by == "nas.home.example"
    assert target.connect_host == "192.168.1.20"
    assert target.connect_port == 80


def test_host_allowlist_matches_case_and_trailing_dot():
    result = validate_http_request_url(
        "http://NAS.Home.Example./",
        allowlist=["  nas.home.example.  "],
        resolver=answers("192.168.1.20"),
    )

    assert result.allowed_by == "nas.home.example"


def test_host_allowlist_entry_also_admits_a_metadata_name_it_lists():
    result = validate_http_request_url(
        "http://metadata/",
        allowlist=["metadata"],
        resolver=no_lookup,
    )

    assert result.allowed_by == "metadata"


def test_wildcard_admits_subdomains_but_not_the_bare_domain():
    allowlist = ["*.example.com"]

    sub = resolve_http_request_target(
        "http://api.example.com/",
        allowlist=allowlist,
        resolver=answers("10.0.0.5"),
    )
    assert sub.allowed_by == "*.example.com"
    assert sub.connect_host == "10.0.0.5"

    with pytest.raises(NetworkPolicyViolation) as caught:
        validate_http_request_url(
            "http://example.com/",
            allowlist=allowlist,
            resolver=answers("10.0.0.5"),
        )
    assert caught.value.reason == "blocked private or local address '10.0.0.5'"

    with pytest.raises(NetworkPolicyViolation):
        validate_http_request_url(
            "http://badexample.com/",
            allowlist=allowlist,
            resolver=answers("10.0.0.5"),
        )


def test_address_allowlist_entry_admits_that_address():
    literal = validate_http_request_url(
        "http://10.0.0.5/", allowlist=["10.0.0.5"], resolver=no_lookup
    )
    assert literal.allowed_by == "10.0.0.5/32"

    target = resolve_http_request_target(
        "http://printer.lan.example/",
        allowlist=["10.0.0.5"],
        resolver=answers("10.0.0.5"),
    )
    assert target.allowed_by == "10.0.0.5/32"
    assert target.connect_host == "10.0.0.5"

    with pytest.raises(NetworkPolicyViolation):
        validate_http_request_url("http://10.0.0.6/", allowlist=["10.0.0.5"], resolver=no_lookup)


def test_cidr_allowlist_entry_admits_addresses_inside_it_only():
    allowlist = ["192.168.50.0/24"]

    target = resolve_http_request_target(
        "http://cam.lan.example/",
        allowlist=allowlist,
        resolver=answers("192.168.50.77"),
    )
    assert target.allowed_by == "192.168.50.0/24"
    assert target.connect_host == "192.168.50.77"

    with pytest.raises(NetworkPolicyViolation):
        resolve_http_request_target(
            "http://other.lan.example/",
            allowlist=allowlist,
            resolver=answers("192.168.51.1"),
        )


def test_ipv6_address_allowlist_entry_admits_that_address():
    target = resolve_http_request_target(
        "http://[::1]:9000/", allowlist=["::1"], resolver=no_lookup
    )

    assert target.allowed_by == "::1/128"
    assert target.connect_host == "::1"
    assert target.connect_port == 9000


SECRET_PARTS = ("alice", "hunter2", "secret-path", "tok3n", "frag-secret")


@pytest.mark.parametrize(
    ("url", "resolver", "call"),
    [
        (
            "http://alice:hunter2@metadata.google.internal/secret-path?token=tok3n#frag-secret",
            no_lookup,
            validate_http_request_url,
        ),
        (
            "ftp://alice:hunter2@files.example.com/secret-path?token=tok3n#frag-secret",
            no_lookup,
            validate_http_request_url,
        ),
        (
            "https://alice:hunter2@inner.example.com:8443/secret-path?token=tok3n#frag-secret",
            answers("127.0.0.1"),
            validate_http_request_url,
        ),
        (
            "https://alice:hunter2@nowhere.example.com/secret-path?token=tok3n#frag-secret",
            answers(),
            resolve_http_request_target,
        ),
        (
            "https://alice:hunter2@rebind.example.com/secret-path?token=tok3n#frag-secret",
            answers("10.0.0.1"),
            resolve_http_request_target,
        ),
        (
            "http://alice:hunter2@[not-an-ip/secret-path?token=tok3n",
            no_lookup,
            validate_http_request_url,
        ),
    ],
)
def test_error_text_never_contains_path_query_or_userinfo(url, resolver, call):
    with pytest.raises(NetworkPolicyViolation) as caught:
        call(url, resolver=resolver)

    text = str(caught.value)
    assert text.startswith("HTTP request blocked by network policy: ")
    for secret in SECRET_PARTS:
        assert secret not in text
        assert secret not in caught.value.url


def test_error_text_keeps_the_origin():
    with pytest.raises(NetworkPolicyViolation) as caught:
        validate_http_request_url(
            "https://alice:hunter2@inner.example.com:8443/secret-path?token=tok3n",
            resolver=answers("127.0.0.1"),
        )

    assert caught.value.url == "https://inner.example.com:8443/"
