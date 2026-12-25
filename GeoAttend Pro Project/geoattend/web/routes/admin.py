# GeoAttend Pro - GPS geofenced attendance PWA
# Developer: Syed Abue Tayeb Al-Zeyed
"""Admin / manager pages: dashboard, locations, settings, audit log, rejected taps, selfies.

The "staff" guard (admin + manager) covers viewing and adding / editing locations. The "admin" guard covers deleting
locations, company settings, the logo and the audit log. Backup and restore are in routes/backup.py (admin only).
"""
from __future__ import annotations

import datetime as dt
import json
import math
import time

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session
from starlette.datastructures import FormData

from ... import i18n
from ...config import get_settings
from ...models import AuditLog, Location, Tap, TapRejection, User, user_locations, utcnow
from ...security.ratelimit import limiter
from ...security.uploads import UploadError, reencode_image, safe_private_path, save_private_image
from ...services import attendance as att
from ...services import audit, backup, geo, housekeeping, maplink, settings_store
from ...services.settings_store import DEFAULTS
from ..deps import admin, client_ip, form_data, get_db, staff
from ..templating import flash, lang_for, make_helpers
from .api import build_live
from .common import CSRF, admin_render, redirect

router = APIRouter(prefix="/admin", dependencies=CSRF)
_last_topup = 0.0
PAGE = 50


def _maybe_topup(db: Session) -> None:
    global _last_topup
    if get_settings().demo_mode and time.monotonic() - _last_topup > 600:
        from ...services import demo

        _last_topup = time.monotonic()
        demo.top_up(db)


def assigned_counts(db: Session) -> dict[int, int]:
    rows = db.execute(select(user_locations.c.location_id, func.count()).join(User, User.id == user_locations.c.user_id)
                      .where(User.is_active.is_(True), User.role == "employee").group_by(user_locations.c.location_id)).all()
    out = {lid: n for lid, n in rows}
    all_n = db.scalar(select(func.count(User.id)).where(User.is_active.is_(True), User.role == "employee", User.all_locations.is_(True))) or 0
    total = db.scalar(select(func.count(User.id)).where(User.is_active.is_(True), User.role == "employee")) or 0
    for loc in db.scalars(select(Location)).all():
        out[loc.id] = total if loc.open_to_all else out.get(loc.id, 0) + all_n
    return out


@router.get("")
def dashboard(request: Request, user: User = Depends(staff), db: Session = Depends(get_db)):
    _maybe_topup(db)
    housekeeping.maybe_run(db)
    cfg = settings_store.load(db)
    h = make_helpers(lang_for(request, cfg))
    ov = att.today_overview(db, cfg)
    live = build_live(db, cfg, h, ov)
    assigned = assigned_counts(db)
    trend = att.trend(db, cfg, 6)
    t = h["t"]
    labels = [h["fdate"](dt.date.fromisoformat(d["day"]), "short") for d in trend]
    if labels:
        labels[-1] = t("Today") if trend[-1]["day"] == ov["today"].isoformat() else labels[-1]
    c = ov["counts"]
    chart = {
        "donut": {"labels": [t("On time"), t("Late"), t("Absent"), t("Leave"), t("Not yet in")],
                  "data": [c["on_time"], c["late"], c["absent"], c["leave"], c["not_yet"]]},
        "bars": {"labels": labels, "series": [{"label": t("On time"), "data": [d["on_time"] for d in trend]},
                                              {"label": t("Late"), "data": [d["late"] for d in trend]},
                                              {"label": t("Absent"), "data": [d["absent"] for d in trend]}]},
        "locations": [{"id": loc.id, "name": loc.name, "lat": loc.lat, "lng": loc.lng, "r": loc.radius_m, "n": n} for loc, n in ov["where"]],
        "tiles": {"url": get_settings().map_tile_url, "attribution": get_settings().map_attribution},
    }
    active_locs = len(ov["where"])
    all_locs = db.scalar(select(func.count(Location.id))) or 0
    def pct(n: int) -> int:
        return round(100 * n / c["total"]) if c["total"] else 0

    return admin_render(request, db, "admin_dashboard.html", {"ov": ov, "c": c, "live": live, "chart": chart, "assigned": assigned,
                                                              "active_locs": active_locs, "all_locs": all_locs, "pct": pct}, "dash")


