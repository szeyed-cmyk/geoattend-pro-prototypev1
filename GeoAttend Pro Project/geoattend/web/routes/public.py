# GeoAttend Pro - GPS geofenced attendance PWA
# Developer: Syed Abue Tayeb Al-Zeyed
"""Public pages: landing, login/logout, demo logins, password change, language, about, health."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from ... import __version__
from ...config import get_settings
from ...models import User
from ...security import remember, sessions
from ...security.passwords import policy_errors, verify_password
from ...security.ratelimit import limiter
from ...security.uploads import safe_private_path
from ...services import audit, settings_store
from ...services.auth import authenticate
from ...services.users import change_own_password
from ..deps import any_user, client_ip, get_db, optional_user
from ..templating import flash, render
from .common import CSRF, home_for, login_user, redirect, safe_next

router = APIRouter(dependencies=CSRF)


LANDING_SHOTS = [  # key, eyebrow, title, image, summary, bullet points
    ("dashboard", "Admin panel",
      "Admin Dashboard", "admin-dashboard.jpg", "The day at a glance: totals, trends, live check-ins and office head counts.",
     ["Six KPI cards with trend pills", "Weekly attendance chart and today's split",
      "Live check-in feed with GPS accuracy", "\"Where is everyone?\" map with office circles"]),
    ("locations", "Admin panel",
      "Geofences & Maps", "admin-location-edit.jpg", "Create office circles from a Google Maps link, coordinates or the map pin.",
     ["Shared Google Maps short links (maps.app.goo.gl)", "Radius slider from 10 m up to 2 km",
      "Strict, Balanced and Lenient location modes", "Open to all or assigned employees only"]),
    ("punches", "Admin panel", "Missed-Punch Approvals", "admin-punch-requests.jpg", "Review missed check-ins and check-outs sent by employees.",
     ["Pending, approved and rejected tabs", "Approve or reject with an optional note",
      "Approved punches saved as manual taps", "Live attendance table for today"]),
    ("mobile", "Employee app - PWA", "Employee Mobile PWA", "", "Attendance calendar and missed-punch requests on the phone.",
     ["Month calendar coloured by status", "Totals for present, late, absent and hours",
      "\"Forgot to punch?\" request form", "Request status: pending, approved, rejected"]),
]


@router.get("/landing")
def landing_page(request: Request, user: User | None = Depends(optional_user)):
    """The product landing page. Always here; also the start page when LANDING_FIRST=true."""
    return render(request, "landing.html", {"shots": LANDING_SHOTS, "lang": "en", "app_home": home_for(user) if user else None})


@router.get("/")
def index(request: Request, user: User | None = Depends(optional_user)):
    if get_settings().landing_first:
        return landing_page(request, user)
    return redirect(home_for(user))


@router.get("/start")
def start(user: User | None = Depends(optional_user)):
    return redirect(home_for(user))


@router.get("/login")
def login_page(request: Request, next: str | None = None, user: User | None = Depends(optional_user)):
    if user is not None:
        return redirect(home_for(user))
    return render(request, "login.html", {"next": safe_next(next)})


@router.post("/login")
def login_post(request: Request, username: str = Form("", max_length=400), password: str = Form("", max_length=300),
               next: str = Form("", max_length=300), remember: str = Form("", max_length=8), db: Session = Depends(get_db)):
    ip = client_ip(request)
    user, err = authenticate(db, username, password, ip)
    if user is None:
        status = 429 if err == "too_many_attempts" else 400
        return render(request, "login.html", {"error": err, "username": username[:100], "next": safe_next(next), "remember": bool(remember)}, status=status)
    target = safe_next(next) if not user.must_change_password else None
    resp = redirect(target or home_for(user))
    login_user(request, db, user, resp, stay=bool(remember))
    if user.is_staff:
        audit.record(db, user, "login", user.username, "remember me" if remember else "", ip=ip)
    return resp


@router.post("/demo/login/{role}")
def demo_login(request: Request, role: str, remember: str = Form("", max_length=8), db: Session = Depends(get_db)):
    if not get_settings().demo_mode or role not in ("admin", "manager", "employee"):
        raise HTTPException(404)
    if not limiter.hit("demo-login:" + client_ip(request), 30, 600):
        raise HTTPException(429, "Too many requests")
    user = db.scalar(select(User).where(User.username == f"demo.{role}", User.is_demo.is_(True)))
    if user is None:  # pragma: no cover - demo seed always creates them
        raise HTTPException(404)
    resp = redirect(home_for(user))
    login_user(request, db, user, resp, stay=bool(remember))
    return resp


@router.post("/logout")
def logout(request: Request, db: Session = Depends(get_db)):
    """End the session and the remembered sign-in on the server, and clear the "Remember me" cookie (Max-Age=0)."""
    sessions.revoke(db, request.session.get("sid"))
    remember.revoke(db, request.cookies.get(remember.COOKIE))
    request.state.remember_cookie = ("", 0)
    lang = request.session.get("lang")
    request.session.clear()
    if lang:
        request.session["lang"] = lang
    resp = redirect("/login")
    # wipe the HTTP cache and the service-worker caches/storage for this origin (keeps the device cookie)
    resp.headers["Clear-Site-Data"] = '"cache", "storage"'
    return resp


@router.get("/change-password")
def change_pw_page(request: Request, user: User = Depends(any_user)):
    return render(request, "change_password.html")


@router.post("/change-password")
def change_pw(request: Request, current: str = Form("", max_length=300), new: str = Form("", max_length=300),
              confirm: str = Form("", max_length=300), user: User = Depends(any_user), db: Session = Depends(get_db)):
    errors: list[str] = []
    if not limiter.hit(f"pwchange:{user.id}", 10, 600):
        errors.append("too_many_attempts")
    elif not verify_password(user.password_hash, current):
        errors.append("err_current_password")
    else:
        errors += policy_errors(new, old_password=current)
        if new != confirm:
            errors.append("err_password_mismatch")
        if user.is_demo:
            errors.append("err_demo_locked")
    if errors:
        return render(request, "change_password.html", {"errors": errors}, status=400)
    stay = remember.belongs_to(db, request.cookies.get(remember.COOKIE), user.id)
    change_own_password(db, user, new, keep_session=None)  # signs out every session and remembered sign-in, including this one
    resp = redirect(home_for(user))
    login_user(request, db, user, resp, stay=stay)  # fresh session for this device only
    audit.record(db, user, "password_changed", user.username, ip=client_ip(request))
    flash(request, "ok", "msg_password_changed")
    return resp


@router.post("/lang")
def set_lang(request: Request, lang: str = Form("en", max_length=5), user: User | None = Depends(optional_user),
             db: Session = Depends(get_db)):
    if lang not in settings_store.LANGUAGES:
        lang = "en"
    request.session["lang"] = lang
    if user is not None:
        u = db.get(User, user.id)
        if u is not None:
            u.lang = lang
            db.commit()
            user.lang = lang
    ref = request.headers.get("referer", "")
    from urllib.parse import urlparse

    p = urlparse(ref)
    back = safe_next(p.path + (("?" + p.query) if p.query else "")) if p.netloc == request.headers.get("host") else None
    return redirect(back or "/start")


@router.get("/about")
def about(request: Request, user: User | None = Depends(optional_user)):
    return render(request, "about.html")


@router.get("/healthz")
def healthz():
    return JSONResponse({"ok": True, "version": __version__})


@router.get("/brand/logo")
def brand_logo(db: Session = Depends(get_db)):
    cfg = settings_store.load(db)
    p = safe_private_path(get_settings().data_dir / "brand", cfg.logo) if cfg.logo else None
    if p is None:
        raise HTTPException(404)
    return FileResponse(p, media_type="image/jpeg", headers={"Cache-Control": "public, max-age=3600"})
