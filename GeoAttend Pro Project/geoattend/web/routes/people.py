# GeoAttend Pro - GPS geofenced attendance PWA
# Developer: Syed Abue Tayeb Al-Zeyed
"""Employees (list / add / edit / reset), bulk import, leave and holidays.

Managers may add and change employee-role accounts, leave and holidays; _guard_role stops them at admin and manager
accounts. Bulk import stays admin only, because a file can create managers."""
from __future__ import annotations

import datetime as dt
import math
import secrets

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import Response
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, selectinload
from starlette.datastructures import FormData

from ...config import get_settings
from ...models import ROLES, Holiday, Leave, Location, Tap, TapRejection, User, utcnow
from ...security.passwords import policy_errors
from ...security.sessions import active_count, revoke_all
from ...security.uploads import UploadError
from ...services import approvals, audit, importer, leave_requests, settings_store
from ...services import attendance as att
from ...services.users import admin_reset_password, clean_text, create_user, normalize_username, reset_device, set_locations, unlock, validate_user_fields
from ..deps import Forbidden, admin, client_ip, form_data, get_db, staff
from ..templating import flash, lang_for, make_helpers
from .common import CSRF, admin_render, redirect

router = APIRouter(prefix="/admin", dependencies=CSRF)
PAGE = 50


def _get_user(db: Session, uid: int) -> User:
    u = db.get(User, uid)
    if u is None:
        raise HTTPException(404)
    return u


def _guard_role(actor: User, role: str) -> None:
    """Managers work with employee accounts only: any other role in the target or in the form is refused with 403."""
    if actor.role != "admin" and role != "employee":
        raise Forbidden()


def _managed_user(db: Session, uid: int, actor: User) -> User:
    """The account a change is about. Admins may change every account, managers only accounts with the employee role."""
    target = _get_user(db, uid)
    _guard_role(actor, target.role)
    return target


def _locked_demo(request: Request, target: User) -> bool:
    if target.is_demo:
        flash(request, "error", "err_demo_locked")
        return True
    return False


# ------------------------------------------------------------------ list
@router.get("/employees")
def employees(request: Request, q: str = "", dept: str = "", status: str = "active", role: str = "", approver: str = "", page: int = 1,
              user: User = Depends(staff), db: Session = Depends(get_db)):
    query = select(User)
    if status == "active":
        query = query.where(User.is_active.is_(True))
    elif status == "inactive":
        query = query.where(User.is_active.is_(False))
    if role in ROLES:
        query = query.where(User.role == role)
    if approver == "none":
        query = query.where(User.role != "admin", User.approver_id.is_(None))
    if dept:
        query = query.where(User.department == dept[:80])
    if q.strip():
        like = f"%{q.strip()[:60]}%"
        query = query.where(or_(User.full_name.ilike(like), User.username.ilike(like), User.employee_code.ilike(like), User.designation.ilike(like)))
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    pages = max(1, math.ceil(total / PAGE))
    page = min(max(1, page), pages)
    rows = list(db.scalars(query.options(selectinload(User.approver)).order_by(User.full_name).offset((page - 1) * PAGE).limit(PAGE)).all())
    cfg = settings_store.load(db)
    now_l = att.local_now(cfg)
    today = now_l.date()
    ids = [u.id for u in rows]
    aggs = att.aggregates(db, today, today, ids)
    leaves = att.leave_map(db, today, today, ids)
    hol = att.holiday_map(db, today, today).get(today)
    status_map = {u.id: att.classify(today, aggs.get((u.id, today)), cfg, joined=u.joined_on, leave=leaves.get((u.id, today)), holiday=hol, now_local=now_l)
                  for u in rows if u.role == "employee"}
    depts = [d for d in db.scalars(select(User.department).distinct().order_by(User.department)).all() if d]
    counts = {"active": db.scalar(select(func.count(User.id)).where(User.is_active.is_(True))) or 0,
              "inactive": db.scalar(select(func.count(User.id)).where(User.is_active.is_(False))) or 0}
    return admin_render(request, db, "admin_employees.html", {"rows": rows, "total": total, "page": page, "pages": pages, "q": q, "dept": dept,
                                                              "status": status, "role": role, "depts": depts, "st": status_map, "counts": counts,
                                                              "approver": "none" if approver == "none" else "",
                                                              "no_approver": approvals.without_approver(db)}, "emp")


