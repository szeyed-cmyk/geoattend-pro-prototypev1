# GeoAttend Pro - GPS geofenced attendance PWA
# Developer: Syed Abue Tayeb Al-Zeyed
"""Resolve Google Maps shared short links (maps.app.goo.gl / goo.gl/maps) to coordinates, with strict SSRF controls.

This is the only outbound request the app makes on behalf of a user. Controls:
- only https short links are fetched: host exactly maps.app.goo.gl, or goo.gl with a path starting /maps/
- redirects are never followed automatically; at most MAX_HOPS redirects are followed by hand
- every hop must be https, on the default port, without credentials, with a host on the Google allowlist:
  maps.app.goo.gl, goo.gl, google.com, www.google.com, maps.google.com, consent.google.com, and Google country
  domains such as google.com.bd or www.google.co.uk (strict regex)
- IP-literal hosts, explicit ports, user names / passwords, control characters and over-long URLs are refused
- the host name is resolved first and every address must be public (no loopback, private, link-local, reserved)
- the TLS connection goes to that checked address (no second DNS lookup, so no DNS-rebinding window); SNI and the
  certificate check still use the host name
- 5 s timeout for the whole resolution, no cookies, no proxy from the environment; redirect bodies are never read,
  a 200 page is read up to 64 KB only to look for coordinates
- coordinates are range-checked (-90..90, -180..180)
"""
from __future__ import annotations

import http.client
import ipaddress
import re
import socket
import ssl
import time
from urllib.parse import unquote, urljoin, urlsplit

from . import geo

TIMEOUT_S = 5.0
MAX_HOPS = 3
MAX_URL = 2000
MAX_BODY = 64 * 1024
USER_AGENT = "GeoAttendPro/1.0 (office location lookup)"

_EXACT_HOSTS = {"maps.app.goo.gl", "goo.gl", "google.com", "www.google.com", "maps.google.com", "consent.google.com"}
# Google country domains: google.<cc>, google.co.<cc>, google.com.<cc>, optionally prefixed with www. or maps.
_COUNTRY_HOST = re.compile(r"^(?:www\.|maps\.)?google\.(?:(?:co|com)\.)?[a-z]{2}$")
_REDIRECTS = {301, 302, 303, 307, 308}
_SHORT_PATH = re.compile(r"^/(?:maps/)?[A-Za-z0-9_-]{1,64}/?$")
_BARE = ("maps.app.goo.gl/", "goo.gl/maps/")


class LinkError(Exception):
    """Resolution failed. ``reason`` is a short code that is safe to log (never contains the URL query)."""

    def __init__(self, reason: str, host: str = "") -> None:
        super().__init__(reason)
        self.reason = reason
        self.host = host


def _normalise(text: str) -> str:
    text = (text or "").strip()
    if "://" not in text and text.lower().startswith(_BARE):
        text = "https://" + text
    return text


def _split(url: str):
    if not url or len(url) > MAX_URL or any(ord(ch) < 0x21 or ord(ch) == 0x7F for ch in url) or "\\" in url:
        raise LinkError("invalid_url")
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        raise LinkError("invalid_url") from None
    host = (parts.hostname or "").lower()
    if parts.scheme.lower() != "https":
        raise LinkError("not_https", host[:80])
    if parts.username is not None or parts.password is not None or "@" in parts.netloc:
        raise LinkError("credentials", host[:80])
    if port is not None or parts.netloc.endswith(":"):
        raise LinkError("port", host[:80])
    if not host:
        raise LinkError("invalid_url")
    try:
        ipaddress.ip_address(host.strip("[]"))
    except ValueError:
        pass
    else:
        raise LinkError("ip_literal")
    try:
        host.encode("ascii")
    except UnicodeEncodeError:
        raise LinkError("host_not_allowed") from None
    return parts, host


def host_allowed(host: str) -> bool:
    return host in _EXACT_HOSTS or bool(_COUNTRY_HOST.match(host))


def is_short_link(text: str) -> bool:
    """True if the pasted text is a Google Maps short link (the only links that are fetched)."""
    try:
        parts, host = _split(_normalise(text))
    except LinkError:
        return False
    if host == "maps.app.goo.gl":
        return bool(_SHORT_PATH.match(parts.path))
    return host == "goo.gl" and parts.path.startswith("/maps/") and bool(_SHORT_PATH.match(parts.path))


def looks_like_link(text: str) -> bool:
    """True if the pasted text is some URL (used to pick the friendlier error message)."""
    t = (text or "").strip().lower()
    return "://" in t or t.startswith(_BARE) or "goo.gl/" in t or "google." in t


