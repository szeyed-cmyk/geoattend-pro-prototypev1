# GeoAttend Pro - GPS geofenced attendance PWA
# Developer: Syed Abue Tayeb Al-Zeyed
"""Signed, short-lived, single-use check-in nonces (prevents replaying a captured tap request)."""
from __future__ import annotations

import datetime as dt
import hashlib
import secrets

from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer
from sqlalchemy import delete
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..config import get_settings
from ..models import UsedNonce, utcnow

NONCE_TTL_S = 180


def _ser() -> URLSafeTimedSerializer:
    return URLSafeTimedSerializer(get_settings().secret_key, salt="geoattend-checkin-nonce")


def issue(user_id: int) -> str:
    return _ser().dumps({"u": user_id, "r": secrets.token_hex(8)})


def consume(db: Session, token: str | None, user_id: int) -> str | None:
    """Return None if the nonce is valid and now used, otherwise a reason key."""
    if not token or len(token) > 300:
        return "nonce_missing"
    try:
        data = _ser().loads(token, max_age=NONCE_TTL_S)
    except SignatureExpired:
        return "nonce_expired"
    except BadSignature:
        return "nonce_invalid"
    if not isinstance(data, dict) or data.get("u") != user_id:
        return "nonce_invalid"
    h = hashlib.sha256(token.encode()).hexdigest()
    db.add(UsedNonce(nonce_hash=h, expires_at=utcnow() + dt.timedelta(seconds=NONCE_TTL_S + 60)))
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        return "nonce_replayed"
    return None


def purge(db: Session) -> None:
    db.execute(delete(UsedNonce).where(UsedNonce.expires_at < utcnow()))
    db.commit()