# ------------------------------------------------------------------ add / edit
def _form_ctx(db: Session, actor: User, target: User | None, v: dict | None = None, errors: list[str] | None = None) -> dict:
    locs = list(db.scalars(select(Location).order_by(Location.is_active.desc(), Location.name)).all())
    base = {"full_name": "", "employee_code": "", "username": "", "role": "employee", "department": "", "designation": "", "joined_on": "",
            "all_locations": False, "location_ids": [], "approver": str(actor.id) if actor.role == "manager" else ""}
    if target is not None:
        base.update({"full_name": target.full_name, "employee_code": target.employee_code or "", "username": target.username, "role": target.role,
                     "department": target.department, "designation": target.designation,
                     "joined_on": target.joined_on.isoformat() if target.joined_on else "", "all_locations": target.all_locations,
                     "location_ids": [loc.id for loc in target.locations], "approver": str(target.approver_id or "")})
    if v:
        base.update(v)
    return {"target": target, "v": base, "errors": errors or [], "locs": locs, "roles": ROLES,
            "approvers": approvals.eligible(db, target.id if target else None)}


def _read_user_form(form) -> dict:
    def g(k: str, n: int) -> str:
        val = form.get(k)
        return clean_text(val if isinstance(val, str) else "", n)

    ids = []
    for x in form.getlist("locations"):
        try:
            ids.append(int(x))
        except (TypeError, ValueError):
            continue
    uname = form.get("username")
    return {**({"approver": g("approver_id", 20)} if "approver_id" in form else {}),
            "full_name": g("full_name", 120), "employee_code": g("employee_code", 32), "username": normalize_username(uname if isinstance(uname, str) else ""),
            "role": g("role", 16) or "employee", "department": g("department", 80), "designation": g("designation", 80),
            "joined_on": g("joined_on", 10), "all_locations": form.get("all_locations") is not None, "location_ids": ids,
            "password": (form.get("password") or "") if isinstance(form.get("password"), str) else ""}


def _approver_note(db: Session, approver_id: int | None) -> str:
    """For the audit log: the new approver's username."""
    approver = db.get(User, approver_id) if approver_id else None
    return f"; approver={approver.username if approver else '-'}"


def _parse_date(s: str) -> tuple[dt.date | None, bool]:
    if not s:
        return None, True
    try:
        return dt.date.fromisoformat(s), True
    except ValueError:
        return None, False


@router.get("/employees/new")
def employee_new(request: Request, user: User = Depends(staff), db: Session = Depends(get_db)):
    return admin_render(request, db, "admin_employee_form.html", _form_ctx(db, user, None), "emp")


@router.post("/employees/new")
def employee_create(request: Request, form: FormData = Depends(form_data), user: User = Depends(staff), db: Session = Depends(get_db)):
    v = _read_user_form(form)
    if not v["username"] and v["employee_code"]:
        v["username"] = normalize_username(v["employee_code"])
    _guard_role(user, v["role"])
    joined, ok = _parse_date(v["joined_on"])
    errs = [] if ok else ["err_date"]
    if v["role"] not in ROLES:
        errs.append("err_role")
    approver_id, bad = approvals.check(db, v.get("approver", ""), v["role"], None)
    if bad:
        errs.append(bad)
    if not errs:
        u, errs = create_user(db, username=v["username"], full_name=v["full_name"], password=v["password"], role=v["role"], code=v["employee_code"],
                              department=v["department"], designation=v["designation"], location_ids=v["location_ids"],
                              all_locations=v["all_locations"], joined_on=joined, approver_id=approver_id)
    if errs:
        v.pop("password", None)
        return admin_render(request, db, "admin_employee_form.html", _form_ctx(db, user, None, v, errs), "emp", status=400)
    audit.record(db, user, "user_created", u.username, f"role={u.role}" + _approver_note(db, approver_id), client_ip(request))  # type: ignore[union-attr]
    flash(request, "ok", "msg_employee_saved")
    return redirect(f"/admin/employees/{u.id}")  # type: ignore[union-attr]


