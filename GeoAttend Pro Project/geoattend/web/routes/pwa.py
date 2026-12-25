# GeoAttend Pro - GPS geofenced attendance PWA
# Developer: Syed Abue Tayeb Al-Zeyed
"""PWA plumbing: web app manifest and the service worker (served from / so its scope is the whole app)."""
from __future__ import annotations

from functools import cache
from pathlib import Path

from fastapi import APIRouter
from fastapi.responses import JSONResponse, RedirectResponse, Response

from ... import __version__
from ...branding import APP_NAME

router = APIRouter()
STATIC = Path(__file__).resolve().parent.parent / "static"


@router.get("/manifest.webmanifest")
def manifest():
    data = {
        "id": "/",
        "name": APP_NAME,
        "short_name": "GeoAttend",
        "description": "GPS geofenced attendance - tap once, verified by the server.",
        "start_url": "/start?source=pwa",
        "scope": "/",
        "display": "standalone",
        "orientation": "portrait",
        "background_color": "#F5F7FB",
        "theme_color": "#1D4ED8",
        "lang": "en",
        "categories": ["business", "productivity"],
        "icons": [
            {"src": f"/static/icons/icon-192.png?v={__version__}", "sizes": "192x192", "type": "image/png", "purpose": "any"},
            {"src": f"/static/icons/icon-512.png?v={__version__}", "sizes": "512x512", "type": "image/png", "purpose": "any"},
            {"src": f"/static/icons/maskable-512.png?v={__version__}", "sizes": "512x512", "type": "image/png", "purpose": "maskable"},
        ],
        "shortcuts": [{"name": "Check in", "url": "/app", "icons": [{"src": f"/static/icons/icon-192.png?v={__version__}", "sizes": "192x192"}]}],
    }
    return JSONResponse(data, media_type="application/manifest+json", headers={"Cache-Control": "public, max-age=3600"})


@cache
def _sw_source() -> str:
    return (STATIC / "js" / "sw-src.js").read_text(encoding="utf-8").replace("__VERSION__", __version__)


@router.get("/sw.js")
def service_worker():
    return Response(_sw_source(), media_type="text/javascript",
                    headers={"Cache-Control": "no-cache", "Service-Worker-Allowed": "/"})


@router.get("/favicon.ico")
def favicon():
    return RedirectResponse(f"/static/icons/icon-192.png?v={__version__}", status_code=301)


@router.get("/robots.txt")
def robots():
    return Response("User-agent: *\nDisallow: /app\nDisallow: /admin\nDisallow: /api\n", media_type="text/plain",
                    headers={"Cache-Control": "public, max-age=86400"})
