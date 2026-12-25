# GeoAttend Pro - GPS geofenced attendance PWA
# Developer: Syed Abue Tayeb Al-Zeyed
""""Remember me": opt-in 30-day sign-in with a rotating, server-side, hashed token.

* The browser holds only a random token (HttpOnly cookie). No username, password or user id is ever stored in it.
* The database keeps a SHA-256 of the token, so a leaked database cannot be used to sign in.
* The token is used only when the normal short session is gone (browser restarted, idle timeout). Each use replaces it
  with a new one. Replaying an old token after the short grace period revokes the remembered sign-in.
* The end date is fixed at sign-in (REMEMBER_ME_DAYS, 30 by default). Sign out, a password change or reset, a role change,
  deactivation and "Sign out everywhere" all delete it.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import secrets

from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from ..config import get_settings
from ..models import RememberToken, User, UserSession, utcnow

COOKIE = "ga_remember"
GRACE_S = 120  # two tabs reopened together may both send the token that was just replaced
MAX_PER_USER = 10


def _h(raw: str) -> str:
    return hashlib.sha256(raw.encode()).hexdigest()


def _split(raw: str | None) -> tuple[str, str] | None:
    if not raw or not isinstance(raw, str) or len(raw) > 120 or raw.count(".") != 1:
        return None
    selector, validator = raw.split(".")
    return (selector, validator) if len(selector) == 32 and len(validator) >= 40 else None


def _seconds_left(row: RememberToken) -> int:
    return max(0, int((row.expires_at - utcnow()).total_seconds()))


def issue(db: Session, user: User, session_raw: str, ip: str, ua: str) -> tuple[str, int]:
    """Create a remembered sign-in. Returns (cookie value, max-age in seconds)."""
    selector, validator = secrets.token_hex(16), secrets.token_urlsafe(32)
    now = utcnow()
    days = max(1, get_settings().remember_me_days)
    db.add(RememberToken(id=selector, token_hash=_h(validator), prev_hash="", user_id=user.id, session_id=_h(session_raw),
                         created_at=now, rotated_at=now, expires_at=now + dt.timedelta(days=days), ip=ip[:64], user_agent=ua[:160]))
    db.commit()
    old = db.scalars(select(RememberToken.id).where(RememberToken.user_id == user.id)
                     .order_by(RememberToken.created_at.desc()).offset(MAX_PER_USER)).all()
    if old:
        db.execute(delete(RememberToken).where(RememberToken.id.in_(old)))
        db.commit()
    return f"{selector}.{validator}", days * 86400


def restore(db: Session, raw: str | None, ip: str, ua: str) -> tuple[User, str, tuple[str, int] | None] | None:
    """Sign in again from a remembered token.

    Returns (user, new session id, new cookie or None when another tab already received it), or None if not valid."""
    from .sessions import create_session

    parts = _split(raw)
    if parts is None:
        return None
    selector, validator = parts
    row = db.get(RememberToken, selector, populate_existing=True)
    if row is None:
        return None
    now = utcnow()
    given = _h(validator)
    current = secrets.compare_digest(row.token_hash, given)
    if not current:
        in_grace = bool(row.prev_hash) and secrets.compare_digest(row.prev_hash, given) and (now - row.rotated_at).total_seconds() <= GRACE_S
        if not in_grace:
            _revoke_row(db, row)  # guessed, or an old token used again: end this remembered sign-in
            return None
    user = db.get(User, row.user_id)
    if user is None or not user.is_active or (user.is_demo and not get_settings().demo_mode) or now >= row.expires_at:
        _revoke_row(db, row)
        return None
    cookie = None
    if current:
        fresh = secrets.token_urlsafe(32)
        won = db.execute(update(RememberToken).where(RememberToken.id == selector, RememberToken.token_hash == given)
                         .values(token_hash=_h(fresh), prev_hash=given, rotated_at=now)).rowcount
        db.commit()
        if won:
            cookie = (f"{selector}.{fresh}", _seconds_left(row))
    sid = create_session(db, user, ip, ua)
    if cookie:
        old_sid = row.session_id
        db.execute(update(RememberToken).where(RememberToken.id == selector).values(session_id=_h(sid)))
        db.execute(delete(UserSession).where(UserSession.id == old_sid))  # the expired session it replaces
        db.commit()
    return user, sid, cookie


def belongs_to(db: Session, raw: str | None, user_id: int) -> bool:
    """True if this browser holds a valid remembered sign-in of this user."""
    parts = _split(raw)
    row = db.get(RememberToken, parts[0]) if parts else None
    return bool(row and parts and row.user_id == user_id and row.expires_at > utcnow()
                and secrets.compare_digest(row.token_hash, _h(parts[1])))


def _revoke_row(db: Session, row: RememberToken) -> None:
    db.execute(delete(UserSession).where(UserSession.id == row.session_id))
    db.execute(delete(RememberToken).where(RememberToken.id == row.id))
    db.commit()


def revoke(db: Session, raw: str | None) -> None:
    """Sign out: delete the remembered sign-in this browser holds."""
    parts = _split(raw)
    row = db.get(RememberToken, parts[0]) if parts else None
    if row is not None and parts and _h(parts[1]) in (row.token_hash, row.prev_hash):
        _revoke_row(db, row)
