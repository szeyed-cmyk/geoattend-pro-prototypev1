# GeoAttend Pro - GPS geofenced attendance PWA
# Developer: Syed Abue Tayeb Al-Zeyed
"""Employee pages: home (check-in), my attendance, profile. Employees only ever see their own data."""
from __future__ import annotations

import datetime as dt

from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from ...config import get_settings
from ...models import User
from ...security import nonce as nonce_mod
from ...services import attendance as att
from ...services import checkin, settings_store
from ...services.checkin import allowed_locations
from ..deps import employee, get_db
from ..templating import make_helpers, render
from .common import CSRF

router = APIRouter(prefix="/app", dependencies=CSRF)

JS_KEYS = ["You are inside {name}", "You are {dist} from the nearest office", "{dist} from the centre · GPS ±{acc}",
           "{name} · allowed radius {r}. Move about {more} closer to check in.", "Waiting for GPS…", "Out of range",
           "Check In", "Tap again", "Location permission is blocked. Allow location for this site in your browser settings, then reload.",
           "Your browser could not get a GPS fix. Go outdoors or near a window and try again.",
           "GPS needs a secure (HTTPS) connection. Ask your admin for the https:// link.", "Improving location… (±{acc})",
           "Tap to improve location (±{acc})", "Precise location is off",
           "Your phone only shares an approximate position (±{acc}). Turn on precise location:", "Android", "iPhone",
           "Open Settings > Location and turn on \"Google Location Accuracy\" (or \"Improve Location Accuracy\").",
           "In Chrome, tap the lock icon next to the address > Permissions > Location > turn on \"Use precise location\".",
           "Open Settings > Privacy & Security > Location Services and make sure it is on.",
           "Tap Safari Websites, choose \"While Using the App\" and turn on \"Precise Location\".",
           "Location permission is blocked", "How to allow it",
           "Tap the lock (or tune) icon next to the address in the browser, open Permissions / Site settings and set Location to Allow.",
           "Android: Settings > Apps > your browser > Permissions > Location > Allow. Keep the phone's Location switch on.",
           "iPhone: Settings > Privacy & Security > Location Services > Safari Websites > While Using the App.",
           "Then reload this page.", "Location is not accurate enough yet (±{acc})",
           "Turn on Wi-Fi to improve indoor accuracy. Wi-Fi does not need to be connected to a network.",
           "Also check that precise location is on, and move near a window if you can. Then tap again.",
           "This browser cannot share your location. Use Chrome or Safari.",
           "Waiting for your phone's location. Turn on Location and Wi-Fi, then wait a few seconds.",
           "Checked in at", "Tap saved at", "Have a great day, {name}!", "Your last tap counts as check-out. Tap again any time before you leave.",
           "This was your first tap today, so it counts as check-in. Tap again any time - your last tap becomes check-out.",
           "Network problem - your tap was not saved. Try again.", "Edge", "Centre", "Simulated position (demo)",
           "Flagged for review: {reason}", "of {r}", "Take a selfie to check in", "Locating…", "No office assigned - contact your admin.",
           "Not saved: {reason}", "Location is turned off or unavailable"]


def greeting(now: dt.datetime) -> str:
    return "Good morning" if now.hour < 12 else ("Good afternoon" if now.hour < 17 else "Good evening")


@router.get("")
def home(request: Request, user: User = Depends(employee), db: Session = Depends(get_db)):
    s = get_settings()
    cfg = settings_store.load(db)
    lang = request.session.get("lang") or user.lang or cfg.language
    h = make_helpers(user.lang or lang)
    now_l = att.local_now(cfg)
    today = now_l.date()
    taps = att.taps_for_day(db, user.id, today)
    first = att.to_local(taps[0].ts, cfg.tz) if taps else None
    last = att.to_local(taps[-1].ts, cfg.tz) if len(taps) > 1 else None
    hours = round((taps[-1].ts - taps[0].ts).total_seconds() / 3600, 2) if len(taps) > 1 else 0.0
    locs = allowed_locations(db, user)
    t = h["t"]
    page = {
        "locations": [{"id": loc.id, "name": loc.name, "lat": loc.lat, "lng": loc.lng, "r": loc.radius_m, "address": loc.address,
                       "acc": loc.min_accuracy_m or None, "mode": checkin.mode_for(loc, cfg)} for loc in locs],
        "nonce": nonce_mod.issue(user.id),
        "minAcc": cfg.min_accuracy,
        "simulate": bool(s.demo_mode and user.is_demo),
        "selfie": cfg.selfie_required,
        "tiles": {"url": s.map_tile_url, "attribution": s.map_attribution},
        "serverNow": now_l.isoformat(),
        "firstName": user.full_name.split()[0] if user.full_name else "",
        "lang": user.lang or lang,
        "t": {k: t(k) for k in JS_KEYS},
        "units": {"m": t("m_unit"), "km": t("km_unit"), "AM": t("AM"), "PM": t("PM")},
    }
    return render(request, "emp_home.html", {"tab": "home", "page": page, "taps": taps, "first": first, "last": last,
                                             "hours": hours, "locs": locs, "greet": greeting(now_l), "now_local": now_l}, cfg=cfg)


@router.get("/attendance")
def my_attendance(request: Request, month: str | None = None, f: str = "all", user: User = Depends(employee), db: Session = Depends(get_db)):
    cfg = settings_store.load(db)
    now_l = att.local_now(cfg)
    today = now_l.date()
    year, mon = today.year, today.month
    if month:
        try:
            y, m = (int(x) for x in month.split("-", 1))
            if 2000 <= y <= 2100 and 1 <= m <= 12:
                year, mon = y, m
        except ValueError:
            pass
    start, end = att.month_bounds(year, mon)
    if start > today:
        start, end = att.month_bounds(today.year, today.month)
        year, mon = today.year, today.month
    days = att.user_days(db, user, cfg, start, min(end, today))
    summary = att.summarize(days)
    by_day = {d.day: d.status for d in days}
    cal = [{"day": d, "status": by_day.get(d, "future")} for d in att.daterange(start, end)]
    shown = [d for d in reversed(days) if d.status not in ("future", "not_joined")]
    if f in ("on_time", "late", "absent", "leave"):
        shown = [d for d in shown if d.status == f]
    prev_m = (start - dt.timedelta(days=1)).strftime("%Y-%m")
    next_start = end + dt.timedelta(days=1)
    next_m = next_start.strftime("%Y-%m") if next_start <= today else None
    taps = att.taps_for_day(db, user.id, today)
    tz = cfg.tz
    today_res = next((d for d in days if d.day == today), None)
    return render(request, "emp_attendance.html", {
        "tab": "att", "days": shown, "summary": summary, "lead": start.weekday(), "cal": cal, "month_start": start, "prev_m": prev_m, "next_m": next_m,
        "cur_m": start.strftime("%Y-%m"), "f": f, "today_taps": [(tp, att.to_local(tp.ts, tz)) for tp in taps], "today": today,
        "today_res": today_res, "now_local": now_l}, cfg=cfg)


@router.get("/profile")
def profile(request: Request, user: User = Depends(employee), db: Session = Depends(get_db)):
    cfg = settings_store.load(db)
    locs = allowed_locations(db, user)
    return render(request, "emp_profile.html", {"tab": "me", "locs": locs}, cfg=cfg)