@router.get("/more")
def more(request: Request, user: User = Depends(staff), db: Session = Depends(get_db)):
    return admin_render(request, db, "admin_more.html", {}, "more")


# ------------------------------------------------------------------ locations
@router.get("/locations")
def locations(request: Request, f: str = "all", q: str = "", user: User = Depends(staff), db: Session = Depends(get_db)):
    query = select(Location).order_by(Location.is_active.desc(), Location.name)
    if f == "active":
        query = query.where(Location.is_active.is_(True))
    elif f == "closed":
        query = query.where(Location.is_active.is_(False))
    if q.strip():
        like = f"%{q.strip()[:60]}%"
        query = query.where(or_(Location.name.ilike(like), Location.address.ilike(like)))
    locs = list(db.scalars(query).all())
    cfg = settings_store.load(db)
    today = att.local_today(cfg)
    tapped = dict(db.execute(select(Tap.location_id, func.count(func.distinct(Tap.user_id))).where(Tap.local_date == today).group_by(Tap.location_id)).all())
    n_all = db.scalar(select(func.count(Location.id))) or 0
    n_active = db.scalar(select(func.count(Location.id)).where(Location.is_active.is_(True))) or 0
    data = {"locations": [{"id": loc.id, "name": loc.name, "lat": loc.lat, "lng": loc.lng, "r": loc.radius_m, "active": loc.is_active} for loc in locs],
            "tiles": {"url": get_settings().map_tile_url, "attribution": get_settings().map_attribution}}
    return admin_render(request, db, "admin_locations.html", {"locs": locs, "assigned": assigned_counts(db), "tapped": tapped, "f": f, "q": q,
                                                              "n_all": n_all, "n_active": n_active, "data": data}, "loc")


def _acc_override(value: str, errors: list[str]) -> int | None:
    """Optional per-office GPS accuracy limit (metres). Empty = use the company setting."""
    value = (value or "").strip()
    if not value:
        return None
    try:
        n = int(float(value))
        if not 5 <= n <= 500:
            raise ValueError
        return n
    except ValueError:
        errors.append("err_accuracy_limit")
        return None


def _loc_form_ctx(loc: Location | None, values: dict | None = None, errors: list[str] | None = None, *, db: Session) -> dict:
    v = values or {}
    base = {"name": loc.name if loc else "", "address": loc.address if loc else "", "lat": loc.lat if loc else 23.7925,
            "lng": loc.lng if loc else 90.4148, "radius": loc.radius_m if loc else 100, "is_active": loc.is_active if loc else True,
            "open_to_all": loc.open_to_all if loc else False,
            "min_accuracy": (loc.min_accuracy_m or "") if loc else "",
            "location_mode": (loc.location_mode or "") if loc else ""}
    base.update(v)
    offices = db.scalars(select(Location).order_by(Location.is_active.desc(), Location.name).limit(200)).all()
    return {"loc": loc, "v": base, "errors": errors or [], "all_offices": offices,
            "data": {"lat": float(base["lat"]), "lng": float(base["lng"]), "r": int(base["radius"]), "name": base["name"] or "New location",
                     "tiles": {"url": get_settings().map_tile_url, "attribution": get_settings().map_attribution}}}


LINK_FAILED = "Could not read that Google Maps link. In Google Maps, long-press the spot and copy the numbers instead."
LINK_LIMITED = "Too many link lookups. Wait a minute and try again, or copy the numbers from Google Maps instead."
RESOLVE_LIMIT, RESOLVE_WINDOW = 20, 60  # per user, per minute
MIN_RADIUS_M, MAX_RADIUS_M = 10, 2000  # 1.0.2: office radius 10 m - 2 km (the server used to allow up to 5 km)


