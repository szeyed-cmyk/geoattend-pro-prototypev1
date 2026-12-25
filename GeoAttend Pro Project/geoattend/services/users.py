# GeoAttend Pro - GPS geofenced attendance PWA
# Developer: Syed Abue Tayeb Al-Zeyed
"""Create / update users, password resets and device resets."""
from __future__ import annotations

import datetime as dt
import re
import unicodedata

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..models import ROLES, Location, User, utcnow
from ..security.passwords import hash_password, policy_errors
from ..security.sessions import revoke_all

MAX_USERNAME = 100
CODE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_/-]{0,31}$")


def clean_text(v: object, n: int) -> str:
    s = "" if v is None else str(v)
    s = "".join(ch for ch in s if ch.isprintable()).strip()
    return s[:n]


def normalize_username(v: object) -> str:
    """The stored form of a username: trimmed, lower case, one Unicode form. Any other text is allowed (1.3.0).

    Not shortened here, so username_errors can report a name that is too long instead of cutting it silently."""
    return unicodedata.normalize("NFC", clean_text(v, 400)).lower().strip()


def username_errors(username: str) -> list[str]:
    """Rules for a new or changed username that went through normalize_username."""
    if not username:
        return ["err_username_required"]
    if len(username) > MAX_USERNAME:
        return ["err_username_length"]
    if username.startswith("demo.") and get_settings().demo_mode:  # these names belong to the sample accounts
        return ["err_username_reserved"]
    return []


def validate_user_fields(db: Session, *, username: str, code: str, full_name: str, role: str,
                         existing: User | None = None) -> list[str]:
    errs = []
    if not full_name:
        errs.append("err_name_required")
    name_errs = username_errors(username) if existing is None or existing.username != username else []
    if name_errs:
        errs += name_errs
    else:
        other = db.scalar(select(User).where(func.lower(User.username) == username))
        if other is not None and (existing is None or other.id != existing.id):
            errs.append("err_username_taken")
    if code:
        if not CODE_RE.match(code):
            errs.append("err_code_format")
        else:
            other = db.scalar(select(User).where(User.employee_code == code))
            if other is not None and (existing is None or other.id != existing.id):
                errs.append("err_code_taken")
    if role not in ROLES:
        errs.append("err_role")
    return errs


def create_user(db: Session, *, username: str, full_name: str, password: str, role: str = "employee", code: str = "",
                department: str = "", designation: str = "", location_ids: list[int] | None = None,
                all_locations: bool = False, joined_on: dt.date | None = None, must_change: bool = True,
                is_demo: bool = False, commit: bool = True, check_password: bool = True, approver_id: int | None = None) -> tuple[User | None, list[str]]:
    username = normalize_username(username)
    code = clean_text(code, 32)
    full_name = clean_text(full_name, 120)
    errs = validate_user_fields(db, username=username, code=code, full_name=full_name, role=role) if not is_demo else []
    if check_password:
        errs += policy_errors(password)
    if errs:
        return None, errs
    u = User(username=username, full_name=full_name, role=role, employee_code=code or None,
             department=clean_text(department, 80), designation=clean_text(designation, 80),
             password_hash=hash_password(password), must_change_password=must_change, all_locations=all_locations,
             joined_on=joined_on, is_demo=is_demo, approver_id=approver_id, password_changed_at=None if must_change else utcnow())
    if location_ids:
        u.locations = list(db.scalars(select(Location).where(Location.id.in_(location_ids))).all())
    db.add(u)
    if commit:
        db.commit()
    return u, []


def set_locations(db: Session, user: User, location_ids: list[int]) -> None:
    user.locations = list(db.scalars(select(Location).where(Location.id.in_(location_ids))).all()) if location_ids else []


def admin_reset_password(db: Session, user: User, new_password: str) -> list[str]:
    errs = policy_errors(new_password)
    if errs:
        return errs
    user.password_hash = hash_password(new_password)
    user.must_change_password = True
    user.failed_logins = 0
    user.locked_until = None
    db.commit()
    revoke_all(db, user.id)  # log out everywhere
    return []


def change_own_password(db: Session, user: User, new_password: str, keep_session: str | None) -> None:
    user.password_hash = hash_password(new_password)
    user.must_change_password = False
    user.password_changed_at = utcnow()
    db.commit()
    revoke_all(db, user.id, keep_raw=keep_session)


def reset_device(db: Session, user: User) -> None:
    user.device_hash = None
    user.device_bound_at = None
    db.commit()


def unlock(db: Session, user: User) -> None:
    user.failed_logins = 0
    user.locked_until = None
    db.commit()
