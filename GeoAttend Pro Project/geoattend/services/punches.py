# GeoAttend Pro - GPS geofenced attendance PWA
# Developer: Syed Abue Tayeb Al-Zeyed
"""1.0.3 missed-punch requests: an employee asks for a forgotten check-in / check-out; the approver or an admin decides
(since 1.4.0, see approvals.py).

All validation is server-side. An approved request is saved as a normal Tap at the requested time, so attendance
and every report count it exactly like a real tap. The tap is marked manual in Tap.flag_reason
("Manual <check-in|check-out>, approved by <name>") and carries no GPS reading (office coordinates, accuracy 0).
Pending or rejected requests never create a tap.
"""
from __future__ import annotations

import datetime as dt

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..models import PunchRequest, Tap, User, utcnow
from . import approvals
from . import attendance as att
from .checkin import allowed_locations
from .settings_store import Cfg

MAX_BACK_DAYS = 31  # requests older than this are refused
MAX_REASON = 500
MAX_NOTE = 300
KINDS = ("in", "out")
STATUSES = ("pending", "approved", "rejected")
MANUAL_PREFIX = "Manual "


def pending_count(db: Session, actor: User) -> int:
    return int(db.scalar(select(func.count(PunchRequest.id)).where(PunchRequest.status == "pending", approvals.scope(actor, PunchRequest.user_id))) or 0)


def local_ts(req: PunchRequest, cfg: Cfg) -> dt.datetime:
    return att.to_local(req.punch_ts, cfg.tz)


def validate(db: Session, user: User, cfg: Cfg, day_s: str, time_s: str, kind: str, loc_s: str, reason: str,
             ) -> tuple[dict | None, str | None]:
    """Returns (values, None) or (None, error key)."""
    try:
        day = dt.date.fromisoformat(day_s.strip())
        tm = dt.time.fromisoformat(time_s.strip()[:5])
    except ValueError:
        return None, "err_pr_datetime"
    if kind not in KINDS:
        return None, "err_pr_kind"
    now_l = att.local_now(cfg)
    today = now_l.date()
    if day > today or (today - day).days > MAX_BACK_DAYS:
        return None, "err_pr_date_range"
    if user.joined_on and day < user.joined_on:
        return None, "err_pr_date_range"
    local = dt.datetime.combine(day, tm.replace(second=0, microsecond=0), tzinfo=cfg.tz)
    if local > now_l:
        return None, "err_pr_future"
    try:
        loc_id = int(loc_s)
    except ValueError:
        return None, "err_pr_office"
    loc = next((x for x in allowed_locations(db, user) if x.id == loc_id), None)
    if loc is None:
        return None, "err_pr_office"
    reason = "".join(ch for ch in reason if ch.isprintable() or ch in "\n\t").strip()
    if not reason:
        return None, "err_pr_reason"
    if len(reason) > MAX_REASON:
        return None, "err_pr_reason_long"
    dup = db.scalar(select(PunchRequest.id).where(PunchRequest.user_id == user.id, PunchRequest.punch_date == day,
                                                  PunchRequest.kind == kind, PunchRequest.status == "pending"))
    if dup:
        return None, "err_pr_duplicate"
    utc = local.astimezone(dt.UTC).replace(tzinfo=None)
    return {"punch_date": day, "punch_ts": utc, "kind": kind, "location_id": loc.id, "reason": reason}, None


def approve(db: Session, req: PunchRequest, admin: User, note: str) -> bool:
    """Create the tap and mark the request approved. Returns False if it was already decided."""
    if req.status != "pending":
        return False
    label = "check-in" if req.kind == "in" else "check-out"
    loc = req.location
    tap = Tap(user_id=req.user_id, location_id=req.location_id, ts=req.punch_ts, local_date=req.punch_date,
              lat=round(loc.lat, 6) if loc else 0.0, lng=round(loc.lng, 6) if loc else 0.0, accuracy=0, distance_m=0,
              simulated=False, flagged=False, low_accuracy=False,
              flag_reason=f"{MANUAL_PREFIX}{label}, approved by {admin.username}"[:120],
              ip="", user_agent="manual (approved punch request)")
    db.add(tap)
    db.flush()
    req.status, req.tap_id, req.decided_by, req.decided_at = "approved", tap.id, admin.id, utcnow()
    req.admin_note = note
    db.commit()
    return True


def reject(db: Session, req: PunchRequest, admin: User, note: str) -> bool:
    if req.status != "pending":
        return False
    req.status, req.decided_by, req.decided_at, req.admin_note = "rejected", admin.id, utcnow(), note
    db.commit()
    return True