def _error_texts(errors: list[str]) -> list[str]:
    """Map the short-link error keys to their friendly English sentences (templates translate English text)."""
    return [{"err_link_failed": LINK_FAILED, "err_link_limited": LINK_LIMITED}.get(e, e) for e in errors]


def _resolve_paste(paste: str, user: User, request: Request, db: Session) -> tuple[tuple[float, float] | None, str | None]:
    """Coordinates from pasted text. Google Maps short links are resolved server side (SSRF-safe, see services/maplink.py)."""
    pt = geo.parse_coordinates(paste)
    if pt is not None or not maplink.is_short_link(paste):
        return pt, None
    if not limiter.hit(f"maplink:{user.id}", RESOLVE_LIMIT, RESOLVE_WINDOW):
        audit.record(db, user, "map_link_failed", "rate_limited", "", client_ip(request))
        return None, "err_link_limited"
    try:
        return maplink.resolve(paste), None
    except maplink.LinkError as exc:
        audit.record(db, user, "map_link_failed", exc.host or "short link", f"reason={exc.reason}", client_ip(request))
        return None, "err_link_failed"


def _parse_loc_form(name: str, address: str, lat: str, lng: str, radius: str, paste: str, is_active: str | None, access: str,
                    min_accuracy: str = "", location_mode: str = "", resolved: tuple | None = None):
    """``resolved`` is (point, error_key) from _resolve_paste when the caller already handled the paste."""
    errors: list[str] = []
    name = " ".join(name.split())[:120]
    if not name:
        errors.append("err_name_required")
    flat = flng = None
    if paste.strip():
        pt, perr = resolved if resolved is not None else (geo.parse_coordinates(paste), None)
        if pt is None:
            errors.append(perr or ("err_link_failed" if maplink.looks_like_link(paste) else "err_coordinates"))
        else:
            flat, flng = pt
    if flat is None:
        try:
            flat, flng = float(lat), float(lng)
            if not geo.valid_point(flat, flng):
                raise ValueError
        except ValueError:
            errors.append("err_coordinates")
            flat, flng = 23.7925, 90.4148
    try:
        r = int(float(radius))
        if not MIN_RADIUS_M <= r <= MAX_RADIUS_M:
            raise ValueError
    except ValueError:
        errors.append("err_radius")
        r = 100
    vals = {"name": name, "address": " ".join(address.split())[:200], "lat": round(flat, 6), "lng": round(flng, 6),  # type: ignore[arg-type]
            "radius": r, "is_active": bool(is_active), "open_to_all": access == "all", "min_accuracy": _acc_override(min_accuracy, errors),
            "location_mode": location_mode if location_mode in ("strict", "balanced", "lenient") else None}
    return vals, errors


@router.get("/locations/new")
def location_new(request: Request, user: User = Depends(staff), db: Session = Depends(get_db)):
    return admin_render(request, db, "admin_location_form.html", _loc_form_ctx(None, db=db), "loc")


@router.post("/locations/new")
def location_create(request: Request, name: str = Form("", max_length=200), address: str = Form("", max_length=300),
                    lat: str = Form("", max_length=40), lng: str = Form("", max_length=40), radius: str = Form("100", max_length=10),
                    paste: str = Form("", max_length=2000), is_active: str | None = Form(None), access: str = Form("selected", max_length=10),
                    min_accuracy: str = Form("", max_length=10), location_mode: str = Form("", max_length=10),
                    user: User = Depends(staff), db: Session = Depends(get_db)):
    resolved = _resolve_paste(paste, user, request, db)
    vals, errors = _parse_loc_form(name, address, lat, lng, radius, paste, is_active, access, min_accuracy,
                                       location_mode, resolved)
    if errors:
        return admin_render(request, db, "admin_location_form.html", _loc_form_ctx(None, vals, _error_texts(errors), db=db), "loc", status=400)
    loc = Location(name=vals["name"], address=vals["address"], lat=vals["lat"], lng=vals["lng"], radius_m=vals["radius"],
                   is_active=vals["is_active"], open_to_all=vals["open_to_all"],
                   min_accuracy_m=vals["min_accuracy"],
                   location_mode=vals["location_mode"])
    db.add(loc)
    db.commit()
    audit.record(db, user, "location_created", loc.name, f"{loc.lat},{loc.lng} r={loc.radius_m}", client_ip(request))
    flash(request, "ok", "msg_location_saved")
    return redirect("/admin/locations")