@router.get("/employees/{uid}")
def employee_view(request: Request, uid: int, month: str | None = None, user: User = Depends(staff), db: Session = Depends(get_db)):
    target = _get_user(db, uid)
    cfg = settings_store.load(db)
    today = att.local_today(cfg)
    y, m = today.year, today.month
    if month:
        try:
            yy, mm = (int(x) for x in month.split("-", 1))
            if 2000 <= yy <= 2100 and 1 <= mm <= 12:
                y, m = yy, mm
        except ValueError:
            pass
    start, end = att.month_bounds(y, m)
    days = att.user_days(db, target, cfg, start, min(end, today)) if start <= today else []
    taps = db.scalars(select(Tap).where(Tap.user_id == target.id).order_by(Tap.ts.desc()).limit(15)).all()
    rejs = db.scalars(select(TapRejection).where(TapRejection.user_id == target.id).order_by(TapRejection.ts.desc()).limit(10)).all()
    tz = cfg.tz
    return admin_render(request, db, "admin_employee_view.html", {
        "target": target, "days": list(reversed(days)), "summary": att.summarize(days), "month_start": start,
        "prev_m": (start - dt.timedelta(days=1)).strftime("%Y-%m"), "next_m": (end + dt.timedelta(days=1)).strftime("%Y-%m") if end < today else None,
        "taps": [(tp, att.to_local(tp.ts, tz)) for tp in taps], "rejs": [(r, att.to_local(r.ts, tz)) for r in rejs],
        "sessions_n": active_count(db, target.id), "locked": bool(target.locked_until and target.locked_until > utcnow()),
        "back": "/admin/employees"}, "emp")


@router.get("/employees/{uid}/edit")
def employee_edit(request: Request, uid: int, user: User = Depends(staff), db: Session = Depends(get_db)):
    target = _managed_user(db, uid, user)
    return admin_render(request, db, "admin_employee_form.html", {**_form_ctx(db, user, target), "back": f"/admin/employees/{uid}"}, "emp")


@router.post("/employees/{uid}/edit")
def employee_update(request: Request, uid: int, form: FormData = Depends(form_data), user: User = Depends(staff),
                    db: Session = Depends(get_db)):
    target = _managed_user(db, uid, user)
    if _locked_demo(request, target):
        return redirect(f"/admin/employees/{uid}")
    v = _read_user_form(form)
    _guard_role(user, v["role"])
    joined, ok = _parse_date(v["joined_on"])
    errs = validate_user_fields(db, username=v["username"], code=v["employee_code"], full_name=v["full_name"], role=v["role"], existing=target)
    if not ok:
        errs.append("err_date")
    if target.id == user.id and v["role"] != "admin":
        errs.append("err_self_demote")
    # a form without the field leaves the approver as it is; the check still clears it for admins
    approver_id, bad = approvals.check(db, v.get("approver", str(target.approver_id or "")), v["role"], target.id)
    if bad:
        errs.append(bad)
    if errs:
        v.pop("password", None)
        ctx = {**_form_ctx(db, user, target, v, errs), "back": f"/admin/employees/{uid}"}
        return admin_render(request, db, "admin_employee_form.html", ctx, "emp", status=400)
    changes = [k for k in ("full_name", "employee_code", "username", "role", "department", "designation") if (getattr(target, k) or "") != v[k]]
    role_changed = target.role != v["role"]
    new_approver = target.approver_id != approver_id
    if new_approver:
        changes.append("approver")
    target.full_name, target.employee_code, target.username = v["full_name"], v["employee_code"] or None, v["username"]
    target.role, target.department, target.designation = v["role"], v["department"], v["designation"]
    target.joined_on, target.all_locations = joined, v["all_locations"]
    target.approver_id = approver_id
    set_locations(db, target, v["location_ids"])
    if v["role"] == "employee":
        approvals.release(db, target.id)  # employees cannot approve, so their people go back to the admins
    db.commit()
    if role_changed:
        revoke_all(db, target.id)  # privilege change: force a fresh login
    audit.record(db, user, "user_updated", target.username, "changed: " + (", ".join(changes) or "locations")
                 + (_approver_note(db, approver_id) if new_approver else ""), client_ip(request))
    flash(request, "ok", "msg_employee_saved")
    return redirect(f"/admin/employees/{uid}")


@router.post("/employees/{uid}/reset-password")
def employee_reset_pw(request: Request, uid: int, password: str = Form("", max_length=300), user: User = Depends(staff), db: Session = Depends(get_db)):
    target = _managed_user(db, uid, user)
    if _locked_demo(request, target):
        return redirect(f"/admin/employees/{uid}")
    errs = admin_reset_password(db, target, password)
    if errs:
        flash(request, "error", errs[0])
    else:
        audit.record(db, user, "password_reset", target.username, "all sessions signed out", client_ip(request))
        flash(request, "ok", "msg_password_reset")
    return redirect(f"/admin/employees/{uid}")


