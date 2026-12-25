# GeoAttend Pro - GPS geofenced attendance PWA
# Developer: Syed Abue Tayeb Al-Zeyed
"""Request body size limit (also covers chunked uploads) and the "Remember me" cookie writer. Pure ASGI."""
from __future__ import annotations

from http.cookies import SimpleCookie

from starlette.types import ASGIApp, Message, Receive, Scope, Send

from ..config import Settings
from ..security.remember import COOKIE


class RememberCookieMiddleware:
    """Writes the cookie chosen during the request: request.state.remember_cookie = (value, max_age); ("", 0) clears it.

    A middleware (not the endpoint) does it, because a remembered sign-in can be restored on any page."""

    def __init__(self, app: ASGIApp, settings: Settings) -> None:
        self.app = app
        self.s = settings

    def header(self, value: str, max_age: int) -> bytes:
        c: SimpleCookie = SimpleCookie()
        c[COOKIE] = value
        m = c[COOKIE]
        m["path"], m["max-age"], m["httponly"] = "/", max_age, True
        m["samesite"] = "none" if self.s.framed else "lax"
        if self.s.cookie_secure:
            m["secure"] = True
        return m.OutputString().encode("latin-1")

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        state = scope.setdefault("state", {})

        async def send_wrapper(message: Message) -> None:
            if message["type"] == "http.response.start" and state.get("remember_cookie") is not None:
                value, max_age = state["remember_cookie"]
                message["headers"] = [*message.get("headers", []), (b"set-cookie", self.header(value, max_age))]
            await send(message)

        await self.app(scope, receive, send_wrapper)


class BodyLimitMiddleware:
    """One limit for every page, plus a higher one for the single route that accepts a database backup."""

    def __init__(self, app: ASGIApp, max_bytes: int, routes: dict[str, int] | None = None) -> None:
        self.app = app
        self.max_bytes = max_bytes
        self.routes = routes or {}

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        limit = self.routes.get(scope.get("path", ""), self.max_bytes)
        for k, v in scope.get("headers", []):
            if k == b"content-length":
                try:
                    too_big = int(v) > limit
                except ValueError:
                    too_big = True
                if too_big:
                    await self._reject(send)
                    return
        seen = 0

        async def limited() -> Message:
            nonlocal seen
            msg = await receive()
            if msg["type"] == "http.request":
                seen += len(msg.get("body", b""))
                if seen > limit:
                    raise _TooLarge()
            return msg

        try:
            await self.app(scope, limited, send)
        except _TooLarge:
            await self._reject(send)

    @staticmethod
    async def _reject(send: Send) -> None:
        await send({"type": "http.response.start", "status": 413,
                    "headers": [(b"content-type", b"text/plain; charset=utf-8"), (b"cache-control", b"no-store")]})
        await send({"type": "http.response.body", "body": b"Request too large"})


class _TooLarge(Exception):
    pass