def _get_loc(db: Session, loc_id: int) -> Location:
    loc = db.get(Location, loc_id)
    if loc is None:
        raise HTTPException(404)
    return loc




@router.post("/locations/resolve-link")
def location_resolve_link(request: Request, link: str = Form("", max_length=2000), user: User = Depends(staff),
                          db: Session = Depends(get_db)):
    """JSON for the Apply button: pasted Google Maps text or shared short link -> {"ok": true, "lat", "lng"}."""
    lang = lang_for(request, settings_store.load(db))
    pt, err = _resolve_paste(link, user, request, db)
    if pt is None:
        key = err or ("err_link_failed" if maplink.looks_like_link(link) else "err_coordinates")
        msg = {"err_link_failed": LINK_FAILED, "err_link_limited": LINK_LIMITED}.get(key)
        text = i18n.translate(lang, msg if msg else key)
        return JSONResponse({"ok": False, "error": key, "message": text}, status_code=429 if key == "err_link_limited" else 422)
    return JSONResponse({"ok": True, "lat": pt[0], "lng": pt[1]})


@router.get("/locations/{loc_id}")
def location_edit(request: Request, loc_id: int, user: User = Depends(staff), db: Session = Depends(get_db)):
    loc = _get_loc(db, loc_id)
    return admin_render(request, db, "admin_location_form.html", {**_loc_form_ctx(loc, db=db), "assigned_n": assigned_counts(db).get(loc.id, 0)}, "loc")


@router.post("/locations/{loc_id}")
def location_update(request: Request, loc_id: int, name: str = Form("", max_length=200), address: str = Form("", max_length=300),
                    lat: str = Form("", max_length=40), lng: str = Form("", max_length=40), radius: str = Form("100", max_length=10),
                    paste: str = Form("", max_length=2000), is_active: str | None = Form(None), access: str = Form("selected", max_length=10),
                    min_accuracy: str = Form("", max_length=10), location_mode: str = Form("", max_length=10),
                    user: User = Depends(staff), db: Session = Depends(get_db)):
    loc = _get_loc(db, loc_id)
    resolved = _resolve_paste(paste, user, request, db)
    vals, errors = _parse_loc_form(name, address, lat, lng, radius, paste, is_active, access, min_accuracy,
                                       location_mode, resolved)
    if errors:
        return admin_render(request, db, "admin_location_form.html", _loc_form_ctx(loc, vals, _error_texts(errors), db=db), "loc", status=400)
    before = f"{loc.name} {loc.lat},{loc.lng} r={loc.radius_m} active={loc.is_active}"
    loc.name, loc.address, loc.lat, loc.lng = vals["name"], vals["address"], vals["lat"], vals["lng"]
    loc.radius_m, loc.is_active, loc.open_to_all = vals["radius"], vals["is_active"], vals["open_to_all"]
    loc.min_accuracy_m = vals["min_accuracy"]
    loc.location_mode = vals["location_mode"]
    db.commit()
    audit.record(db, user, "location_updated", loc.name, f"before: {before}", client_ip(request))
    flash(request, "ok", "msg_location_saved")
    return redirect("/admin/locations")


@router.post("/locations/{loc_id}/toggle")
def location_toggle(request: Request, loc_id: int, user: User = Depends(staff), db: Session = Depends(get_db)):
    loc = _get_loc(db, loc_id)
    loc.is_active = not loc.is_active
    db.commit()
    audit.record(db, user, "location_activated" if loc.is_active else "location_deactivated", loc.name, ip=client_ip(request))
    flash(request, "ok", "msg_location_saved")
    return redirect("/admin/locations")


