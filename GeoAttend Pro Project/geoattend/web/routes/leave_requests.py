# GeoAttend Pro - GPS geofenced attendance PWA
# Developer: Syed Abue Tayeb Al-Zeyed
"""1.4.0 leave requests. Employees apply in the phone app, managers under "My leave"; both see only their own requests.
Approvers decide in Leave & holidays. Every POST is CSRF protected by the router dependency."""
from __future__ import annotations

import datetime as dt

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from sqlalchemy.orm import Session

from ...models import LeaveRequest, User
from ...security.ratelimit import limiter
from ...services import approvals, audit, leave_requests, settings_store
from ...services import attendance as att
from ...services.users import clean_text
from ..deps import Forbidden, client_ip, employee, get_db, staff
from ..templating import flash, render
from .common import CSRF, admin_render, redirect

router = APIRouter(dependencies=CSRF)
EMP_URL, STAFF_URL, QUEUE_URL = "/app/leave-requests", "/admin/my-leave", "/admin/leaves"
SEND_LIMIT, SEND_WINDOW = 30, 600  # new requests per person in 10 minutes


# ------------------------------------------------------------------ own requests
def _own_page(request: Request, db: Session, user: User, form: dict | None = None, error: str | None = None, status: int = 200):
    cfg = settings_store.load(db)
    today = att.local_today(cfg)
    ctx = {"reqs": leave_requests.own(db, user), "types": leave_requests.TYPES, "form": form or {}, "error": error, "today": today,
           "min_date": today - dt.timedelta(days=leave_requests.MAX_BACK_DAYS), "max_date": today + dt.timedelta(days=leave_requests.MAX_AHEAD_DAYS),
           "max_back": leave_requests.MAX_BACK_DAYS}
    if user.role == "employee":
        return render(request, "emp_leave_requests.html", {**ctx, "tab": "leave", "action": EMP_URL}, status=status, cfg=cfg)
    return admin_render(request, db, "admin_my_leave.html", {**ctx, "action": STAFF_URL}, "myleave", status)


def _submit(request: Request, db: Session, user: User, url: str, form: dict):
    if not limiter.hit(f"leave-request:{user.id}", SEND_LIMIT, SEND_WINDOW):
        return _own_page(request, db, user, {**form, "reason": form["reason"][:leave_requests.MAX_REASON]}, "too_many_attempts", 429)
    error = leave_requests.submit(db, user, settings_store.load(db), form["leave_type"], form["start_date"], form["end_date"], form["reason"])
    if error:
        return _own_page(request, db, user, {**form, "reason": form["reason"][:leave_requests.MAX_REASON]}, error, 400)
    flash(request, "ok", "msg_lr_sent")
    return redirect(url)


def _cancel(request: Request, db: Session, user: User, url: str, rid: int):
    req = db.get(LeaveRequest, rid)
    if req is None or req.user_id != user.id:  # someone else's request looks the same as one that does not exist
        raise HTTPException(404)
    done = leave_requests.cancel(db, req)
    flash(request, "ok" if done else "error", "msg_lr_cancelled" if done else "err_lr_decided")
    return redirect(url)


@router.get("/app/leave-requests")
def my_requests(request: Request, user: User = Depends(employee), db: Session = Depends(get_db)):
    return _own_page(request, db, user)


@router.post("/app/leave-requests")
def submit_request(request: Request, leave_type: str = Form("", max_length=40), start_date: str = Form("", max_length=10),
                   end_date: str = Form("", max_length=10), reason: str = Form("", max_length=2000), user: User = Depends(employee),
                   db: Session = Depends(get_db)):
    return _submit(request, db, user, EMP_URL, {"leave_type": leave_type, "start_date": start_date, "end_date": end_date, "reason": reason})


@router.post("/app/leave-requests/{rid}/cancel")
def cancel_request(request: Request, rid: int, user: User = Depends(employee), db: Session = Depends(get_db)):
    return _cancel(request, db, user, EMP_URL, rid)


@router.get("/admin/my-leave")
def my_leave(request: Request, user: User = Depends(staff), db: Session = Depends(get_db)):
    if user.role == "admin":  # admins have no approver; they record leave directly
        return redirect(QUEUE_URL)
    return _own_page(request, db, user)


def _manager_only(user: User) -> None:
    if user.role != "manager":
        raise Forbidden()


@router.post("/admin/my-leave")
def submit_my_leave(request: Request, leave_type: str = Form("", max_length=40), start_date: str = Form("", max_length=10),
                    end_date: str = Form("", max_length=10), reason: str = Form("", max_length=2000), user: User = Depends(staff),
                    db: Session = Depends(get_db)):
    _manager_only(user)
    return _submit(request, db, user, STAFF_URL, {"leave_type": leave_type, "start_date": start_date, "end_date": end_date, "reason": reason})


@router.post("/admin/my-leave/{rid}/cancel")
def cancel_my_leave(request: Request, rid: int, user: User = Depends(staff), db: Session = Depends(get_db)):
    _manager_only(user)
    return _cancel(request, db, user, STAFF_URL, rid)


# ------------------------------------------------------------------ approver
@router.get("/admin/leave-requests")
def requests_page(user: User = Depends(staff)):
    return redirect(QUEUE_URL)


def _decide(request: Request, rid: int, note: str, user: User, db: Session, approve: bool):
    req = db.get(LeaveRequest, rid)
    if req is None:
        flash(request, "error", "err_lr_not_found")
        return redirect(QUEUE_URL)
    approvals.lock_person(db, req.user)
    db.refresh(req)
    if not approvals.can_decide(user, req.user):
        approvals.unlock(db)
        raise Forbidden()
    note = clean_text(note.replace("\n", " "), leave_requests.MAX_NOTE)
    error = leave_requests.decide(db, req, user, note, approve)
    if error:
        approvals.unlock(db)
        flash(request, "error", error)
        return redirect(QUEUE_URL)
    audit.record(db, user, "leave_request_approved" if approve else "leave_request_rejected", req.user.username,
                 f"{req.start_date}..{req.end_date} {req.leave_type} request #{req.id}" + (f"; note: {note}" if note else ""), client_ip(request))
    flash(request, "ok", "msg_lr_approved" if approve else "msg_lr_rejected")
    return redirect(QUEUE_URL)


@router.post("/admin/leave-requests/{rid}/approve")
def approve_request(request: Request, rid: int, note: str = Form("", max_length=1000), user: User = Depends(staff), db: Session = Depends(get_db)):
    return _decide(request, rid, note, user, db, True)


@router.post("/admin/leave-requests/{rid}/reject")
def reject_request(request: Request, rid: int, note: str = Form("", max_length=1000), user: User = Depends(staff), db: Session = Depends(get_db)):
    return _decide(request, rid, note, user, db, False)
