# GeoAttend Pro - GPS geofenced attendance PWA
# Developer: Syed Abue Tayeb Al-Zeyed
"""Company settings stored in the app_settings table, with validation and a short in-process cache."""
from __future__ import annotations

import datetime as dt
import json
import threading
import time
from dataclasses import dataclass
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError, available_timezones

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import AppSetting

LANGUAGES = {"en": "English", "es": "Español", "fr": "Français", "pt": "Português", "zh": "简体中文",
             "vi": "Tiếng Việt", "ko": "한국어", "ar": "العربية", "hi": "हिन्दी", "bn": "বাংলা"}
LOCATION_MODES = ("strict", "balanced", "lenient")
MODE_ACCURACY_CAP = {"balanced": 500.0, "lenient": 1500.0}
DEFAULTS: dict[str, object] = {
    "company_name": "GeoAttend Pro",
    "timezone": "Asia/Dhaka",
    "work_start": "09:00",
    "work_end": "18:00",
    "late_grace_min": 15,
    "absent_after": "11:00",
    "min_accuracy_m": 150,  # strict-mode limit, and the "low accuracy" threshold in every mode
    "location_mode": "balanced",  # strict | balanced | lenient  # 1.0.1: phones indoors often report 30-150 m from Wi-Fi / mobile networks
    "tap_cooldown_s": 60,
    "max_speed_kmh": 150,
    "weekly_off": [4, 5],  # Monday=0 ... Friday=4, Saturday=5
    "language": "en",
    "device_binding": False,
    "selfie_required": False,
    "logo": "",
}
_cache: dict[str, object] | None = None
_cache_at = 0.0
_lock = threading.Lock()
TTL = 5.0


def _parse_hm(v: str) -> dt.time:
    h, m = str(v).split(":")
    return dt.time(int(h), int(m))


@dataclass
class Cfg:
    raw: dict[str, object]

    def __getitem__(self, k: str) -> object:
        return self.raw[k]

    @property
    def company_name(self) -> str:
        return str(self.raw["company_name"])

    @property
    def tz(self) -> ZoneInfo:
        try:
            return ZoneInfo(str(self.raw["timezone"]))
        except (ZoneInfoNotFoundError, ValueError):  # pragma: no cover - validated on save
            return ZoneInfo("UTC")

    @property
    def work_start(self) -> dt.time:
        return _parse_hm(str(self.raw["work_start"]))

    @property
    def work_end(self) -> dt.time:
        return _parse_hm(str(self.raw["work_end"]))

    @property
    def absent_after(self) -> dt.time:
        return _parse_hm(str(self.raw["absent_after"]))

    @property
    def late_after(self) -> dt.time:
        base = dt.datetime.combine(dt.date(2000, 1, 1), self.work_start) + dt.timedelta(minutes=int(self.raw["late_grace_min"]))  # type: ignore[arg-type]
        return base.time()

    @property
    def weekly_off(self) -> set[int]:
        return {int(x) for x in self.raw["weekly_off"]}  # type: ignore[union-attr]

    @property
    def min_accuracy(self) -> float:
        return float(self.raw["min_accuracy_m"])  # type: ignore[arg-type]

    @property
    def location_mode(self) -> str:
        m = str(self.raw.get("location_mode") or "balanced")
        return m if m in LOCATION_MODES else "balanced"

    @property
    def cooldown(self) -> int:
        return int(self.raw["tap_cooldown_s"])  # type: ignore[call-overload]

    @property
    def max_speed(self) -> float:
        return float(self.raw["max_speed_kmh"])  # type: ignore[arg-type]

    @property
    def language(self) -> str:
        return str(self.raw["language"])

    @property
    def device_binding(self) -> bool:
        return bool(self.raw["device_binding"])

    @property
    def selfie_required(self) -> bool:
        return bool(self.raw["selfie_required"])

    @property
    def logo(self) -> str:
        return str(self.raw.get("logo") or "")


def load(db: Session, fresh: bool = False) -> Cfg:
    global _cache, _cache_at
    with _lock:
        if not fresh and _cache is not None and time.monotonic() - _cache_at < TTL:
            return Cfg(dict(_cache))
    data = dict(DEFAULTS)
    for row in db.scalars(select(AppSetting)).all():
        if row.key in DEFAULTS:
            try:
                data[row.key] = json.loads(row.value)
            except ValueError:  # pragma: no cover - only for hand-edited rows
                continue
    with _lock:
        _cache = data
        _cache_at = time.monotonic()
    return Cfg(dict(data))


def invalidate() -> None:
    global _cache
    with _lock:
        _cache = None


def validate(updates: dict[str, object]) -> tuple[dict[str, object], list[str]]:
    """Return (clean values, error keys)."""
    clean: dict[str, object] = {}
    errors: list[str] = []
    for k, v in updates.items():
        if k not in DEFAULTS:
            continue
        try:
            if k == "company_name":
                v = str(v).strip()[:80]
                if not v:
                    raise ValueError
            elif k == "timezone":
                if str(v) not in available_timezones():
                    raise ValueError
            elif k in ("work_start", "work_end", "absent_after"):
                _parse_hm(str(v))
                v = str(v)[:5]
            elif k == "late_grace_min":
                v = int(v)  # type: ignore[call-overload]
                if not 0 <= v <= 240:
                    raise ValueError
            elif k == "min_accuracy_m":
                v = int(v)  # type: ignore[call-overload]
                if not 5 <= v <= 500:
                    raise ValueError
            elif k == "tap_cooldown_s":
                v = int(v)  # type: ignore[call-overload]
                if not 0 <= v <= 3600:
                    raise ValueError
            elif k == "max_speed_kmh":
                v = int(v)  # type: ignore[call-overload]
                if not 10 <= v <= 1200:
                    raise ValueError
            elif k == "weekly_off":
                v = sorted({int(x) for x in v})  # type: ignore[union-attr]
                if any(not 0 <= x <= 6 for x in v) or len(v) > 6:
                    raise ValueError
            elif k == "location_mode":
                if v not in LOCATION_MODES:
                    raise ValueError
                v = str(v)
            elif k == "language":
                if v not in LANGUAGES:
                    raise ValueError
            elif k in ("device_binding", "selfie_required"):
                v = bool(v)
            elif k == "logo":
                v = str(v)[:80]
        except (ValueError, TypeError):
            errors.append(k)
            continue
        clean[k] = v
    return clean, errors


def save(db: Session, values: dict[str, object], commit: bool = True) -> None:
    for k, v in values.items():
        row = db.get(AppSetting, k)
        if row is None:
            db.add(AppSetting(key=k, value=json.dumps(v)))
        else:
            row.value = json.dumps(v)
    if commit:
        db.commit()
        invalidate()
