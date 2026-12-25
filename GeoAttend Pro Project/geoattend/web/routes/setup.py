# GeoAttend Pro - GPS geofenced attendance PWA
# Developer: Syed Abue Tayeb Al-Zeyed
"""1.0.3 first-run setup: the admin creates the first admin password on a one-time /setup page (normal mode only).

No default admin password is generated, printed or saved any more. Once an admin exists, /setup is gone (404)."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import RedirectResponse
from sqlalchemy.orm import Session

from ...bootstrap import create_first_admin, setup_needed
from ...config import get_settings
from ...security.passwords import policy_errors
from ...security.ratelimit import limiter
from ...services.users import clean_text, normalize_username, username_errors
from ..deps import client_ip, get_db
from ..templating import render
from .common import CSRF, home_for, login_user

router = APIRouter(dependencies=CSRF)

EXEMPT_PREFIXES = ("/static/", "/setup", "/landing", "/about", "/healthz", "/manifest.webmanifest", "/sw.js", "/favicon.ico", "/robots.txt",
                   "/brand/", "/lang", "/offline")


def exempt(path: str) -> bool:
    return path == "/static" or path.startswith(EXEMPT_PREFIXES) or (path == "/" and get_settings().landing_first)


def _closed() -> None:
    if get_settings().demo_mode or not setup_needed():
        raise HTTPException(404)


def _form(request: Request, errors: list[str] | None = None, username: str = "admin", full_name: str = "",
          status: int = 200):
    return render(request, "setup.html", {"errors": errors or [], "username": username, "full_name": full_name},
                  status=status)


@router.get("/setup")
def setup_page(request: Request):
    _closed()
    return _form(request, username=(get_settings().admin_username or "admin"))


@router.post("/setup")
def setup_submit(request: Request, username: str = Form("", max_length=400), full_name: str = Form("", max_length=200),
                 password: str = Form("", max_length=300), confirm: str = Form("", max_length=300), remember: str = Form("", max_length=8),
                 db: Session = Depends(get_db)):
    _closed()
    ip = client_ip(request)
    username = normalize_username(username)
    full_name = clean_text(full_name, 120)
    errors: list[str] = []
    if not limiter.hit("setup:" + ip, 10, 600):
        return _form(request, ["too_many_attempts"], username, full_name, status=429)
    if not full_name:
        errors.append("err_name_required")
    errors += username_errors(username)
    errors += policy_errors(password)
    if password != confirm:
        errors.append("err_password_mismatch")
    if errors:
        return _form(request, errors, username, full_name, status=400)
    user, err = create_first_admin(username, full_name, password, ip)
    if user is None:
        if err == "closed":
            return RedirectResponse("/login", status_code=303)
        return _form(request, [err], username, full_name, status=400)
    resp = RedirectResponse(home_for(user), status_code=303)
    login_user(request, db, user, resp, stay=bool(remember))
    return resp
