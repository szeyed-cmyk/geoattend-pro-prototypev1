# GeoAttend Pro - GPS geofenced attendance PWA
# Developer: Syed Abue Tayeb Al-Zeyed
"""JSON API used by the PWA (same-origin only, session cookie + CSRF header)."""
from __future__ import annotations

import secrets

from fastapi import APIRouter, Depends, File, Form, Request, UploadFile
from fastapi.responses import JSONResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from ...config import get_settings
from ...models import Tap, User
from ...security import nonce as nonce_mod
from ...services import attendance as att
from ...services import checkin, housekeeping, settings_store
from ..deps import client_ip, employee, get_db, staff
from ..templating import lang_for, make_helpers
from .common import CSRF, DEVICE_COOKIE, set_device_cookie


def location_message(t, h, out) -> str:
    """Say exactly why a tap was refused: office, distance, accuracy, the mode, and the one thing to change."""
    x = out.extra
    d = lambda v: h["dist"](v)  # noqa: E731
    vals = {"name": x["name"], "dist": d(x["dist"]), "acc": d(x["acc"]), "r": d(x["radius"]), "cap": d(x["cap"]),
            "allowed": d(x["allowed"]), "mode": t(MODE_LABEL[x["mode"]])}
    if out.reason == "poor_accuracy":
        if x["mode"] == "strict":
            return t("Not saved: GPS accuracy is ±{acc} at {dist} from {name}, but this office uses Strict mode with a limit of ±{cap}. "
                     "Ask your admin to switch the office to Balanced mode in Admin > Locations.", **vals)
        return t("Not saved: GPS accuracy is ±{acc}, above the {cap} limit of {mode} mode ({dist} from {name}). "
                 "Turn on Wi-Fi (it does not need to be connected) and precise location, wait a few seconds and tap again.", **vals)
    if x["mode"] == "strict":
        return t("Not saved: you are {dist} from {name} (radius {r}, GPS ±{acc}). Strict mode needs you inside {r}. "
                 "Move closer, or ask your admin to switch the office to Balanced mode.", **vals)
    return t("Not saved: you are {dist} from {name}, outside the radius of {r} even after allowing for GPS accuracy ±{acc} "
             "({mode} mode allows up to {allowed}). Move closer to the office and tap again.", **vals)


MODE_LABEL = {"strict": "Strict", "balanced": "Balanced", "lenient": "Lenient"}

router = APIRouter(prefix="/api", dependencies=CSRF)

REASON_TEXT = {
    "outside": "You are outside every allowed office circle.",
    "poor_accuracy": "Location is not accurate enough yet. Turn on Wi-Fi to improve indoor accuracy, check that precise location is on, and try again.",
    "too_soon": "You just tapped. Please wait {wait} seconds.",
    "rate_limited": "Too many taps. Please wait a minute.",
    "nonce_missing": "Security token missing. Reload the page.",
    "nonce_expired": "The page was open too long. Tap again.",
    "nonce_invalid": "Security check failed. Reload the page.",
    "nonce_replayed": "This tap was already used. Tap again.",
    "bad_reading": "Your location could not be read. Try again.",
    "no_locations": "No office is assigned to you. Contact your admin.",
    "device_unknown": "This device is not recognised. Sign out and sign in again.",
    "device_mismatch": "Check-in is locked to another phone. Ask your admin to reset your device.",
    "selfie_required": "A selfie is required to check in.",
    "selfie_invalid": "The selfie could not be read. Use the camera and try again.",
    "simulation_disabled": "Simulation is only available in demo mode.",
    "not_allowed": "Only employees can check in.",
}


def _today_summary(db: Session, user: User, cfg: settings_store.Cfg, h: dict) -> dict:
    today = att.local_today(cfg)
    taps = att.taps_for_day(db, user.id, today)
    tz = cfg.tz
    first = att.to_local(taps[0].ts, tz) if taps else None
    last = att.to_local(taps[-1].ts, tz) if len(taps) > 1 else None
    hours = round((taps[-1].ts - taps[0].ts).total_seconds() / 3600, 2) if len(taps) > 1 else 0
    return {
        "count": len(taps),
        "first": h["hm"](first), "firstAp": h["ap"](first), "last": h["hm"](last), "lastAp": h["ap"](last),
        "hours": h["dur"](hours),
        "timeline": [{"time": h["hm"](att.to_local(tp.ts, tz)), "ap": h["ap"](att.to_local(tp.ts, tz)),
                      "location": tp.location.name if tp.location else "", "flagged": tp.flagged} for tp in taps],
    }


@router.get("/checkin/nonce")
def get_nonce(user: User = Depends(employee), db: Session = Depends(get_db)):
    housekeeping.maybe_run(db)
    return JSONResponse({"ok": True, "nonce": nonce_mod.issue(user.id)})


