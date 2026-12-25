# GeoAttend Pro - GPS geofenced attendance PWA
# Developer: Syed Abue Tayeb Al-Zeyed
"""Jinja2 environment, i18n helpers, flash messages and the render() helper."""
from __future__ import annotations

import datetime as dt
from functools import partial
from pathlib import Path

from fastapi import Request
from fastapi.templating import Jinja2Templates
from markupsafe import Markup

from .. import __version__
from ..branding import APP_NAME, DEVELOPER_CREDIT, TAGLINE
from ..config import get_settings
from ..db import session_factory
from ..i18n import digits, translate
from ..security.csrf import csrf_token
from ..services import settings_store
from .icons import icon, sprite

HERE = Path(__file__).parent
templates = Jinja2Templates(directory=str(HERE / "templates"))
env = templates.env
def relpath(value: object) -> str:
    """Server-made link -> path without the leading slash (templates write href="/{{ x|relpath }}").
    Blocks scheme URLs (javascript:, http:) and protocol-relative //host links."""
    s = str(value or "").replace("\\", "/").lstrip("/")
    head = s.split("/", 1)[0].split("?", 1)[0]
    return "" if ":" in head else s


env.filters["relpath"] = relpath
env.globals.update(APP_NAME=APP_NAME, VERSION=__version__, DEVELOPER=DEVELOPER_CREDIT, TAGLINE=TAGLINE, ic=icon, sprite=sprite)

MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"]
DOW = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]


def static_url(path: str) -> str:
    return f"/static/{path}?v={__version__}"


env.globals["static"] = static_url
env.globals["tr_lang"] = translate  # tr_lang(code, text): text in a given language (settings preview)


def flash(request: Request, kind: str, key: str, **kw: object) -> None:
    items = list(request.session.get("flash", []))[-4:]
    items.append([kind, key, {k: str(v) for k, v in kw.items()}])
    request.session["flash"] = items


def pop_flash(request: Request) -> list:
    return request.session.pop("flash", []) if "flash" in request.session else []


def lang_for(request: Request, cfg: settings_store.Cfg) -> str:
    user = getattr(request.state, "user", None)
    lang = (user.lang if user is not None and user.lang else None) or request.session.get("lang") or cfg.language
    return lang if lang in settings_store.LANGUAGES else "en"


def load_cfg() -> settings_store.Cfg:
    with session_factory()() as db:
        return settings_store.load(db)


def make_helpers(lang: str):
    t = partial(translate, lang)

    def num(v: object) -> str:
        return digits(lang, v)

    def hm(d: dt.datetime | dt.time | None, ampm: bool = True) -> str:
        if d is None:
            return "--:--"
        s = d.strftime("%I:%M") if ampm else d.strftime("%H:%M")
        return num(s)

    def ap(d: dt.datetime | dt.time | None) -> str:
        return "" if d is None else t(d.strftime("%p"))

    def dur(hours: float | None) -> str:
        if not hours:
            return num("0h 00m") if lang == "en" else num("0") + t("h") + " " + num("00") + t("m")
        m = int(round(hours * 60))
        return num(f"{m // 60}") + t("h") + " " + num(f"{m % 60:02d}") + t("m")

    def dist(m: float | None) -> str:
        if m is None:
            return "-"
        return num(f"{round(m)} ") + t("m_unit") if m < 1000 else num(f"{m / 1000:.1f} ") + t("km_unit")

    def fdate(d: dt.date | dt.datetime | None, style: str = "long") -> str:
        if d is None:
            return ""
        mon = t(MONTHS[d.month - 1])
        day = t(DOW[d.weekday()])
        if style == "long":
            return f"{day}, {num(d.day)} {mon} {num(d.year)}"
        if style == "short":
            return f"{t(DOW[d.weekday()][:3])}, {num(d.day)} {t(MONTHS[d.month - 1][:3])}"
        if style == "month":
            return f"{mon} {num(d.year)}"
        return num(d.isoformat())

    return {"t": t, "num": num, "hm": hm, "ap": ap, "dur": dur, "dist": dist, "fdate": fdate}


def render(request: Request, name: str, ctx: dict | None = None, status: int = 200, cfg: settings_store.Cfg | None = None):
    s = get_settings()
    cfg = cfg or load_cfg()
    lang = lang_for(request, cfg)
    context = {
        "request": request,
        "lang": lang,
        "langs": settings_store.LANGUAGES,
        "csrf": csrf_token(request),
        "user": getattr(request.state, "user", None),
        "cfg": cfg,
        "settings": s,
        "demo": s.demo_mode,
        "framed": s.framed,
        "flashes": pop_flash(request),
        "path": request.url.path,
        **make_helpers(lang),
    }
    if ctx:
        context.update(ctx)
    return templates.TemplateResponse(request, name, context, status_code=status)


def json_script(element_id: str, data: object) -> Markup:
    """Page data for JS as an HTML-escaped attribute, so pages contain no inline <script> block of any kind."""
    import json

    return Markup('<div hidden id="%s" data-json="%s"></div>') % (element_id, json.dumps(data, ensure_ascii=False, default=str))


env.globals["json_script"] = json_script