@router.post("/employees/{uid}/reset-device")
def employee_reset_device(request: Request, uid: int, user: User = Depends(staff), db: Session = Depends(get_db)):
    target = _managed_user(db, uid, user)
    if _locked_demo(request, target):
        return redirect(f"/admin/employees/{uid}")
    reset_device(db, target)
    audit.record(db, user, "device_reset", target.username, ip=client_ip(request))
    flash(request, "ok", "msg_device_reset")
    return redirect(f"/admin/employees/{uid}")


@router.post("/employees/{uid}/unlock")
def employee_unlock(request: Request, uid: int, user: User = Depends(staff), db: Session = Depends(get_db)):
    target = _managed_user(db, uid, user)
    unlock(db, target)
    audit.record(db, user, "user_unlocked", target.username, ip=client_ip(request))
    flash(request, "ok", "msg_unlocked")
    return redirect(f"/admin/employees/{uid}")


@router.post("/employees/{uid}/logout-all")
def employee_logout_all(request: Request, uid: int, user: User = Depends(staff), db: Session = Depends(get_db)):
    target = _managed_user(db, uid, user)
    if target.id == user.id:
        flash(request, "error", "err_self_action")
        return redirect(f"/admin/employees/{uid}")
    n = revoke_all(db, target.id)
    audit.record(db, user, "sessions_revoked", target.username, f"{n} sessions", client_ip(request))
    flash(request, "ok", "msg_sessions_revoked")
    return redirect(f"/admin/employees/{uid}")


@router.post("/employees/{uid}/toggle")
def employee_toggle(request: Request, uid: int, user: User = Depends(staff), db: Session = Depends(get_db)):
    target = _managed_user(db, uid, user)
    if _locked_demo(request, target):
        return redirect(f"/admin/employees/{uid}")
    if target.id == user.id:
        flash(request, "error", "err_self_action")
        return redirect(f"/admin/employees/{uid}")
    target.is_active = not target.is_active
    released = approvals.release(db, target.id) if not target.is_active else 0
    db.commit()
    if not target.is_active:
        revoke_all(db, target.id)
    audit.record(db, user, "user_activated" if target.is_active else "user_deactivated", target.username,
                 f"{released} people have no approver now" if released else "", client_ip(request))
    flash(request, "ok", "msg_employee_saved")
    return redirect(f"/admin/employees/{uid}")


# ------------------------------------------------------------------ import
@router.get("/import")
def import_page(request: Request, user: User = Depends(admin), db: Session = Depends(get_db)):
    return admin_render(request, db, "admin_import.html", {"stage": "upload", "max_rows": get_settings().max_import_rows}, "emp")


