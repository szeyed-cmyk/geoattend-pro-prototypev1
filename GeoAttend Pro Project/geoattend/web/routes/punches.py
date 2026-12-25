# GeoAttend Pro - GPS geofenced attendance PWA
# Developer: Syed Abue Tayeb Al-Zeyed
"""1.0.3 missed-punch requests. Employees submit and see their own requests; the assigned approver
(or any admin) sees and decides them, never the own ones (1.4.0, services/approvals.py). Every POST is CSRF protected by the router dependency."""
from __future__ import annotations

import datetime as dt

from fastapi import APIRouter, Depends, Form, Request
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ...models import PunchRequest, Tap, User
from ...services import approvals, audit, punches, settings_store
from ...services import attendance as att
from ...services.checkin import allowed_locations
from ...services.users import clean_text
from ..deps import Forbidden, client_ip, employee, get_db, staff
from ..templating import flash, render
from .common import CSRF, admin_render, redirect

router = APIRouter(dependencies=CSRF)


def _view(rows: list[PunchRequest], cfg) -> list[tuple[PunchRequest, object, object]]:
    return [(r, att.to_local(r.punch_ts, cfg.tz), att.to_local(r.decided_at, cfg.tz) if r.decided_at else None) for r in rows]


# ------------------------------------------------------------------ employee
def _emp_page(request: Request, db: Session, user: User, form: dict | None = None, error: str | None = None, status: int = 200):
    cfg = settings_store.load(db)
    now_l = att.local_now(cfg)
    rows = db.scalars(select(PunchRequest).where(PunchRequest.user_id == user.id).order_by(PunchRequest.created_at.desc()).limit(50)).all()
    return render(request, "emp_punch_requests.html", {
        "tab": "att", "back": "/app/attendance", "rows": _view(list(rows), cfg), "locs": allowed_locations(db, user),
        "today": now_l.date(), "min_date": now_l.date() - dt.timedelta(days=punches.MAX_BACK_DAYS),
        "max_back": punches.MAX_BACK_DAYS, "form": form or {}, "error": error}, status=status, cfg=cfg)


@router.get("/app/punch-requests")
def my_requests(request: Request, user: User = Depends(employee), db: Session = Depends(get_db)):
    return _emp_page(request, db, user)


@router.post("/app/punch-requests")
def submit_request(request: Request, punch_date: str = Form("", max_length=10), punch_time: str = Form("", max_length=8),
                   kind: str = Form("", max_length=8), location_id: str = Form("", max_length=12),
                   reason: str = Form("", max_length=2000), user: User = Depends(employee), db: Session = Depends(get_db)):
    cfg = settings_store.load(db)
    vals, err = punches.validate(db, user, cfg, punch_date, punch_time, kind, location_id, reason)
    form = {"punch_date": punch_date, "punch_time": punch_time, "kind": kind, "location_id": location_id, "reason": reason[:punches.MAX_REASON]}
    if err or vals is None:
        return _emp_page(request, db, user, form, err or "err_pr_datetime", status=400)
    db.add(PunchRequest(user_id=user.id, **vals))
    db.commit()
    flash(request, "ok", "msg_pr_sent")
    return redirect("/app/punch-requests")


# ------------------------------------------------------------------ admin / manager
@router.get("/admin/punch-requests")
def list_requests(request: Request, status: str = "pending", user: User = Depends(staff), db: Session = Depends(get_db)):
    cfg = settings_store.load(db)
    if status not in punches.STATUSES:
        status = "pending"
    rows = db.scalars(select(PunchRequest).where(PunchRequest.status == status, approvals.scope(user, PunchRequest.user_id))
                      .order_by(PunchRequest.created_at.desc()).limit(300)).all()
    return admin_render(request, db, "admin_punch_requests.html", {"rows": _view(list(rows), cfg), "status": status,
                                                                  "pending": punches.pending_count(db, user), "stats": _stats(db, cfg, user),
                                                                  "today_rows": _today_rows(db, cfg)}, "pr")


