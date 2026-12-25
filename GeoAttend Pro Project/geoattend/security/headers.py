# GeoAttend Pro - GPS geofenced attendance PWA
# Developer: Syed Abue Tayeb Al-Zeyed
"""Security headers and a strict Content-Security-Policy.

* no inline scripts, no inline styles and no third-party code (the optional Vibe96 demo script is the only exception, and only when FRAME_ANCESTORS is set)
* framing: denied by default; allowed only for FRAME_ANCESTORS origins
* Permissions-Policy: geolocation for this origin only, camera/microphone and everything else disabled
"""
from __future__ import annotations

import logging

from starlette.types import ASGIApp, Message, Receive, Scope, Send

from ..config import Settings

VIBE96_ORIGIN = "https://vibe96.com"
log = logging.getLogger("geoattend")
ERROR_500 = (b"<!doctype html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
             b"<title>Error</title><link rel='stylesheet' href='/static/css/app.css'></head><body class='plain'>"
             b"<h1>Something went wrong</h1><p>Please go back and try again.</p>"
             b"<p><a href='/'>Home</a></p></body></html>")


def build_csp(s: Settings) -> str:
    script = ["'self'"]
    img = ["'self'", "data:", "blob:"]
    if s.tile_origin:
        img.append(s.tile_origin)
    frame = "'none'"
    connect = ["'self'"]
    if s.framed:
        script.append(VIBE96_ORIGIN)
        connect.append(VIBE96_ORIGIN)
        img.append(VIBE96_ORIGIN)
        frame = " ".join(["'self'", *s.frame_sources])
    parts = [
        "default-src 'self'",
        "script-src " + " ".join(script),
        "style-src 'self'",
        "img-src " + " ".join(img),
        "font-src 'self'",
        "connect-src " + " ".join(connect),
        "worker-src 'self'",
        "manifest-src 'self'",
        "media-src 'self'",
        "object-src 'none'",
        "base-uri 'none'",
        "form-action 'self'",
        "frame-src 'none'",
        "frame-ancestors " + frame,
    ]
    if s.cookie_secure:
        parts.append("upgrade-insecure-requests")
    return "; ".join(parts)


def permissions_policy(s: Settings) -> str:
    geo = f'geolocation=(self "{VIBE96_ORIGIN}")' if s.framed else "geolocation=(self)"
    return ", ".join([geo, "camera=()", "microphone=()", "payment=()", "usb=()", "serial=()",
                      "magnetometer=()", "gyroscope=()", "accelerometer=()", "display-capture=()", "interest-cohort=()"])


class SecurityHeadersMiddleware:
    """Pure-ASGI middleware (works for streaming responses too)."""

    def __init__(self, app: ASGIApp, settings: Settings) -> None:
        self.app = app
        self.s = settings
        self.csp = build_csp(settings)
        self.pp = permissions_policy(settings)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        path: str = scope.get("path", "")
        https = scope.get("scheme") == "https"

        async def send_wrapper(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = [(k, v) for k, v in message.get("headers", []) if k.lower() not in (b"server",)]
                have = {k.lower() for k, _ in headers}

                def add(name: str, value: str) -> None:
                    if name.encode() not in have:
                        headers.append((name.encode(), value.encode()))

                add("content-security-policy", self.csp)
                add("x-content-type-options", "nosniff")
                add("referrer-policy", "strict-origin-when-cross-origin")
                add("permissions-policy", self.pp)
                add("cross-origin-opener-policy", "same-origin")
                add("cross-origin-resource-policy", "same-origin")
                add("x-permitted-cross-domain-policies", "none")
                if not self.s.framed:
                    add("x-frame-options", "DENY")
                if https or self.s.cookie_secure:
                    add("strict-transport-security", "max-age=31536000; includeSubDomains")
                if path.startswith("/static/"):
                    add("cache-control", "public, max-age=604800")
                else:
                    add("cache-control", "no-store")
                    add("pragma", "no-cache")
                message["headers"] = headers
            await send(message)

        started = False

        async def tracking_send(message: Message) -> None:
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
            await send_wrapper(message)

        try:
            await self.app(scope, receive, tracking_send)
        except Exception:
            # Last line of defence: never show a stack trace, and keep the security headers on the error page.
            log.exception("unhandled error on %s", path)
            if started:  # pragma: no cover - response already streaming
                return
            accept = dict(scope.get("headers") or []).get(b"accept", b"")
            if path.startswith("/api/") or b"application/json" in accept:
                ctype, body = b"application/json", b'{"ok": false, "error": "Something went wrong"}'
            else:
                ctype, body = b"text/html; charset=utf-8", ERROR_500
            await tracking_send({"type": "http.response.start", "status": 500, "headers": [(b"content-type", ctype)]})
            await tracking_send({"type": "http.response.body", "body": body})
