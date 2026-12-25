# GeoAttend Pro - GPS geofenced attendance PWA
# Developer: Syed Abue Tayeb Al-Zeyed
"""Helpers shared by route modules."""
from __future__ import annotations

from fastapi import Depends, Request
from fastapi.responses import RedirectResponse, Response
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ...config import get_settings
from ...models import Location, User
from ...security import remember, sessions
from ...security.csrf import csrf_guard, rotate_csrf
from ...services import leave_requests, punches, settings_store
from ...services.attendance import local_now
from ..deps import client_ip
from ..templating import render

CSRF = [Depends(csrf_guard)]
DEVICE_COOKIE = "ga_dev"


def home_for(user: User | None) -> str:
    if user is None:
        return "/login"
    if user.must_change_password:
        return "/change-password"
    return "/app" if user.role == "employee" else "/admin"


def safe_next(nxt: str | None) -> str | None:
    if not nxt or not nxt.startswith("/") or nxt.startswith("//") or "\\" in nxt or len(nxt) > 200 or "\n" in nxt or "\r" in nxt:
        return None
    return nxt


def redirect(url: str) -> RedirectResponse:
    return RedirectResponse(url, status_code=303)


def set_device_cookie(response: Response, token: str) -> None:
    s = get_settings()
    response.set_cookie(DEVICE_COOKIE, token, max_age=5 * 365 * 86400, path="/", httponly=True,
                        secure=s.cookie_secure, samesite="none" if s.framed else "lax")


def login_user(request: Request, db: Session, user: User, response: Response, stay: bool = False) -> None:
    """Rotate the session on login: a brand-new server-side session id and CSRF token.

    stay=True ("Remember me" ticked) also issues the 30-day token; otherwise the sign-in ends with the browser session."""
    import secrets

    lang = request.session.get("lang")
    old = request.session.get("sid")
    if old:
        sessions.revoke(db, old)
    if request.cookies.get(remember.COOKIE):
        remember.revoke(db, request.cookies.get(remember.COOKIE))
        request.state.remember_cookie = ("", 0)
    request.session.clear()
    ip, ua = client_ip(request), request.headers.get("user-agent", "")
    sid = sessions.create_session(db, user, ip, ua)
    request.session["sid"] = sid
    if stay:
        request.state.remember_cookie = remember.issue(db, user, sid, ip, ua)
    if lang:
        request.session["lang"] = lang
    rotate_csrf(request)
    request.state.user = user
    if user.role == "employee" and not request.cookies.get(DEVICE_COOKIE):
        set_device_cookie(response, secrets.token_urlsafe(32))


def admin_render(request: Request, db: Session, name: str, ctx: dict, active: str, status: int = 200):
    cfg = settings_store.load(db)
    user = request.state.user
    counts = {
        "emp": db.scalar(select(func.count(User.id)).where(User.role == "employee", User.is_active.is_(True))) or 0,
        "loc": db.scalar(select(func.count(Location.id)).where(Location.is_active.is_(True))) or 0,
        "pr": punches.pending_count(db, user),
        "lr": leave_requests.pending_count(db, user),
    }
    base = {"active": active, "nav_counts": counts, "now_local": local_now(cfg)}
    base.update(ctx)
    return render(request, name, base, status=status, cfg=cfg)
