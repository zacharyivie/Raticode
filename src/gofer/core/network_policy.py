from __future__ import annotations

import ipaddress
import socket
import urllib.parse
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import cast

METADATA_HOSTNAMES = {
    "metadata",
    "metadata.google.internal",
    "metadata.azure.com",
}

AddressResolver = Callable[[str, int | None], Iterable[str]]


@dataclass(frozen=True)
class NetworkPolicyViolation(ValueError):
    reason: str
    url: str

    def __str__(self) -> str:
        return f"HTTP request blocked by network policy: {self.reason} ({self.url})"


@dataclass(frozen=True)
class NetworkPolicyResult:
    url: str
    host: str
    port: int | None
    allowed_by: str | None = None


@dataclass(frozen=True)
class NetworkPolicyTarget(NetworkPolicyResult):
    connect_host: str = ""
    connect_port: int = 443


class AddressRefused(ValueError):
    """``checked_address`` refused a host: ``address`` is the refused answer, or empty
    when the host resolved to no usable address."""

    def __init__(self, host: str, address: str = "") -> None:
        if address:
            message = f"{host} resolves to the blocked address {address}"
        else:
            message = f"{host} did not resolve to a usable address"
        super().__init__(message)
        self.host = host
        self.address = address


def checked_address(
    host: str,
    port: int,
    resolver: AddressResolver | None = None,
    allowlist: Iterable[str] = (),
) -> str:
    """The one address to connect to for ``host``, after a single lookup.

    An IP-literal host is used as it is, with no lookup. Every answer must pass
    ``_address_is_blocked`` (loopback, private, link-local, multicast, reserved,
    unspecified, not global, IPv4 carried in IPv6) unless ``allowlist`` admits the host
    or that answer. Raises ``AddressRefused`` for the first refused answer, or when the
    host resolves to nothing usable. The caller connects to the returned address only,
    so a later DNS answer can't swap it.
    """
    entries = tuple(_parse_allowlist(allowlist))
    normalized_host = _normalize_host(host)
    literal = _parse_ip(normalized_host)
    if literal is not None:
        answers: tuple[ipaddress.IPv4Address | ipaddress.IPv6Address, ...] = (literal,)
    else:
        try:
            raw = tuple((resolver or resolve_host_addresses)(host, port))
        except (OSError, UnicodeError):
            raw = ()
        parsed = (_parse_ip(str(text)) for text in raw)
        answers = tuple(dict.fromkeys(address for address in parsed if address is not None))
    if not answers:
        raise AddressRefused(host)
    host_allowed = _host_allowlist_match(normalized_host, entries) is not None
    for address in answers:
        if host_allowed or _address_allowlist_match(address, entries) is not None:
            continue
        if _address_is_blocked(address):
            raise AddressRefused(host, str(address))
    return str(answers[0])


def validate_http_request_url(
    url: str,
    *,
    allowlist: Iterable[str] = (),
    resolver: AddressResolver | None = None,
) -> NetworkPolicyResult:
    """Check a URL without connecting, for preflight and run checks.

    A host that doesn't resolve passes here; the request itself fails later.
    """
    parsed = parse_http_request_url(url)
    safe_url = _safe_url_for_error(parsed)
    allowlist = tuple(allowlist)
    entries = tuple(_parse_allowlist(allowlist))
    host, host_allow = _checked_http_host(parsed, safe_url, entries)
    if host_allow is not None:
        return NetworkPolicyResult(url=url, host=host, port=parsed.port, allowed_by=host_allow)
    try:
        address = checked_address(host, _connect_port(parsed), resolver, allowlist)
    except AddressRefused as refused:
        if not refused.address:
            return NetworkPolicyResult(url=url, host=host, port=parsed.port)
        raise _blocked(refused.address, safe_url) from None
    return NetworkPolicyResult(
        url=url, host=host, port=parsed.port, allowed_by=allowlist_match(host, address, allowlist)
    )


