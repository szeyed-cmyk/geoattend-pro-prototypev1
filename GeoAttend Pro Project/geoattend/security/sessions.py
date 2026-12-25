# GeoAttend Pro - GPS geofenced attendance PWA
# Developer: Syed Abue Tayeb Al-Zeyed
"""Server-side login sessions.

The signed session cookie only carries a random session id; the database row (keyed by its SHA-256) decides whether
the login is still valid. That gives real logout, idle + absolute timeouts and "log out everywhere".
The cookie itself has no Max-Age, so it ends with the browser session; staying signed in is opt-in (see remember.py).
"""
from __future__ import annotations

import datetime as dt
import hashlib
import secrets

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..models import RememberToken, User, UserSession, utcnow


def _h(raw: str) -> str:
    return hashlib.sha256(raw.encode()).hexdigest()


def create_session(db: Session, user: User, ip: str, ua: str) -> str:
    s = get_settings()
    raw = secrets.token_urlsafe(32)
    life = dt.timedelta(hours=s.admin_session_hours if user.is_staff else s.employee_session_hours)
    now = utcnow()
    db.add(UserSession(id=_h(raw), user_id=user.id, created_at=now, last_seen=now, expires_at=now + life, ip=ip[:64], user_agent=ua[:160]))
    db.commit()
    return raw


def lookup(db: Session, raw: str | None) -> User | None:
    if not raw or not isinstance(raw, str) or len(raw) > 100:
        return None
    s = get_settings()
    row = db.get(UserSession, _h(raw))
    if row is None:
        return None
    now = utcnow()
    user = db.get(User, row.user_id)
    idle = dt.timedelta(minutes=s.idle_minutes_admin if (user and user.is_staff) else s.idle_minutes_employee)
    if user is None or not user.is_active or now >= row.expires_at or now - row.last_seen > idle:
        db.delete(row)
        db.commit()
        return None
    if (now - row.last_seen).total_seconds() > 60:
        row.last_seen = now
        db.commit()
    return user


def revoke(db: Session, raw: str | None) -> None:
    if raw and isinstance(raw, str):
        db.execute(delete(UserSession).where(UserSession.id == _h(raw)))
        db.commit()


def revoke_all(db: Session, user_id: int, keep_raw: str | None = None) -> int:
    q = delete(UserSession).where(UserSession.user_id == user_id)
    if keep_raw:
        q = q.where(UserSession.id != _h(keep_raw))
    n = db.execute(q).rowcount or 0
    db.execute(delete(RememberToken).where(RememberToken.user_id == user_id))
    db.commit()
    return n


def active_count(db: Session, user_id: int) -> int:
    return len(db.scalars(select(UserSession.id).where(UserSession.user_id == user_id, UserSession.expires_at > utcnow())).all())


def purge_expired(db: Session) -> None:
    db.execute(delete(UserSession).where(UserSession.expires_at < utcnow()))
    db.execute(delete(RememberToken).where(RememberToken.expires_at < utcnow()))
    db.commit()
