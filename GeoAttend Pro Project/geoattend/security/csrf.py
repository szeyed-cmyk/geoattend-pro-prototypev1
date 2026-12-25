# GeoAttend Pro - GPS geofenced attendance PWA
# Developer: Syed Abue Tayeb Al-Zeyed
"""Synchroniser-token CSRF protection plus an Origin/Referer check for every state-changing request."""
from __future__ import annotations

import secrets
from urllib.parse import urlparse

from fastapi import HTTPException, Request


def csrf_token(request: Request) -> str:
    token = request.session.get("csrf")
    if not token:
        token = secrets.token_urlsafe(32)
        request.session["csrf"] = token
    return token


def rotate_csrf(request: Request) -> str:
    token = secrets.token_urlsafe(32)
    request.session["csrf"] = token
    return token


def origin_ok(request: Request) -> bool:
    """Same-origin check. A present Origin (or, failing that, Referer) must match the Host header."""
    host = (request.headers.get("host") or "").lower()
    origin = request.headers.get("origin")
    if origin and origin != "null":
        return urlparse(origin).netloc.lower() == host
    if origin == "null":
        return False
    referer = request.headers.get("referer")
    if referer:
        return urlparse(referer).netloc.lower() == host
    return True  # non-browser clients send neither; the CSRF token still applies


def check_csrf(request: Request, submitted: str | None) -> None:
    if not origin_ok(request):
        raise HTTPException(status_code=403, detail="Cross-origin request blocked.")
    expected = request.session.get("csrf") or ""
    if not expected or not submitted or not secrets.compare_digest(str(expected), str(submitted)):
        raise HTTPException(status_code=403, detail="Security check failed. Reload the page and try again.")


async def require_csrf(request: Request) -> None:
    """Dependency for form posts and fetch() calls (X-CSRF-Token header)."""
    submitted = request.headers.get("x-csrf-token")
    if not submitted:
        ctype = request.headers.get("content-type", "")
        if "form" in ctype:
            form = await request.form()
            value = form.get("csrf_token")
            submitted = value if isinstance(value, str) else None
    check_csrf(request, submitted)


UNSAFE = ("POST", "PUT", "PATCH", "DELETE")


async def csrf_guard(request: Request) -> None:
    """Router-level dependency: every state-changing request needs a valid token and a same-origin Origin/Referer."""
    if request.method in UNSAFE:
        await require_csrf(request)
