"""Origin check, mirrored from ``lib/supportBot/origin.ts``.

Owner: Reach.
"""

from __future__ import annotations

from urllib.parse import urlsplit

__all__ = ["is_allowed_origin"]

_DEFAULT_PORTS = {"http": 80, "https": 443}


def _normalize_origin(origin: str) -> tuple[str, str] | None:
    """Return ``(scheme, host[:port])`` with the default port dropped, or ``None``."""

    try:
        parts = urlsplit(origin.strip())
        port = parts.port
    except ValueError:
        return None
    scheme = parts.scheme.lower()
    host = (parts.hostname or "").lower()
    if scheme not in _DEFAULT_PORTS or not host:
        return None
    if parts.path not in ("", "/") or parts.query or parts.fragment or parts.username:
        return None
    if ":" in host:  # IPv6 literal
        host = f"[{host}]"
    if port is not None and port != _DEFAULT_PORTS[scheme]:
        host = f"{host}:{port}"
    return scheme, host


def _normalize_host(value: str | None) -> str | None:
    """First value of a ``Host``-style header, lowercased, default port dropped."""

    if not value:
        return None
    host = value.split(",", 1)[0].strip().lower()
    for port in (":443", ":80"):
        if host.endswith(port):
            host = host[: -len(port)]
            break
    return host or None


def is_allowed_origin(
    origin: str | None,
    host: str | None,
    forwarded_host: str | None,
    extra_allowlist: str | None = None,
) -> bool:
    """Return whether a request's ``Origin`` header is allowed.

    A missing origin is allowed (curl, same-origin fetches without the header).
    When present, it must match the request ``Host`` / ``X-Forwarded-Host``
    (first value, default ports 443/80) or an entry in *extra_allowlist*
    (comma-separated origins). Invalid origins are rejected.
    """

    if origin is None or origin.strip() == "":
        return True
    parsed = _normalize_origin(origin)
    if parsed is None:
        return False

    origin_host = parsed[1]
    for candidate in (_normalize_host(forwarded_host), _normalize_host(host)):
        if candidate is not None and candidate == origin_host:
            return True

    for entry in (extra_allowlist or "").split(","):
        if entry.strip() and _normalize_origin(entry) == parsed:
            return True
    return False