def resolve_http_request_target(
    url: str,
    *,
    allowlist: Iterable[str] = (),
    resolver: AddressResolver | None = None,
) -> NetworkPolicyTarget:
    """Check a URL and the one address its request connects to, with a single lookup."""
    parsed = parse_http_request_url(url)
    safe_url = _safe_url_for_error(parsed)
    allowlist = tuple(allowlist)
    entries = tuple(_parse_allowlist(allowlist))
    host, _host_allow = _checked_http_host(parsed, safe_url, entries)
    port = _connect_port(parsed)
    try:
        address = checked_address(host, port, resolver, allowlist)
    except AddressRefused as refused:
        if refused.address:
            raise _blocked(refused.address, safe_url) from None
        raise NetworkPolicyViolation(
            f"host '{_normalize_host(host)}' did not resolve to a usable address",
            safe_url,
        ) from None
    return NetworkPolicyTarget(
        url=url,
        host=host,
        port=parsed.port,
        allowed_by=allowlist_match(host, address, allowlist),
        connect_host=address,
        connect_port=port,
    )


def _checked_http_host(
    parsed: urllib.parse.SplitResult,
    safe_url: str,
    entries: tuple[tuple[str, object], ...],
) -> tuple[str, str | None]:
    """The URL's host and the allowlist entry naming it, after the scheme, host and
    metadata-host checks. A host the allowlist names skips the metadata check."""
    if parsed.scheme.lower() not in {"http", "https"}:
        raise NetworkPolicyViolation(
            f"unsupported URL scheme '{parsed.scheme or '<missing>'}'",
            safe_url,
        )
    host = parsed.hostname
    if not host:
        raise NetworkPolicyViolation("missing URL host", safe_url)
    normalized_host = _normalize_host(host)
    host_allow = _host_allowlist_match(normalized_host, entries)
    if host_allow is None and normalized_host in METADATA_HOSTNAMES:
        raise NetworkPolicyViolation(
            f"metadata host '{normalized_host}' is blocked",
            safe_url,
        )
    return host, host_allow


def _connect_port(parsed: urllib.parse.SplitResult) -> int:
    return parsed.port or (80 if parsed.scheme.lower() == "http" else 443)


def _blocked(address: str, safe_url: str) -> NetworkPolicyViolation:
    return NetworkPolicyViolation(f"blocked private or local address '{address}'", safe_url)


def resolve_host_addresses(host: str, port: int | None) -> Iterable[str]:
    """Every address ``host`` resolves to, in the resolver's order, each once."""
    try:
        records = socket.getaddrinfo(host, port or 443, type=socket.SOCK_STREAM)
    except (OSError, UnicodeError):
        return ()
    return tuple(
        dict.fromkeys(
            record[4][0] for record in records if record[4] and isinstance(record[4][0], str)
        )
    )


def allowlist_match(host: str, address: str | None, allowlist: Iterable[str]) -> str | None:
    """The network-allowlist entry that admits this host or address, or None."""
    entries = tuple(_parse_allowlist(allowlist))
    matched = _host_allowlist_match(_normalize_host(host), entries)
    if matched is None and address is not None:
        parsed = _parse_ip(address)
        if parsed is not None:
            matched = _address_allowlist_match(parsed, entries)
    return matched


# IPv6 ranges that carry an IPv4 address Python's is_global doesn't look inside: the
# deprecated IPv4-compatible form (::a.b.c.d) and NAT64's well-known prefix, which a
# NAT64 network routes to that IPv4 address.
_EMBEDDED_V4 = (
    ipaddress.ip_network("::/96"),
    ipaddress.ip_network("64:ff9b::/96"),
    # IPv4-translated addresses (::ffff:0:a.b.c.d), used by stateless IP/ICMP translation.
    ipaddress.ip_network("::ffff:0:0:0/96"),
)