@router.post("/checkin")
def do_checkin(request: Request, nonce: str = Form("", max_length=400), lat: str = Form("", max_length=40),
                     lng: str = Form("", max_length=40), accuracy: str = Form("", max_length=40), simulate: str = Form("", max_length=5),
                     selfie: UploadFile | None = File(None), user: User = Depends(employee), db: Session = Depends(get_db)):
    cfg = settings_store.load(db)
    h = make_helpers(lang_for(request, cfg))
    t = h["t"]
    data = None
    if selfie is not None and selfie.filename:
        data = selfie.file.read(get_settings().max_upload_mb * 1024 * 1024 + 1)
    token = request.cookies.get(DEVICE_COOKIE)
    new_token = None
    if not token:
        new_token = token = secrets.token_urlsafe(32)
    out = checkin.process(db, user, cfg, nonce=nonce, lat=lat, lng=lng, accuracy=accuracy, simulate=simulate in ("1", "true", "on"),
                          selfie=data, device_token=token, ip=client_ip(request), ua=request.headers.get("user-agent", ""))
    body: dict = {"ok": out.ok, "nonce": nonce_mod.issue(user.id)}
    if out.ok and out.tap is not None:
        lt = att.to_local(out.tap.ts, cfg.tz)
        body.update({
            "kind": out.kind, "time": h["hm"](lt), "ap": h["ap"](lt), "date": h["fdate"](lt.date(), "short"),
            "location": out.location, "distance": h["dist"](out.distance), "radius": h["dist"](out.radius),
            "accuracy": "±" + h["dist"](out.tap.accuracy), "flagged": out.flagged, "flagReason": out.tap.flag_reason,
            "simulated": out.tap.simulated, "today": _today_summary(db, user, cfg, h),
        })
        status = 200
    else:
        body.update({"reason": out.reason, "message": t(REASON_TEXT.get(out.reason, "Check-in failed."), wait=out.extra.get("wait", ""))})
        if out.reason in ("outside", "poor_accuracy") and "mode" in out.extra:
            body["message"] = location_message(t, h, out)
            body.update({"mode": out.extra["mode"], "distanceM": round(out.extra["dist"]), "accuracyM": round(out.extra["acc"])})
        status = 429 if out.reason in ("too_soon", "rate_limited") else (403 if out.reason == "not_allowed" else 422)
    resp = JSONResponse(body, status_code=status)
    if new_token:
        set_device_cookie(resp, new_token)
    return resp


@router.get("/me/today")
def me_today(request: Request, user: User = Depends(employee), db: Session = Depends(get_db)):
    cfg = settings_store.load(db)
    h = make_helpers(lang_for(request, cfg))
    return JSONResponse({"ok": True, **_today_summary(db, user, cfg, h)})


@router.get("/admin/live")
def live(request: Request, user: User = Depends(staff), db: Session = Depends(get_db)):
    cfg = settings_store.load(db)
    h = make_helpers(lang_for(request, cfg))
    return JSONResponse({"ok": True, **build_live(db, cfg, h, att.today_overview(db, cfg))})


def build_live(db: Session, cfg: settings_store.Cfg, h: dict, ov: dict) -> dict:
    t = h["t"]
    today = ov["today"]
    taps = db.scalars(select(Tap).where(Tap.local_date == today).order_by(Tap.ts.desc()).limit(12)).all()
    first_ids = {uid: tid for uid, tid in _first_tap_ids(db, today)}
    feed = []
    for tp in taps:
        lt = att.to_local(tp.ts, cfg.tz)
        is_first = first_ids.get(tp.user_id) == tp.id
        late = is_first and lt.time() > cfg.late_after and today.weekday() not in cfg.weekly_off
        feed.append({"name": tp.user.full_name, "initials": tp.user.initials, "color": (tp.user_id % 6) + 1,
                     "location": tp.location.name if tp.location else "", "time": h["hm"](lt) + " " + h["ap"](lt),
                     "badge": "b-warn" if (late or tp.low_accuracy) else ("b-ok" if is_first else "b-blue"),
                     "label": (t("Low accuracy") if tp.low_accuracy else t("Late check-in") if late else (t("Check-in") if is_first else t("Tap"))),
                     "flagged": tp.flagged, "lowAccuracy": bool(tp.low_accuracy), "accuracy": "±" + h["dist"](tp.accuracy)})
    c = ov["counts"]
    return {"feed": feed, "counts": {k: c.get(k, 0) for k in ("total", "present", "on_time", "late", "absent", "leave", "not_yet")},
            "where": [{"id": loc.id, "n": n} for loc, n in ov["where"]], "time": h["hm"](ov["now"]) + " " + h["ap"](ov["now"])}


def _first_tap_ids(db: Session, day):
    from sqlalchemy import func

    sub = select(Tap.user_id, func.min(Tap.ts).label("m")).where(Tap.local_date == day).group_by(Tap.user_id).subquery()
    return db.execute(select(Tap.user_id, Tap.id).join(sub, (Tap.user_id == sub.c.user_id) & (Tap.ts == sub.c.m))).all()