def _stats(db: Session, cfg: settings_store.Cfg, user: User) -> dict:
    """Numbers for the KPI cards, for the requests this approver may see: decisions this month (company time zone) and the average time to a decision."""
    first = att.local_today(cfg).replace(day=1)
    since = dt.datetime.combine(first, dt.time(), cfg.tz).astimezone(dt.UTC).replace(tzinfo=None)
    mine = approvals.scope(user, PunchRequest.user_id)
    rows = db.execute(select(PunchRequest.status, PunchRequest.created_at, PunchRequest.decided_at)
                      .where(PunchRequest.status != "pending", PunchRequest.decided_at >= since, mine)).all()
    hours = [(d - c).total_seconds() / 3600 for _, c, d in rows if d and d >= c]
    totals = dict(db.execute(select(PunchRequest.status, func.count()).where(mine).group_by(PunchRequest.status)).all())
    return {"approved": sum(s == "approved" for s, _, _ in rows), "rejected": sum(s == "rejected" for s, _, _ in rows),
            "avg_hours": sum(hours) / len(hours) if hours else None,
            "approved_all": totals.get("approved", 0), "rejected_all": totals.get("rejected", 0)}


def _today_rows(db: Session, cfg: settings_store.Cfg, limit: int = 10) -> list[dict]:
    """Latest people who tapped today, with the distance and accuracy of their first tap."""
    ov = att.today_overview(db, cfg)
    seen = [(e, r) for e, r, _ in ov["rows"] if r.count]
    seen.sort(key=lambda x: x[1].last_local, reverse=True)
    first: dict[int, Tap] = {}
    for tp in db.scalars(select(Tap).where(Tap.local_date == ov["today"], Tap.user_id.in_([e.id for e, _ in seen[:limit]])).order_by(Tap.ts)).all():
        first.setdefault(tp.user_id, tp)
    out = []
    for e, r in seen[:limit]:
        tp = first.get(e.id)
        if tp is not None:
            out.append({"user": e, "res": r, "office": tp.location.name if tp.location else "-", "distance": tp.distance_m,
                        "accuracy": tp.accuracy, "low": bool(tp.low_accuracy), "manual": tp.user_agent.startswith("manual")})
    return out


def _decide(request: Request, rid: int, note: str, user: User, db: Session, approve: bool):
    req = db.get(PunchRequest, rid)
    if req is None:
        flash(request, "error", "err_pr_not_found")
        return redirect("/admin/punch-requests")
    approvals.lock_person(db, req.user)
    db.refresh(req)
    if not approvals.can_decide(user, req.user):
        approvals.unlock(db)
        raise Forbidden()
    note = clean_text(note.replace("\n", " "), punches.MAX_NOTE)
    ok = punches.approve(db, req, user, note) if approve else punches.reject(db, req, user, note)
    if not ok:
        approvals.unlock(db)
        flash(request, "error", "err_pr_decided")
        return redirect("/admin/punch-requests?status=" + req.status)
    audit.record(db, user, "punch_request_approved" if approve else "punch_request_rejected", req.user.username,
                 f"{req.punch_date} {req.kind} request #{req.id}" + (f"; note: {note}" if note else ""), client_ip(request))
    flash(request, "ok", "msg_pr_approved" if approve else "msg_pr_rejected")
    return redirect("/admin/punch-requests")


@router.post("/admin/punch-requests/{rid}/approve")
def approve_request(request: Request, rid: int, note: str = Form("", max_length=1000), user: User = Depends(staff), db: Session = Depends(get_db)):
    return _decide(request, rid, note, user, db, True)


@router.post("/admin/punch-requests/{rid}/reject")
def reject_request(request: Request, rid: int, note: str = Form("", max_length=1000), user: User = Depends(staff), db: Session = Depends(get_db)):
    return _decide(request, rid, note, user, db, False)
