# GeoAttend Pro - GPS geofenced attendance PWA
# Developer: Syed Abue Tayeb Al-Zeyed
"""Geometry: haversine distance, nearest office, coordinate parsing (parsing only; short links are resolved separately
in services/maplink.py with strict SSRF controls)."""
from __future__ import annotations

import math
import re
from collections.abc import Iterable
from typing import Protocol

EARTH_R = 6371008.8


class HasPoint(Protocol):
    lat: float
    lng: float
    radius_m: int


def haversine(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lng2 - lng1)
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * EARTH_R * math.asin(min(1.0, math.sqrt(h)))


def valid_point(lat: float, lng: float) -> bool:
    return all(math.isfinite(x) for x in (lat, lng)) and -90 <= lat <= 90 and -180 <= lng <= 180


def nearest(locations: Iterable[HasPoint], lat: float, lng: float):
    best, best_d = None, float("inf")
    for loc in locations:
        d = haversine(lat, lng, loc.lat, loc.lng)
        if d < best_d:
            best, best_d = loc, d
    return best, best_d


def offset(lat: float, lng: float, dx_m: float, dy_m: float) -> tuple[float, float]:
    return lat + dy_m / 111320.0, lng + dx_m / (111320.0 * math.cos(math.radians(lat)))


_PATTERNS = [
    re.compile(r"!3d(-?\d{1,2}\.\d+)!4d(-?\d{1,3}\.\d+)"),
    # 1.0.2: /maps/search/LAT,+LNG (shared links redirect here), /maps/place/LAT,+LNG, /maps/dir//LAT,LNG
    re.compile(r"/maps/(?:search|place|dir)/(?:[^?#\s]*/)?(-?\d{1,2}\.\d+)(?:\s|\+|%2C|%2c|,|%20)+(?:\s|\+|%20)*(-?\d{1,3}\.\d+)"),
    re.compile(r"@(-?\d{1,2}\.\d+),\s*(-?\d{1,3}\.\d+)"),
    re.compile(r"[?&](?:q|query|ll|destination)=(-?\d{1,2}\.\d+)(?:,|%2C)\s*(-?\d{1,3}\.\d+)", re.I),
    re.compile(r"^\s*\(?\s*(-?\d{1,2}(?:\.\d+)?)\s*[, ]\s*(-?\d{1,3}(?:\.\d+)?)\s*\)?\s*$"),
]


def parse_coordinates(text: str) -> tuple[float, float] | None:
    """Accepts "23.79, 90.41", or a full Google Maps URL (…/@lat,lng,17z, ?q=lat,lng, !3d…!4d…, ?ll=lat,lng,
    /maps/search/lat,+lng, /maps/place/lat,lng or /maps/dir//lat,lng)."""
    text = (text or "").strip()[:2000]
    for pat in _PATTERNS:
        m = pat.search(text)
        if m:
            lat, lng = float(m.group(1)), float(m.group(2))
            if valid_point(lat, lng):
                return round(lat, 6), round(lng, 6)
    return None
