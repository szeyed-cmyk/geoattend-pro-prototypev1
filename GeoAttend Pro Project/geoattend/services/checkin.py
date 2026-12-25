# GeoAttend Pro - GPS geofenced attendance PWA
# Developer: Syed Abue Tayeb Al-Zeyed
"""Check-in / check-out tap processing. The server decides everything: time, distance, accuracy, replay, device."""
from __future__ import annotations

import datetime as dt
import hashlib
import math
import secrets
from dataclasses import dataclass, field

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..models import Location, Tap, TapRejection, User, user_locations, utcnow
from ..security import nonce as nonce_mod
from ..security.ratelimit import limiter
from ..security.uploads import UploadError, reencode_image, save_private_image
from . import geo
from .attendance import to_local
from .settings_store import MODE_ACCURACY_CAP, Cfg

DEMO_SIM_LOCATION = "Project Office 1"
LOW_ACCURACY_FLAG_M = 50.0  # accepted taps with a coarser reading are flagged "low accuracy" for review


@dataclass
class Outcome:
    ok: bool
    reason: str = ""
    kind: str = ""  # "in" (first tap of the day) or "out" (later tap)
    tap: Tap | None = None
    location: str = ""
    distance: float | None = None
    radius: int | None = None
    flagged: bool = False
    extra: dict = field(default_factory=dict)


def mode_for(loc: Location, cfg: Cfg) -> str:
    return loc.location_mode if loc.location_mode in ("strict", "balanced", "lenient") else cfg.location_mode


def strict_limit(loc: Location, cfg: Cfg) -> float:
    return float(loc.min_accuracy_m) if loc.min_accuracy_m else cfg.min_accuracy


def evaluate(loc: Location, cfg: Cfg, dist: float, acc: float) -> tuple[str, dict]:
    """Apply the office's location check mode. Returns ("", info) when accepted, else (reason, info).

    strict:   distance <= radius AND accuracy <= limit (office override or company setting)
    balanced: distance <= radius + min(accuracy, radius) AND accuracy <= 500 m   (default)
    lenient:  distance - accuracy <= radius AND accuracy <= 1500 m
    info["low"] marks an accepted tap that is weaker than the strict limit or outside the radius (flagged for review).
    """
    mode = mode_for(loc, cfg)
    radius = float(loc.radius_m)
    limit = strict_limit(loc, cfg)
    info: dict = {"mode": mode, "dist": dist, "acc": acc, "radius": radius, "name": loc.name}
    if mode == "strict":
        cap, allowed = limit, radius
    elif mode == "balanced":
        cap, allowed = MODE_ACCURACY_CAP["balanced"], radius + min(acc, radius)
    else:
        cap, allowed = MODE_ACCURACY_CAP["lenient"], radius + acc
    info.update({"cap": cap, "allowed": allowed, "low": False})
    if acc > cap:
        info["detail"] = f"{loc.name}: {mode}, accuracy {acc:.0f} m > cap {cap:.0f} m"
        return "poor_accuracy", info
    if dist > allowed:
        info["detail"] = f"{loc.name}: {mode}, {dist:.0f} m away, allowed up to {allowed:.0f} m"
        return "outside", info
    # "low accuracy": weaker than the strict limit, outside the radius, or simply coarser than a good fix (> 50 m)
    info["low"] = acc > min(limit, LOW_ACCURACY_FLAG_M) or dist > radius
    return "", info


def allowed_locations(db: Session, user: User) -> list[Location]:
    q = select(Location).where(Location.is_active.is_(True))
    if not user.all_locations:
        assigned = select(user_locations.c.location_id).where(user_locations.c.user_id == user.id)
        q = q.where(or_(Location.open_to_all.is_(True), Location.id.in_(assigned)))
    return list(db.scalars(q.order_by(Location.name)).all())


def device_hash(token: str) -> str:
    return hashlib.sha256(("ga-dev:" + token).encode()).hexdigest()


def _f(v: object) -> float | None:
    try:
        x = float(v)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) else None


def _reject(db: Session, user: User, reason: str, ip: str, *, lat=None, lng=None, acc=None, dist=None, detail="") -> Outcome:
    db.add(TapRejection(user_id=user.id, reason=reason, detail=detail[:200], lat=lat, lng=lng, accuracy=acc,
                        distance_m=None if dist is None else round(dist, 1), ip=ip[:64]))
    db.commit()
    return Outcome(False, reason, distance=dist)


