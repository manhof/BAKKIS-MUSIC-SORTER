"""URL validation (SSRF / scheme guard) and log-redaction helpers."""

from __future__ import annotations

import ipaddress
import urllib.parse

_BLOCKED_HOSTNAMES = frozenset({"localhost", "localhost.localdomain", "ip6-localhost", "ip6-loopback"})
_BLOCKED_SUFFIXES = (".local", ".internal", ".localhost")


def is_public_http_url(url: str, *, require_https: bool = True) -> bool:
    """Return True only if ``url`` is an HTTP(S) URL targeting a public hostname/IP.

    Rejects ``file://``, ``javascript:``, ``data:``, ``localhost``, ``.local``/``.internal``
    hostnames, and literal loopback, private, link-local, multicast, or reserved IPs.
    """
    raw = str(url or "").strip()
    if not raw or any(ord(ch) < 32 for ch in raw):
        return False
    try:
        parsed = urllib.parse.urlsplit(raw)
    except ValueError:
        return False

    scheme = (parsed.scheme or "").lower()
    allowed = ("https",) if require_https else ("https", "http")
    if scheme not in allowed:
        return False

    host = (parsed.hostname or "").strip().lower().rstrip(".")
    if not host:
        return False
    if host in _BLOCKED_HOSTNAMES or host.endswith(_BLOCKED_SUFFIXES):
        return False

    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return True

    if (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    ):
        return False
    return True


def redact_url_for_log(url: str) -> str:
    """Strip query parameters and fragments from a URL so signed tokens are never logged."""
    raw = str(url or "").strip()
    if not raw:
        return ""
    try:
        parsed = urllib.parse.urlsplit(raw)
        if not parsed.scheme and not parsed.netloc:
            return raw.split("?", 1)[0].split("#", 1)[0]
        return urllib.parse.urlunsplit((parsed.scheme, parsed.netloc, parsed.path, "", ""))
    except ValueError:
        return raw.split("?", 1)[0].split("#", 1)[0]
