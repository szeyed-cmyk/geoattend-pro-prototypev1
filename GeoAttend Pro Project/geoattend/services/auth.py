# GeoAttend Pro - GPS geofenced attendance PWA
# Developer: Syed Abue Tayeb Al-Zeyed
"""Login: argon2 verification, per-IP and per-account rate limits, account lockout."""
from __future__ import annotations

import datetime as dt

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..models import User, utcnow
from ..security.passwords import hash_password, needs_rehash, verify_password
from ..security.ratelimit import limiter
from .users import normalize_username

MAX_FAILS = 5
LOCK_MINUTES = 15
IP_LIMIT = (20, 600)
USER_LIMIT = (10, 600)


def find_user(db: Session, username: str) -> User | None:
    username = normalize_username(username)
    if not username:
        return None
    return db.scalar(select(User).where(func.lower(User.username) == username))


def authenticate(db: Session, username: str, password: str, ip: str) -> tuple[User | None, str]:
    """Return (user, "") on success or (None, error_key)."""
    if not limiter.hit("login-ip:" + ip, *IP_LIMIT):
        return None, "too_many_attempts"
    uname = normalize_username(username)
    if not limiter.hit("login-user:" + uname, *USER_LIMIT):
        return None, "too_many_attempts"
    password = (password or "")[:256]
    user = find_user(db, uname)
    now = utcnow()
    if user is not None and user.locked_until and user.locked_until > now:
        verify_password(None, password)
        return None, "account_locked"
    ok = verify_password(user.password_hash if user else None, password)
    if user is None or not ok:
        if user is not None:
            user.failed_logins = (user.failed_logins or 0) + 1
            if user.failed_logins >= MAX_FAILS:
                user.locked_until = now + dt.timedelta(minutes=LOCK_MINUTES)
                user.failed_logins = 0
            db.commit()
        return None, "bad_credentials"
    if not user.is_active or (user.is_demo and not get_settings().demo_mode):
        return None, "bad_credentials"
    user.failed_logins = 0
    user.locked_until = None
    user.last_login_at = now
    if needs_rehash(user.password_hash):  # pragma: no cover - only after parameter changes
        user.password_hash = hash_password(password)
    db.commit()
    return user, ""
