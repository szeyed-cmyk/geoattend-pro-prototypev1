# GeoAttend Pro - GPS geofenced attendance PWA
# Developer: Syed Abue Tayeb Al-Zeyed
"""FastAPI application factory."""
from __future__ import annotations

import logging
from pathlib import Path
from urllib.parse import quote

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.sessions import SessionMiddleware

from ..branding import APP_NAME
from ..config import get_settings
from ..security.headers import SecurityHeadersMiddleware
from .deps import Forbidden, LoginRequired, PasswordChangeRequired
from .middleware import BodyLimitMiddleware, RememberCookieMiddleware
from .templating import render

log = logging.getLogger("geoattend")
HERE = Path(__file__).parent

ERROR_TEXT = {400: "Bad request", 403: "Access denied", 404: "Page not found", 405: "Not allowed", 413: "File too large",
              429: "Too many requests", 500: "Something went wrong"}


def _is_api(request: Request) -> bool:
    return request.url.path.startswith("/api/") or "application/json" in request.headers.get("accept", "")


def error_response(request: Request, status: int, message: str | None = None):
    msg = message or ERROR_TEXT.get(status, "Error")
    if _is_api(request):
        return JSONResponse({"ok": False, "error": msg}, status_code=status)
    try:
        return render(request, "error.html", {"code": status, "message": msg}, status=status)
    except Exception:  # pragma: no cover - last-resort fallback, never leak details
        log.exception("error page failed")
        return JSONResponse({"ok": False, "error": msg}, status_code=status)


def create_app() -> FastAPI:
    s = get_settings()
    logging.basicConfig(level=getattr(logging, s.log_level.upper(), logging.INFO),
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    from ..bootstrap import init_data
    from .routes import admin, api, backup, employee, leave_requests, people, public, punches, pwa, reports, setup

    init_data()
    if s.secret_generated:
        log.warning("SECRET_KEY is not set - using a temporary key; sessions reset on restart. Run tools/make_env.py.")

    app = FastAPI(title=APP_NAME, docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(SessionMiddleware, secret_key=s.secret_key, session_cookie="ga_session",
                       max_age=None,  # a session-only cookie; "Remember me" uses its own cookie (security/remember.py)
                       same_site="none" if s.framed else "lax", https_only=s.cookie_secure)
    app.add_middleware(RememberCookieMiddleware, settings=s)
    app.add_middleware(BodyLimitMiddleware, max_bytes=(s.max_upload_mb + 1) * 1024 * 1024,
                       routes={} if s.demo_mode else {backup.IMPORT_PATH: (s.max_db_import_mb + 1) * 1024 * 1024})
    app.add_middleware(SecurityHeadersMiddleware, settings=s)
    app.mount("/static", StaticFiles(directory=str(HERE / "static")), name="static")

    @app.middleware("http")
    async def _first_run_setup(request: Request, call_next):
        """1.0.3: until the first admin exists (normal mode), send every page to the one-time /setup page."""
        from ..bootstrap import setup_needed

        if not s.demo_mode and not setup.exempt(request.url.path) and setup_needed():
            if request.url.path.startswith("/api/"):
                return JSONResponse({"ok": False, "error": "setup_required"}, status_code=503)
            return RedirectResponse("/setup", status_code=303)
        return await call_next(request)

    for r in (setup.router, public.router, pwa.router, employee.router, api.router, admin.router, people.router, punches.router, leave_requests.router,
              reports.router, backup.router):
        app.include_router(r)

    @app.exception_handler(LoginRequired)
    async def _login(request: Request, exc: LoginRequired):
        if _is_api(request):
            return JSONResponse({"ok": False, "error": "login_required"}, status_code=401)
        nxt = request.url.path
        return RedirectResponse("/login?next=" + quote(nxt, safe="/"), status_code=303)

    @app.exception_handler(PasswordChangeRequired)
    async def _pw(request: Request, exc: PasswordChangeRequired):
        if _is_api(request):
            return JSONResponse({"ok": False, "error": "password_change_required"}, status_code=403)
        return RedirectResponse("/change-password", status_code=303)

    @app.exception_handler(Forbidden)
    async def _forbidden(request: Request, exc: Forbidden):
        return error_response(request, 403)

    @app.exception_handler(StarletteHTTPException)
    async def _http(request: Request, exc: StarletteHTTPException):
        detail = exc.detail if isinstance(exc.detail, str) and exc.status_code in (400, 403, 409, 413, 429) else None
        return error_response(request, exc.status_code, detail)

    @app.exception_handler(RequestValidationError)
    async def _validation(request: Request, exc: RequestValidationError):
        return error_response(request, 400)

    @app.exception_handler(Exception)
    async def _crash(request: Request, exc: Exception):
        log.exception("unhandled error on %s", request.url.path)
        return error_response(request, 500)

    return app