@router.post("/locations/{loc_id}/delete")
def location_delete(request: Request, loc_id: int, user: User = Depends(admin), db: Session = Depends(get_db)):
    loc = _get_loc(db, loc_id)
    used = db.scalar(select(func.count(Tap.id)).where(Tap.location_id == loc.id)) or 0
    if used:
        loc.is_active = False
        db.commit()
        audit.record(db, user, "location_deactivated", loc.name, "has attendance history - kept", client_ip(request))
        flash(request, "warn", "msg_location_kept")
    else:
        name = loc.name
        db.delete(loc)
        db.commit()
        audit.record(db, user, "location_deleted", name, ip=client_ip(request))
        flash(request, "ok", "msg_location_deleted")
    return redirect("/admin/locations")


# ------------------------------------------------------------------ settings
WEEKDAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]


def _settings_ctx(cfg: settings_store.Cfg, values: dict, errors: list[str] | None = None) -> dict:
    from zoneinfo import available_timezones

    zones = sorted(z for z in available_timezones() if "/" in z and not z.startswith(("Etc/", "SystemV/", "posix/", "right/")))
    return {"zones": zones, "weekdays": WEEKDAYS, "cfgv": values, "errors": errors or [], "langs": settings_store.LANGUAGES,
            "backup_name": backup.file_name(att.local_today(cfg)), "backup_mb": get_settings().max_db_import_mb}


@router.get("/settings")
def settings_page(request: Request, user: User = Depends(admin), db: Session = Depends(get_db)):
    cfg = settings_store.load(db, fresh=True)
    ctx = {**_settings_ctx(cfg, cfg.raw), "restored": request.session.pop("db_restored", None)}
    return admin_render(request, db, "admin_settings.html", ctx, "set")


@router.post("/settings")
def settings_save(request: Request, form: FormData = Depends(form_data), user: User = Depends(admin), db: Session = Depends(get_db)):
    raw: dict[str, object] = {}
    for k in DEFAULTS:
        if k in ("weekly_off", "device_binding", "selfie_required", "logo"):
            continue
        v = form.get(k)
        if isinstance(v, str):
            raw[k] = v.strip()
    raw["weekly_off"] = [v for v in form.getlist("weekly_off") if isinstance(v, str)]
    raw["device_binding"] = form.get("device_binding") is not None
    raw["selfie_required"] = form.get("selfie_required") is not None
    clean, errors = settings_store.validate(raw)
    if errors:
        cfg = settings_store.load(db, fresh=True)
        return admin_render(request, db, "admin_settings.html", _settings_ctx(cfg, {**cfg.raw, **clean}, errors), "set", status=400)
    old = settings_store.load(db, fresh=True).raw
    changed = {k: v for k, v in clean.items() if old.get(k) != v}
    settings_store.save(db, clean)
    if changed:
        audit.record(db, user, "settings_changed", ", ".join(sorted(changed)), json.dumps(changed, default=str)[:480], client_ip(request))
    flash(request, "ok", "msg_settings_saved")
    return redirect("/admin/settings")


@router.post("/settings/logo")
def settings_logo(request: Request, logo: UploadFile = File(...), user: User = Depends(admin), db: Session = Depends(get_db)):
    s = get_settings()
    data = logo.file.read(s.max_upload_mb * 1024 * 1024 + 1)
    try:
        clean = reencode_image(data, s.max_upload_mb, max_side=400, quality=90)
    except UploadError as exc:
        flash(request, "error", "err_" + str(exc))
        return redirect("/admin/settings")
    folder = s.data_dir / "brand"
    cfg = settings_store.load(db, fresh=True)
    old = safe_private_path(folder, cfg.logo) if cfg.logo else None
    name = save_private_image(clean, folder)
    settings_store.save(db, {"logo": name})
    if old is not None:
        old.unlink(missing_ok=True)
    audit.record(db, user, "logo_changed", name, ip=client_ip(request))
    flash(request, "ok", "msg_settings_saved")
    return redirect("/admin/settings")


