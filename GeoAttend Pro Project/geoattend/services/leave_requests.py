# GeoAttend Pro - GPS geofenced attendance PWA
# Developer: Syed Abue Tayeb Al-Zeyed
"""1.4.0 leave requests: employees and managers ask for leave, the approver (or an admin) decides.

An approved request creates a normal Leave record in the same transaction, so the dashboard, the calendar and every
report count the days as leave. Pending, rejected and cancelled requests change nothing in the attendance.
Who may decide is defined in approvals.py.
"""
from __future__ import annotations

import datetime as dt

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..models import Leave, LeaveRequest, User, utcnow
from . import approvals
from . import attendance as att
from .settings_store import Cfg

TYPES = ("Annual", "Sick", "Casual", "Unpaid")  # the leave kinds people can ask for themselves
STATUSES = ("pending", "approved", "rejected", "cancelled")
MAX_BACK_DAYS = 31  # sick leave is often reported afterwards
MAX_AHEAD_DAYS = 366
MAX_REASON = 500
MAX_NOTE = 300


def pending_count(db: Session, actor: User) -> int:
    return count(db, actor, "pending")


def count(db: Session, actor: User, status: str) -> int:
    return int(db.scalar(select(func.count(LeaveRequest.id)).where(LeaveRequest.status == status, approvals.scope(actor, LeaveRequest.user_id))) or 0)


def queue(db: Session, actor: User, status: str, limit: int = 300) -> list[LeaveRequest]:
    """Requests this approver may decide. The oldest pending ones come first; decided ones newest first."""
    order = LeaveRequest.created_at.asc() if status == "pending" else LeaveRequest.reviewed_at.desc()
    return list(db.scalars(select(LeaveRequest).where(LeaveRequest.status == status, approvals.scope(actor, LeaveRequest.user_id))
                           .order_by(order, LeaveRequest.id).limit(limit)).all())


def own(db: Session, user: User) -> list[LeaveRequest]:
    return list(db.scalars(select(LeaveRequest).where(LeaveRequest.user_id == user.id)
                           .order_by(LeaveRequest.created_at.desc(), LeaveRequest.id.desc()).limit(50)).all())


def _on_leave(db: Session, user_id: int, start: dt.date, end: dt.date) -> bool:
    return db.scalar(select(Leave.id).where(Leave.user_id == user_id, Leave.start_date <= end, Leave.end_date >= start).limit(1)) is not None


def _dates(user: User, cfg: Cfg, start_s: str, end_s: str) -> tuple[dt.date, dt.date] | str:
    try:
        start, end = dt.date.fromisoformat(start_s.strip()), dt.date.fromisoformat(end_s.strip())
    except ValueError:
        return "err_lr_dates"
    if end < start:
        return "err_lr_dates"
    today = att.local_today(cfg)
    if (today - start).days > MAX_BACK_DAYS or (end - today).days > MAX_AHEAD_DAYS:
        return "err_lr_range"
    if user.joined_on and start < user.joined_on:
        return "err_lr_joined"
    return start, end


def submit(db: Session, user: User, cfg: Cfg, leave_type: str, start_s: str, end_s: str, reason: str) -> str | None:
    """Save a new request. Returns an error key, or None when it was saved."""
    if leave_type not in TYPES:
        return "err_lr_type"
    dates = _dates(user, cfg, start_s, end_s)
    if isinstance(dates, str):
        return dates
    start, end = dates
    reason = "".join(ch for ch in reason if ch.isprintable() or ch in "\n\t").strip()
    if not reason:
        return "err_pr_reason"
    if len(reason) > MAX_REASON:
        return "err_pr_reason_long"
    approvals.lock_person(db, user)  # two quick clicks cannot save the same days twice
    waiting = db.scalar(select(LeaveRequest.id).where(LeaveRequest.user_id == user.id, LeaveRequest.status == "pending",
                                                      LeaveRequest.start_date <= end, LeaveRequest.end_date >= start).limit(1))
    if waiting is not None or _on_leave(db, user.id, start, end):
        approvals.unlock(db)
        return "err_lr_overlap"
    db.add(LeaveRequest(user_id=user.id, approver_id=user.approver_id, leave_type=leave_type, start_date=start, end_date=end, reason=reason))
    db.commit()
    return None


def cancel(db: Session, req: LeaveRequest) -> bool:
    """The person takes back their own request. Only possible while nobody has decided it."""
    approvals.lock_person(db, req.user)
    db.refresh(req)
    if req.status != "pending":
        approvals.unlock(db)
        return False
    req.status = "cancelled"
    db.commit()
    return True


def decide(db: Session, req: LeaveRequest, actor: User, note: str, approve: bool) -> str | None:
    """Approve or reject. The caller holds approvals.lock_person, has checked can_decide and commits (with the audit entry).

    Returns an error key or None."""
    if req.status != "pending":
        return "err_lr_decided"
    if approve:
        if _on_leave(db, req.user_id, req.start_date, req.end_date):
            return "err_lr_overlap_now"
        leave = Leave(user_id=req.user_id, start_date=req.start_date, end_date=req.end_date, kind=req.leave_type,
                      note=f"Request #{req.id}, approved by {actor.full_name}"[:200])  # the reason stays private to the approvers
        db.add(leave)
        db.flush()
        req.created_leave_id = leave.id
    req.status = "approved" if approve else "rejected"
    req.approver_id, req.reviewed_by, req.reviewed_at, req.review_note = req.user.approver_id, actor.id, utcnow(), note
    return None
