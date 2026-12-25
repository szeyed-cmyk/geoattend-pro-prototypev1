# GeoAttend Pro - GPS geofenced attendance PWA
# Developer: Syed Abue Tayeb Al-Zeyed
"""Start-up: migrations, optional first admin from ADMIN_PASSWORD, demo data.

1.0.3: no default admin password is generated any more. When ADMIN_PASSWORD is empty (normal mode), the first admin
chooses the username and password on the one-time /setup page (see bootstrap.create_first_admin)."""
from __future__ import annotations

import logging
import threading

from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError

from .config import get_settings
from .db import session_factory
from .migrations import run_migrations
from .models import User
from .security.passwords import hash_password

log = logging.getLogger("geoattend")


def ensure_admin() -> str:
    s = get_settings()
    with session_factory()() as db:
        if db.scalar(select(User).where(User.role == "admin", User.is_demo.is_(False))) is not None:
            return "exists"
        if not s.admin_password:
            if not s.demo_mode:
                log.info("no admin account yet - open the app in a browser to create the admin password on the setup page")
            return "missing"
        from .services.users import MAX_USERNAME, normalize_username

        uname = normalize_username(s.admin_username)[:MAX_USERNAME] or "admin"
        if db.scalar(select(User).where(User.username == uname)) is not None:
            return "taken"
        db.add(User(username=uname, full_name="Administrator", role="admin", password_hash=hash_password(s.admin_password),
                    must_change_password=True, all_locations=True))
        db.commit()
        log.info("created the first admin account '%s' (password change required at first login)", uname)
        return "created"


SETUP_LOCK = threading.Lock()


def _usable_admin(db) -> bool:
    return db.scalar(select(User.id).where(User.role == "admin", User.is_demo.is_(False), User.is_active.is_(True),
                                          User.password_hash != "")) is not None  # nosec B105  # compares with an empty value


def setup_needed() -> bool:
    """True in normal mode while no active real admin with a password exists (first launch)."""
    if get_settings().demo_mode:
        return False
    with session_factory()() as db:
        return not _usable_admin(db)


def create_first_admin(username: str, full_name: str, password: str, ip: str = "") -> tuple[User | None, str]:
    """Create (or activate) the first admin from the setup page. Returns (user, error key).

    Race-safe: a process lock plus a write lock taken before the re-check (SQLite BEGIN IMMEDIATE, Postgres table lock),
    so two simultaneous submissions can never create two first admins."""
    from .models import AuditLog
    from .security.passwords import hash_password as _hash

    with SETUP_LOCK, session_factory()() as db:
        bind = db.get_bind()
        if bind.dialect.name == "sqlite":
            db.commit()
            db.connection().exec_driver_sql("BEGIN IMMEDIATE")
        else:  # pragma: no cover - needs a Postgres server
            db.execute(text("LOCK TABLE users IN SHARE ROW EXCLUSIVE MODE"))
        if _usable_admin(db):
            db.rollback()
            return None, "closed"
        existing = db.scalar(select(User).where(func.lower(User.username) == username))
        if existing is not None:
            if existing.is_demo or existing.role != "admin":
                db.rollback()
                return None, "err_username_taken"
            user = existing  # an inactive admin left over: activate it with the new password
            user.full_name = full_name
        else:
            user = User(username=username, role="admin")
            user.full_name = full_name
            db.add(user)
        user.password_hash = _hash(password)
        user.must_change_password = False
        user.is_active = True
        user.all_locations = True
        user.failed_logins = 0
        user.locked_until = None
        db.flush()
        db.add(AuditLog(actor_id=user.id, actor_name=user.full_name[:120], action="setup_admin_created",
                        target=user.username, detail="first admin created on the setup page", ip=ip[:64]))
        try:
            db.commit()
        except IntegrityError:
            db.rollback()
            return None, "closed"
        db.refresh(user)
        db.expunge(user)
        log.info("first admin account '%s' created on the setup page", user.username)
        return user, ""


def init_data() -> None:
    s = get_settings()
    run_migrations()
    ensure_admin()
    from .services import housekeeping

    with session_factory()() as db:
        housekeeping.maybe_run(db)
    if s.demo_mode:
        from .services import demo

        with session_factory()() as db:
            demo.seed(db)