def demo_point(db: Session, user: User) -> tuple[float, float, float] | None:
    loc = db.scalar(select(Location).where(Location.name == DEMO_SIM_LOCATION, Location.is_active.is_(True)))
    if loc is None:
        locs = allowed_locations(db, user)
        if not locs:
            return None
        loc = locs[0]
    ang = secrets.randbelow(360) * math.pi / 180
    r = secrets.randbelow(min(20, max(1, loc.radius_m // 3)))
    lat, lng = geo.offset(loc.lat, loc.lng, r * math.cos(ang), r * math.sin(ang))
    return lat, lng, 8.0


def process(db: Session, user: User, cfg: Cfg, *, nonce: str | None, lat: object, lng: object, accuracy: object,
            simulate: bool = False, selfie: bytes | None = None, device_token: str | None = None,
            ip: str = "", ua: str = "") -> Outcome:
    s = get_settings()
    if user.role != "employee" or not user.is_active:
        return Outcome(False, "not_allowed")
    if not limiter.hit(f"tap:{user.id}", 6, 60):
        return _reject(db, user, "rate_limited", ip)
    bad = nonce_mod.consume(db, nonce, user.id)
    if bad:
        return _reject(db, user, bad, ip)
    if simulate:
        if not (s.demo_mode and user.is_demo):
            return _reject(db, user, "simulation_disabled", ip)
        pt = demo_point(db, user)
        if pt is None:
            return _reject(db, user, "no_locations", ip)
        flat, flng, facc = pt
    else:
        flat, flng, facc = _f(lat), _f(lng), _f(accuracy)
        if flat is None or flng is None or facc is None or not geo.valid_point(flat, flng) or facc <= 0:
            return _reject(db, user, "bad_reading", ip)
    now = utcnow()
    last = db.scalar(select(Tap).where(Tap.user_id == user.id).order_by(Tap.ts.desc()).limit(1))
    if last is not None and cfg.cooldown and (now - last.ts).total_seconds() < cfg.cooldown:
        wait = int(cfg.cooldown - (now - last.ts).total_seconds()) + 1
        out = _reject(db, user, "too_soon", ip, lat=flat, lng=flng, acc=facc, detail=f"wait {wait}s")
        out.extra["wait"] = wait
        return out
    locs = allowed_locations(db, user)
    if not locs:
        return _reject(db, user, "no_locations", ip, lat=flat, lng=flng, acc=facc)
    loc, dist = geo.nearest(locs, flat, flng)
    assert loc is not None  # nosec B101  # locs is non-empty
    verdict, info = evaluate(loc, cfg, dist, facc)
    if verdict:
        out = _reject(db, user, verdict, ip, lat=flat, lng=flng, acc=facc, dist=dist, detail=info["detail"])
        out.location, out.radius = loc.name, loc.radius_m
        out.extra.update(info)
        return out
    low_accuracy = bool(info["low"])
    if cfg.device_binding:
        if not device_token or len(device_token) > 100:
            return _reject(db, user, "device_unknown", ip, lat=flat, lng=flng, acc=facc)
        dh = device_hash(device_token)
        if user.device_hash is None:
            user.device_hash, user.device_bound_at = dh, now
        elif not secrets.compare_digest(user.device_hash, dh):
            return _reject(db, user, "device_mismatch", ip, lat=flat, lng=flng, acc=facc)
    selfie_name = None
    if cfg.selfie_required or selfie:
        if not selfie:
            return _reject(db, user, "selfie_required", ip, lat=flat, lng=flng, acc=facc)
        try:
            clean = reencode_image(selfie, min(s.max_upload_mb, 5))
        except UploadError as exc:
            return _reject(db, user, "selfie_invalid", ip, detail=str(exc))
        selfie_name = save_private_image(clean, s.data_dir / "selfies")
    flagged, why = False, ""
    if low_accuracy:
        flagged, why = True, f"low accuracy +/-{facc:.0f} m" + (f", {dist - loc.radius_m:.0f} m outside radius" if dist > loc.radius_m else "")
    if last is not None:
        secs = max((now - last.ts).total_seconds(), 1.0)
        jump = geo.haversine(last.lat, last.lng, flat, flng)
        kmh = jump / secs * 3.6
        if jump > 1000 and kmh > cfg.max_speed:
            flagged, why = True, f"impossible jump {jump / 1000:.1f} km at {kmh:.0f} km/h"
    local_date = to_local(now, cfg.tz).date()
    first_today = db.scalar(select(Tap.id).where(Tap.user_id == user.id, Tap.local_date == local_date).limit(1)) is None
    tap = Tap(user_id=user.id, location_id=loc.id, ts=now, local_date=local_date, lat=round(flat, 6), lng=round(flng, 6),
              accuracy=round(facc, 1), distance_m=round(dist, 1), simulated=bool(simulate), flagged=flagged, low_accuracy=low_accuracy,
              flag_reason=why, selfie_path=selfie_name, ip=ip[:64], user_agent=ua[:160])
    db.add(tap)
    db.commit()
    return Outcome(True, "", "in" if first_today else "out", tap, loc.name, dist, loc.radius_m, flagged)


def purge_old_rejections(db: Session, days: int = 180) -> None:
    db.query(TapRejection).filter(TapRejection.ts < utcnow() - dt.timedelta(days=days)).delete()
    db.commit()
