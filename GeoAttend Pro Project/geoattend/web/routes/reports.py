# GeoAttend Pro - GPS geofenced attendance PWA
# Developer: Syed Abue Tayeb Al-Zeyed
"""Reports: on-screen preview and streaming Excel download (admin + manager)."""
from __future__ import annotations

import datetime as dt

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from ...models import Location, User
from ...security.ratelimit import limiter
from ...services import attendance as att
from ...services import audit, reports, settings_store
from ..deps import client_ip, get_db, staff
from ..templating import lang_for, make_helpers
from .common import CSRF, admin_render

router = APIRouter(prefix="/admin/reports", dependencies=CSRF)
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def _d(s: str | None, default: dt.date) -> dt.date:
    try:
        return dt.date.fromisoformat(s) if s else default
    except ValueError:
        return default


def build(db: Session, request: Request, params: dict) -> tuple[reports.Report | None, list[str], dict]:
    cfg = settings_store.load(db)
    t = make_helpers(lang_for(request, cfg))["t"]
    today = att.local_today(cfg)
    kind = params.get("type") or "daily"
    if kind not in reports.REPORT_TYPES:
        kind = "daily"
    errors: list[str] = []
    day = _d(params.get("date"), today)
    month = params.get("month") or today.strftime("%Y-%m")
    start = _d(params.get("start"), today.replace(day=1))
    end = _d(params.get("end"), today)
    norm = {"type": kind, "date": day.isoformat(), "month": month, "start": start.isoformat(), "end": end.isoformat(),
            "employee": (params.get("employee") or "")[:100], "location": params.get("location") or ""}
    if kind in ("employee", "location", "raw"):
        if end < start:
            errors.append("err_range")
        elif (end - start).days > reports.MAX_RANGE_DAYS:
            errors.append("err_range_long")
    company = cfg.company_name
    if errors:
        return None, errors, norm
    if kind == "daily":
        return reports.daily(db, cfg, day, t, company), [], norm
    if kind == "monthly":
        try:
            y, m = (int(x) for x in month.split("-", 1))
            if not (2000 <= y <= 2100 and 1 <= m <= 12):
                raise ValueError
        except ValueError:
            return None, ["err_month"], norm
        return reports.monthly(db, cfg, y, m, t, company), [], norm
    if kind == "employee":
        key = norm["employee"].strip()
        target = None
        if key:
            target = db.scalar(select(User).where(User.role == "employee", or_(User.employee_code == key, func.lower(User.username) == key.lower())))
            if target is None and key.isdigit():
                target = db.get(User, int(key))
        if target is None:
            return None, ["err_employee_not_found"], norm
        return reports.employee(db, cfg, target, start, end, t, company), [], norm
    if kind == "location":
        loc_id = None
        if norm["location"]:
            try:
                loc_id = int(norm["location"])
            except ValueError:
                loc_id = None
            if loc_id is not None and db.get(Location, loc_id) is None:
                return None, ["err_location_not_found"], norm
        return reports.location(db, cfg, start, end, loc_id, t, company), [], norm
    return reports.raw(db, cfg, start, end, t, company), [], norm


@router.get("")
def reports_page(request: Request, user: User = Depends(staff), db: Session = Depends(get_db)):
    params = dict(request.query_params)
    rep, errors, norm = build(db, request, params) if params.get("run") else (None, [], build(db, request, {})[2])
    preview, more = rep.preview(200) if rep else ([], False)
    locs = db.scalars(select(Location).order_by(Location.name)).all()
    emps = db.execute(select(User.employee_code, User.full_name)
                   .where(User.role == "employee", User.is_active.is_(True)).order_by(User.full_name).limit(5000)).all()
    from urllib.parse import urlencode

    dl = "/admin/reports/download?" + urlencode({k: v for k, v in norm.items() if v})
    return admin_render(request, db, "admin_reports.html", {"rep": rep, "errors": errors, "p": norm, "preview": preview, "more": more,
                                                            "locs": locs, "emps": emps, "dl": dl}, "rep")


@router.get("/download")
def reports_download(request: Request, user: User = Depends(staff), db: Session = Depends(get_db)):
    if not limiter.hit(f"report:{user.id}", 20, 60):
        raise HTTPException(429, "Too many requests")
    rep, errors, norm = build(db, request, dict(request.query_params))
    if rep is None:
        raise HTTPException(400, "Invalid report parameters")
    data = rep.xlsx()
    audit.record(db, user, "report_downloaded", rep.kind, rep.filename, client_ip(request))
    return Response(data, media_type=XLSX, headers={"Content-Disposition": f'attachment; filename="{rep.filename}"', "Cache-Control": "no-store"})