def _carried_ipv4(
    address: ipaddress.IPv4Address | ipaddress.IPv6Address,
) -> ipaddress.IPv4Address | None:
    """The IPv4 address an IPv6 address carries (mapped, compatible, NAT64, translated)."""
    if not isinstance(address, ipaddress.IPv6Address):
        return None
    if address.ipv4_mapped is not None:
        return address.ipv4_mapped
    for network in _EMBEDDED_V4:
        if address in network:
            return ipaddress.IPv4Address(int(address) & 0xFFFFFFFF)
    return None


def is_global_address(address: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    """``is_global``, judging an IPv6 address that carries an IPv4 one by that IPv4 one."""
    # Site-local (fec0::/10) is deprecated but still routes to the local site, and
    # Python counts it as global.
    if isinstance(address, ipaddress.IPv6Address) and address.is_site_local:
        return False
    carried = _carried_ipv4(address)
    return (carried or address).is_global


def _address_is_blocked(address: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if not is_global_address(address):
        # Shared address space (100.64.0.0/10) is neither private nor global.
        # It can route to internal carrier/VPN services and needs explicit consent.
        return True
    # An IPv6 address that carries an IPv4 one is judged by that IPv4 one: Python calls
    # all of ::/8 reserved, NAT64 of a public address included.
    judged = _carried_ipv4(address) or address
    return (
        judged.is_loopback
        or judged.is_link_local
        # Python counts multicast (224.0.0.0/4, ff00::/8) as global.
        or judged.is_multicast
        or judged.is_reserved
        or judged.is_unspecified
    )


def parse_http_request_url(url: str) -> urllib.parse.SplitResult:
    """Parse HTTP URL components without leaking malformed authority text."""
    try:
        parsed = urllib.parse.urlsplit(url)
        # Authority validation is lazy in urllib. Force it before diagnostics or
        # DNS lookup, whose ValueErrors otherwise quote untrusted credential text.
        parsed.hostname
        parsed.port
    except ValueError:
        raise NetworkPolicyViolation("invalid URL authority", "<invalid-url>") from None
    return parsed


def _safe_url_for_error(parsed: urllib.parse.SplitResult) -> str:
    # A malformed authority may contain userinfo even without a hostname.
    # Never use the raw netloc in diagnostics, which may reach run logs.
    netloc = parsed.hostname or "<missing-host>"
    if ":" in netloc:
        netloc = f"[{netloc}]"
    if parsed.port is not None:
        netloc = f"{netloc}:{parsed.port}"
    # Webhooks and other APIs also put credentials in path segments. The origin
    # is sufficient to identify the blocked destination in diagnostics.
    return urllib.parse.urlunsplit((parsed.scheme, netloc, "/", "", ""))


def _normalize_host(host: str) -> str:
    return host.strip("[]").rstrip(".").lower()


def _parse_ip(value: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    try:
        return ipaddress.ip_address(value)
    except ValueError:
        return None


def _parse_allowlist(entries: Iterable[str]) -> Iterable[tuple[str, object]]:
    for raw_entry in entries:
        entry = raw_entry.strip().lower()
        if not entry:
            continue
        try:
            yield ("network", ipaddress.ip_network(entry, strict=False))
            continue
        except ValueError:
            pass
        address = _parse_ip(entry)
        if address is not None:
            yield ("address", address)
        else:
            yield ("host", entry.rstrip("."))


def _host_allowlist_match(
    host: str,
    entries: tuple[tuple[str, object], ...],
) -> str | None:
    for entry_type, value in entries:
        if entry_type != "host":
            continue
        pattern = str(value)
        if pattern.startswith("*.") and host.endswith(pattern[1:]):
            return pattern
        if host == pattern:
            return pattern
    return None


def _address_allowlist_match(
    address: ipaddress.IPv4Address | ipaddress.IPv6Address,
    entries: tuple[tuple[str, object], ...],
) -> str | None:
    for entry_type, value in entries:
        if entry_type == "address" and address == value:
            return str(value)
        if entry_type == "network":
            network = cast(
                ipaddress.IPv4Network | ipaddress.IPv6Network,
                value,
            )
            if address in network:
                return str(network)
    return None