@router.get("/import/template.csv")
def import_template(user: User = Depends(admin)):
    return Response(importer.template_csv(), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": 'attachment; filename="geoattend-employees-template.csv"'})


@router.post("/import")
def import_upload(request: Request, file: UploadFile = File(...), password_mode: str = Form("same", max_length=10),
                        default_password: str = Form("", max_length=300), user: User = Depends(admin), db: Session = Depends(get_db)):
    s = get_settings()
    if password_mode not in ("same", "column", "generate"):
        password_mode = "same"  # noqa: S105  # nosec B105  # mode name / empty placeholder, not a secret
    errors: list[str] = []
    if password_mode == "same":  # noqa: S105  # nosec B105  # mode name / empty placeholder, not a secret
        errors += policy_errors(default_password)
    rows: list[importer.Row] = []
    if not errors:
        data = file.file.read(s.max_upload_mb * 1024 * 1024 + 1)
        try:
            records = importer.read_rows(file.filename or "", data, s.max_import_rows)
            if not records:
                raise UploadError("empty_file")
            rows = importer.validate(db, records, password_mode, default_password)
        except UploadError as exc:
            errors.append("err_" + str(exc))
    if errors:
        return admin_render(request, db, "admin_import.html", {"stage": "upload", "errors": errors, "max_rows": s.max_import_rows}, "emp", status=400)
    token = importer.stash(rows, user.id, password_mode)
    good = sum(1 for r in rows if not r.errors)
    return admin_render(request, db, "admin_import.html", {"stage": "preview", "rows": rows[:300], "total": len(rows), "good": good,
                                                           "bad": len(rows) - good, "token": token, "mode": password_mode}, "emp")


@router.post("/import/confirm")
def import_confirm(request: Request, token: str = Form("", max_length=80), user: User = Depends(admin), db: Session = Depends(get_db)):
    try:
        n, creds = importer.commit(db, token, user.id)
    except UploadError:
        flash(request, "error", "err_import_expired")
        return redirect("/admin/import")
    cred_token = None
    if creds:
        cred_token = secrets.token_urlsafe(24)
        d = get_settings().data_dir / "imports"
        (d / f"{cred_token}.creds.xlsx").write_bytes(creds)
        (d / f"{cred_token}.owner").write_text(str(user.id), encoding="utf-8")
    audit.record(db, user, "users_imported", f"{n} users", ip=client_ip(request))
    return admin_render(request, db, "admin_import.html", {"stage": "done", "created": n, "cred_token": cred_token}, "emp")


@router.get("/import/credentials/{token}")
def import_credentials(token: str, user: User = Depends(admin)):
    if not token.replace("-", "").replace("_", "").isalnum() or len(token) > 64:
        raise HTTPException(404)
    d = get_settings().data_dir / "imports"
    f, o = d / f"{token}.creds.xlsx", d / f"{token}.owner"
    if not f.is_file() or not o.is_file() or o.read_text(encoding="utf-8").strip() != str(user.id):
        raise HTTPException(404)
    data = f.read_bytes()
    f.unlink(missing_ok=True)  # one-time download
    o.unlink(missing_ok=True)
    return Response(data, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": 'attachment; filename="initial-passwords.xlsx"', "Cache-Control": "no-store"})


@router.get("/import/errors/{token}")
def import_errors(request: Request, token: str, user: User = Depends(admin), db: Session = Depends(get_db)):
    rows = importer.load_invalid(token, user.id)
    if rows is None:
        raise HTTPException(404)
    t = make_helpers(lang_for(request, settings_store.load(db)))["t"]
    return Response("\ufeff" + importer.error_report_csv(rows, t), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": 'attachment; filename="import-errors.csv"'})


# ------------------------------------------------------------------ leave + holidays
LEAVE_KINDS = ("Casual", "Sick", "Annual", "Unpaid", "Official duty", "Other")


@router.get("/leaves")
def leaves(request: Request, edit_leave: int = 0, edit_holiday: int = 0, status: str = "pending", user: User = Depends(staff), db: Session = Depends(get_db)):
    cfg = settings_store.load(db)
    today = att.local_today(cfg)
    rows = db.scalars(select(Leave).where(Leave.end_date >= today - dt.timedelta(days=60)).order_by(Leave.start_date.desc()).limit(200)).all()
    hols = db.scalars(select(Holiday).where(Holiday.day >= today - dt.timedelta(days=365)).order_by(Holiday.day)).all()
    who = User.is_active.is_(True) if user.role == "admin" else (User.is_active.is_(True) & (User.role == "employee"))
    emps = db.execute(select(User.id, User.full_name, User.employee_code).where(who).order_by(User.full_name)).all()
    status = status if status in ("pending", "approved", "rejected") else "pending"
    tz = cfg.tz
    reqs = [(r, att.to_local(r.reviewed_at, tz) if r.reviewed_at else None) for r in leave_requests.queue(db, user, status)]
    lv = db.get(Leave, edit_leave) if edit_leave else None
    if lv is not None:
        _guard_role(user, lv.user.role)
    ctx = {"reqs": reqs, "status": status, "req_counts": {s: leave_requests.count(db, user, s) for s in ("pending", "approved", "rejected")},
           "rows": rows, "hols": hols, "emps": emps, "today": today, "kinds": LEAVE_KINDS, "lv_edit": lv,
           "hol_edit": db.get(Holiday, edit_holiday) if edit_holiday else None}
    return admin_render(request, db, "admin_leaves.html", ctx, "leave")


def _leave_dates(start_date: str, end_date: str) -> tuple[dt.date, dt.date] | None:
    s, ok1 = _parse_date(start_date)
    e, ok2 = _parse_date(end_date or start_date)
    if not (ok1 and ok2) or s is None or e is None or not 0 <= (e - s).days <= 366:
        return None
    return s, e


@router.post("/leaves")
def leave_add(request: Request, user_id: int = Form(...), start_date: str = Form("", max_length=10), end_date: str = Form("", max_length=10),
              kind: str = Form("Casual", max_length=40), note: str = Form("", max_length=200), user: User = Depends(staff), db: Session = Depends(get_db)):
    target = db.get(User, user_id)
    dates = _leave_dates(start_date, end_date)
    if target is None or dates is None:
        flash(request, "error", "err_leave")
        return redirect("/admin/leaves")
    _guard_role(user, target.role)
    s, e = dates
    kind = kind if kind in LEAVE_KINDS else "Other"
    db.add(Leave(user_id=target.id, start_date=s, end_date=e, kind=kind, note=clean_text(note, 200)))
    db.commit()
    audit.record(db, user, "leave_added", target.username, f"{s}..{e} {kind}", client_ip(request))
    flash(request, "ok", "msg_leave_saved")
    return redirect("/admin/leaves")


@router.post("/leaves/{lid}")
def leave_update(request: Request, lid: int, start_date: str = Form("", max_length=10), end_date: str = Form("", max_length=10),
                 kind: str = Form("Casual", max_length=40), note: str = Form("", max_length=200), user: User = Depends(staff), db: Session = Depends(get_db)):
    lv = db.get(Leave, lid)
    if lv is None:
        raise HTTPException(404)
    _guard_role(user, lv.user.role)
    dates = _leave_dates(start_date, end_date)
    if dates is None:
        flash(request, "error", "err_leave")
        return redirect(f"/admin/leaves?edit_leave={lid}")
    lv.start_date, lv.end_date = dates
    lv.kind = kind if kind in LEAVE_KINDS else "Other"
    lv.note = clean_text(note, 200)
    db.commit()
    audit.record(db, user, "leave_updated", lv.user.username, f"{lv.start_date}..{lv.end_date} {lv.kind}", client_ip(request))
    flash(request, "ok", "msg_leave_saved")
    return redirect("/admin/leaves")


@router.post("/leaves/{lid}/delete")
def leave_delete(request: Request, lid: int, user: User = Depends(staff), db: Session = Depends(get_db)):
    lv = db.get(Leave, lid)
    if lv is None:
        raise HTTPException(404)
    _guard_role(user, lv.user.role)
    detail = f"{lv.user.username} {lv.start_date}..{lv.end_date}"
    db.delete(lv)
    db.commit()
    audit.record(db, user, "leave_deleted", detail, ip=client_ip(request))
    flash(request, "ok", "msg_deleted")
    return redirect("/admin/leaves")


@router.post("/holidays")
def holiday_add(request: Request, day: str = Form("", max_length=10), name: str = Form("", max_length=120), user: User = Depends(staff),
                db: Session = Depends(get_db)):
    d, ok = _parse_date(day)
    name = clean_text(name, 120)
    if not ok or d is None or not name or db.scalar(select(Holiday).where(Holiday.day == d)) is not None:
        flash(request, "error", "err_holiday")
        return redirect("/admin/leaves")
    db.add(Holiday(day=d, name=name))
    db.commit()
    audit.record(db, user, "holiday_added", f"{d} {name}", ip=client_ip(request))
    flash(request, "ok", "msg_holiday_saved")
    return redirect("/admin/leaves")


@router.post("/holidays/{hid}")
def holiday_update(request: Request, hid: int, day: str = Form("", max_length=10), name: str = Form("", max_length=120), user: User = Depends(staff),
                   db: Session = Depends(get_db)):
    h = db.get(Holiday, hid)
    if h is None:
        raise HTTPException(404)
    d, ok = _parse_date(day)
    name = clean_text(name, 120)
    if not ok or d is None or not name or db.scalar(select(Holiday.id).where(Holiday.day == d, Holiday.id != hid)) is not None:
        flash(request, "error", "err_holiday")
        return redirect(f"/admin/leaves?edit_holiday={hid}")
    h.day, h.name = d, name
    db.commit()
    audit.record(db, user, "holiday_updated", f"{d} {name}", ip=client_ip(request))
    flash(request, "ok", "msg_holiday_updated")
    return redirect("/admin/leaves")


@router.post("/holidays/{hid}/delete")
def holiday_delete(request: Request, hid: int, user: User = Depends(staff), db: Session = Depends(get_db)):
    h = db.get(Holiday, hid)
    if h is None:
        raise HTTPException(404)
    detail = f"{h.day} {h.name}"
    db.delete(h)
    db.commit()
    audit.record(db, user, "holiday_deleted", detail, ip=client_ip(request))
    flash(request, "ok", "msg_deleted")
    return redirect("/admin/leaves")
