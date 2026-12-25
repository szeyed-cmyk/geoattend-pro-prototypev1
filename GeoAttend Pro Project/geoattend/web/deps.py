# GeoAttend Pro - GPS geofenced attendance PWA
# Developer: Syed Abue Tayeb Al-Zeyed
"""Request dependencies: DB session, current user, role guards, client IP."""
from __future__ import annotations

from collections.abc import Iterator

from fastapi import Depends, Request
from sqlalchemy.orm import Session
from starlette.datastructures import FormData

from ..db import session_factory
from ..models import User
from ..security import remember, sessions


class LoginRequired(Exception):
    pass


class PasswordChangeRequired(Exception):
    pass


class Forbidden(Exception):
    pass


def get_db() -> Iterator[Session]:
    db = session_factory()()
    try:
        yield db
    finally:
        db.close()


def client_ip(request: Request) -> str:
    return (request.client.host if request.client else "") or "unknown"


def optional_user(request: Request, db: Session = Depends(get_db)) -> User | None:
    if hasattr(request.state, "user"):
        return request.state.user
    user = sessions.lookup(db, request.session.get("sid"))
    if user is None and request.session.get("sid"):
        request.session.pop("sid", None)
    if user is None and request.cookies.get(remember.COOKIE):
        user = _restore_remembered(request, db)
    request.state.user = user
    return user


def _restore_remembered(request: Request, db: Session) -> User | None:
    """No live session, but this browser was signed in with "Remember me": start a new session from the token."""
    found = remember.restore(db, request.cookies.get(remember.COOKIE), client_ip(request), request.headers.get("user-agent", ""))
    if found is None:
        request.state.remember_cookie = ("", 0)
        return None
    user, sid, cookie = found
    request.session["sid"] = sid
    if cookie:
        request.state.remember_cookie = cookie
    return user


def any_user(request: Request, user: User | None = Depends(optional_user)) -> User:
    """Logged-in user (password change may still be pending)."""
    if user is None:
        raise LoginRequired()
    return user


def current_user(user: User = Depends(any_user)) -> User:
    if user.must_change_password:
        raise PasswordChangeRequired()
    return user


def employee(user: User = Depends(current_user)) -> User:
    if user.role != "employee":
        raise Forbidden()
    return user


def staff(user: User = Depends(current_user)) -> User:
    if user.role not in ("admin", "manager"):
        raise Forbidden()
    return user


def admin(user: User = Depends(current_user)) -> User:
    if user.role != "admin":
        raise Forbidden()
    return user


async def form_data(request: Request) -> FormData:
    """Parsed form for sync endpoints. Endpoints that touch the database are sync (run in the thread pool),
    so a blocking database call can never stall the event loop."""
    return await request.form()
