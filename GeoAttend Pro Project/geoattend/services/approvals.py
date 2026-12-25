# GeoAttend Pro - GPS geofenced attendance PWA
# Developer: Syed Abue Tayeb Al-Zeyed
"""1.4.0 approvers: who may decide a person's leave and punch requests.

Every employee and manager can have one approver (users.approver_id): an active manager or admin, never the person.
- the assigned approver sees and decides the requests of the people assigned to them
- every admin can decide for everyone (fallback when no approver is set or the approver is away)
- nobody decides their own request, whatever the role
All routes ask can_decide(), so there is only one place with this rule.
"""
from __future__ import annotations

from sqlalchemy import ColumnElement, false, func, select, update
from sqlalchemy.orm import Session

from ..models import User

APPROVER_ROLES = ("admin", "manager")


def eligible(db: Session, exclude_id: int | None = None) -> list[User]:
    """Active admins and managers, admins first. exclude_id: the person the approver is for."""
    q = select(User).where(User.role.in_(APPROVER_ROLES), User.is_active.is_(True))
    if exclude_id is not None:
        q = q.where(User.id != exclude_id)
    return list(db.scalars(q.order_by(User.role, User.full_name)).all())


def check(db: Session, value: str, role: str, person_id: int | None) -> tuple[int | None, str | None]:
    """A submitted approver -> (approver id or None, error key or None). Admins never have an approver."""
    if role == "admin" or not value:
        return None, None
    if not (value.isascii() and value.isdigit() and len(value) <= 10):
        return None, "err_approver"
    approver_id = int(value)
    if approver_id == person_id:
        return None, "err_approver_self"
    if not any(u.id == approver_id for u in eligible(db)):
        return None, "err_approver"
    return approver_id, None


def release(db: Session, user_id: int) -> int:
    """Someone can no longer approve (deactivated or now an employee): their people go back to the admins."""
    done = db.execute(update(User).where(User.approver_id == user_id).values(approver_id=None))
    return int(done.rowcount or 0)  # type: ignore[attr-defined]


def can_decide(actor: User, person: User) -> bool:
    if actor.id == person.id or not actor.is_active:
        return False
    return actor.role == "admin" or (actor.role == "manager" and person.approver_id == actor.id)


def scope(actor: User, user_id_column) -> ColumnElement[bool]:
    """SQL form of can_decide: only the requests this person may see in the approval queues."""
    if actor.role == "admin":
        return user_id_column != actor.id
    if actor.role == "manager":
        return user_id_column.in_(select(User.id).where(User.approver_id == actor.id, User.id != actor.id))
    return false()


def lock_person(db: Session, person: User) -> None:
    """Serialise changes to one person's requests until the commit, and read the current approver.

    An UPDATE that changes nothing takes the row lock on PostgreSQL and the write lock on SQLite."""
    db.execute(update(User).where(User.id == person.id).values(approver_id=User.approver_id).execution_options(synchronize_session=False))
    db.refresh(person)


def unlock(db: Session) -> None:
    """End a lock when there is nothing to save. A rollback would expire the signed-in user, which the page still needs."""
    db.commit()


def without_approver(db: Session) -> int:
    return int(db.scalar(select(func.count(User.id)).where(User.is_active.is_(True), User.role != "admin", User.approver_id.is_(None))) or 0)
