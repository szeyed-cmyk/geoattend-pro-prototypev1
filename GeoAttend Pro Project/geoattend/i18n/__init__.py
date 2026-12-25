# GeoAttend Pro - GPS geofenced attendance PWA
# Developer: Syed Abue Tayeb Al-Zeyed
"""Tiny i18n: templates use the English text as the key; code uses short keys from en.json.

bn.json maps both kinds of keys to Bengali. Anything missing falls back to English, so a gap never breaks a page.
"""
from __future__ import annotations

import json
from functools import cache
from pathlib import Path

HERE = Path(__file__).parent
SUPPORTED = ("en", "es", "fr", "pt", "zh", "vi", "ko", "ar", "hi", "bn")


@cache
def catalog(lang: str) -> dict[str, str]:
    p = HERE / f"{lang}.json"
    if lang not in SUPPORTED or not p.is_file():
        return {}
    return json.loads(p.read_text(encoding="utf-8"))


def translate(lang: str, key: str, **kw: object) -> str:
    text = catalog(lang).get(key) if lang != "en" else None
    if text is None:
        text = catalog("en").get(key, key)
    for k, v in kw.items():
        text = text.replace("{" + k + "}", str(v))
    return text


BN_DIGITS = str.maketrans("0123456789", "০১২৩৪৫৬৭৮৯")


def digits(lang: str, s: object) -> str:
    return str(s).translate(BN_DIGITS) if lang == "bn" else str(s)
