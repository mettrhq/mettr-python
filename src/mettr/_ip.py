"""The visitor's address, not the edge node relaying the request."""

from __future__ import annotations

import ipaddress

from mettr._contract import CLOUDFLARE

_NETWORKS = tuple(ipaddress.ip_network(cidr) for cidr in CLOUDFLARE)


def _parse(address: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    try:
        parsed = ipaddress.ip_address(address.strip().split("%")[0])
    except ValueError:
        return None

    # An IPv4 address as a dual-stack socket gives it (::ffff:203.0.113.7) is the IPv4 address.
    if isinstance(parsed, ipaddress.IPv6Address) and parsed.ipv4_mapped is not None:
        return parsed.ipv4_mapped

    return parsed


def via_cloudflare(relay: str | None) -> bool:
    """Whether Cloudflare relayed the request, so its headers can be believed."""
    source = _parse(relay) if relay else None

    return source is not None and any(source in network for network in _NETWORKS)


def placed_by_cloudflare(relay: str | None, connecting: str | None) -> bool:
    """
    Whether Cloudflare's word on the visitor's place counts: it relayed the
    request, or the relay is the visitor's address already (ProxyFix,
    trust_forwarded), so that the two agree. Sent past Cloudflare, such a
    request could misplace only its own sender.
    """
    source = _parse(relay or "")

    return via_cloudflare(relay) or (source is not None and source == _parse(connecting or ""))


def visitor_ip(relay: str | None, connecting: str | None) -> str | None:
    """
    Behind Cloudflare, the address the request came from (the relay) is a
    Cloudflare node: every visitor would be placed where the node is, and
    would become a new visitor whenever Cloudflare routed them through
    another. CF-Connecting-IP names the address Cloudflare took the request
    from, and counts only when the request came from Cloudflare: one sent to
    the server directly could name any address.
    """
    source = _parse(relay) if relay else None

    if source is None:
        return relay or None

    if connecting and via_cloudflare(relay):
        visitor = _parse(connecting)

        if visitor is not None:
            return str(visitor)

    return str(source)


def forwarded_for(header: str | None) -> str | None:
    """The first address of X-Forwarded-For: the client, as the proxies saw it."""
    first = (header or "").split(",")[0].strip()

    return first if first and _parse(first) is not None else None