@router.post("/settings/logo/remove")
def settings_logo_remove(request: Request, user: User = Depends(admin), db: Session = Depends(get_db)):
    cfg = settings_store.load(db, fresh=True)
    if cfg.logo:
        p = safe_private_path(get_settings().data_dir / "brand", cfg.logo)
        if p is not None:
            p.unlink(missing_ok=True)
        settings_store.save(db, {"logo": ""})
        audit.record(db, user, "logo_removed", ip=client_ip(request))
    return redirect("/admin/settings")


# ------------------------------------------------------------------ audit + rejections + selfies
@router.get("/audit")
def audit_log(request: Request, page: int = 1, action: str = "", user: User = Depends(admin), db: Session = Depends(get_db)):
    q = select(AuditLog)
    if action:
        q = q.where(AuditLog.action == action[:60])
    total = db.scalar(select(func.count()).select_from(q.subquery())) or 0
    pages = max(1, math.ceil(total / PAGE))
    page = min(max(1, page), pages)
    rows = db.scalars(q.order_by(AuditLog.ts.desc()).offset((page - 1) * PAGE).limit(PAGE)).all()
    actions = [a for a in db.scalars(select(AuditLog.action).distinct().order_by(AuditLog.action)).all()]
    cfg = settings_store.load(db)
    return admin_render(request, db, "admin_audit.html", {"rows": [(r, att.to_local(r.ts, cfg.tz)) for r in rows], "page": page, "pages": pages,
                                                          "total": total, "action": action, "actions": actions}, "audit")


@router.get("/rejections")
def rejections(request: Request, page: int = 1, reason: str = "", user: User = Depends(staff), db: Session = Depends(get_db)):
    q = select(TapRejection).where(TapRejection.ts >= utcnow() - dt.timedelta(days=30))
    if reason:
        q = q.where(TapRejection.reason == reason[:40])
    total = db.scalar(select(func.count()).select_from(q.subquery())) or 0
    pages = max(1, math.ceil(total / PAGE))
    page = min(max(1, page), pages)
    rows = db.scalars(q.order_by(TapRejection.ts.desc()).offset((page - 1) * PAGE).limit(PAGE)).all()
    flagged = db.scalars(select(Tap).where(or_(Tap.flagged.is_(True), Tap.low_accuracy.is_(True))).order_by(Tap.ts.desc()).limit(50)).all()
    reasons = list(db.scalars(select(TapRejection.reason).distinct().order_by(TapRejection.reason)).all())
    cfg = settings_store.load(db)
    midnight = dt.datetime.combine(att.local_today(cfg), dt.time(), cfg.tz).astimezone(dt.UTC).replace(tzinfo=None)
    by = dict(db.execute(select(TapRejection.reason, func.count()).where(TapRejection.ts >= midnight).group_by(TapRejection.reason)).all())
    kpi = {"today": sum(by.values()), "outside": by.get("outside", 0), "weak": by.get("poor_accuracy", 0),
           "device": by.get("device_mismatch", 0) + by.get("device_unknown", 0)}
    return admin_render(request, db, "admin_rejections.html", {
        "rows": [(r, att.to_local(r.ts, cfg.tz)) for r in rows], "flagged": [(f, att.to_local(f.ts, cfg.tz)) for f in flagged],
        "page": page, "pages": pages, "total": total, "reason": reason, "reasons": reasons, "kpi": kpi}, "rej")


@router.get("/selfie/{tap_id}")
def selfie(tap_id: int, user: User = Depends(staff), db: Session = Depends(get_db)):
    tap = db.get(Tap, tap_id)
    if tap is None or not tap.selfie_path:
        raise HTTPException(404)
    p = safe_private_path(get_settings().data_dir / "selfies", tap.selfie_path)
    if p is None:
        raise HTTPException(404)
    return FileResponse(p, media_type="image/jpeg", headers={"Cache-Control": "no-store, private",
                                                             "Content-Disposition": "inline; filename=selfie.jpg"})