def _public_address(host: str) -> tuple[int, tuple]:
    try:
        infos = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    except (OSError, UnicodeError):
        raise LinkError("dns_failed", host) from None
    chosen = None
    for family, _type, _proto, _canon, sockaddr in infos:
        try:
            ip = ipaddress.ip_address(sockaddr[0].split("%")[0])
        except ValueError:
            raise LinkError("dns_failed", host) from None
        mapped = getattr(ip, "ipv4_mapped", None)
        if mapped is not None:
            ip = mapped
        if (not ip.is_global or ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_multicast
                or ip.is_reserved or ip.is_unspecified):
            raise LinkError("non_public_address", host)
        if chosen is None:
            chosen = (family, sockaddr)
    if chosen is None:
        raise LinkError("dns_failed", host)
    return chosen


class _PinnedHTTPSConnection(http.client.HTTPSConnection):
    """HTTPS connection to a pre-checked IP address; SNI and certificate checks use the real host name."""

    def __init__(self, host: str, family: int, sockaddr: tuple, timeout: float) -> None:
        super().__init__(host, 443, timeout=timeout, context=ssl.create_default_context())
        self._family, self._sockaddr = family, sockaddr

    def connect(self) -> None:
        sock = socket.socket(self._family, socket.SOCK_STREAM)
        try:
            sock.settimeout(self.timeout)
            sock.connect(self._sockaddr)
            self.sock = self._context.wrap_socket(sock, server_hostname=self.host)
        except BaseException:
            sock.close()
            raise


def _fetch(url: str, host: str, deadline: float) -> tuple[int, str | None, str]:
    """GET one URL without following redirects. Returns (status, Location, body snippet if the status is 200)."""
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise LinkError("timeout", host)
    family, sockaddr = _public_address(host)
    parts = urlsplit(url)
    target = parts.path or "/"
    if parts.query:
        target += "?" + parts.query
    conn = _PinnedHTTPSConnection(host, family, sockaddr, max(0.5, remaining))
    try:
        conn.request("GET", target, headers={"User-Agent": USER_AGENT, "Accept": "text/html,*/*;q=0.5",
                                             "Accept-Language": "en", "Connection": "close"})
        resp = conn.getresponse()
        body = resp.read(MAX_BODY).decode("utf-8", "replace") if resp.status == 200 else ""
        return resp.status, resp.getheader("Location"), body
    except TimeoutError:
        raise LinkError("timeout", host) from None
    except (OSError, http.client.HTTPException, ValueError):
        raise LinkError("network_error", host) from None
    finally:
        conn.close()


def _consent_target(url: str) -> str:
    """consent.google.com pages carry the real target in ?continue=."""
    for item in urlsplit(url).query.split("&"):
        if item.startswith("continue="):
            return unquote(item[len("continue="):])
    return ""


_TEXT_COORD = re.compile(r"[/@=\[](-?\d{1,2}\.\d{4,})(?:,|%2C)(?:\+|%2B|\s)*(-?\d{1,3}\.\d{4,})")


def _coords_in_text(body: str) -> tuple[float, float] | None:
    for m in _TEXT_COORD.finditer(body):
        lat, lng = float(m.group(1)), float(m.group(2))
        if geo.valid_point(lat, lng):
            return round(lat, 6), round(lng, 6)
    return None


def resolve(text: str) -> tuple[float, float]:
    """Follow a Google Maps short link and return (lat, lng). Raises LinkError."""
    url = _normalise(text)
    if not is_short_link(url):
        raise LinkError("not_short_link")
    deadline = time.monotonic() + TIMEOUT_S
    host = ""
    for _hop in range(MAX_HOPS + 1):
        _parts, host = _split(url)
        if not host_allowed(host):
            raise LinkError("host_not_allowed", host[:80])
        found = geo.parse_coordinates(url)
        if found:
            return found
        status, location, body = _fetch(url, host, deadline)
        if status in _REDIRECTS:
            if not location or len(location) > MAX_URL:
                raise LinkError("no_location", host)
            nxt = urljoin(url, location.strip())
            _nparts, nhost = _split(nxt)  # https only, no credentials / ports / IP literals
            # every redirect target must be on the Google allowlist, even if it carries coordinates
            if not host_allowed(nhost):
                raise LinkError("host_not_allowed", nhost[:80])
            if nhost == "consent.google.com":
                target = _consent_target(nxt)
                found = geo.parse_coordinates(target) if target else None
                if found:
                    return found
                if target:
                    nxt = target
                    _nparts, nhost = _split(nxt)
            found = geo.parse_coordinates(nxt)
            if found:
                return found
            url = nxt
            continue
        if status == 200:
            found = geo.parse_coordinates(body.replace("&amp;", "&")) or _coords_in_text(body)
            if found:
                return found
            raise LinkError("no_coordinates", host)
        raise LinkError(f"http_{status}", host)
    raise LinkError("too_many_hops", host)
