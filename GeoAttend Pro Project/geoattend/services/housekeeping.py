# GeoAttend Pro - GPS geofenced attendance PWA
# Developer: Syed Abue Tayeb Al-Zeyed
"""Periodic clean-up: used check-in nonces, expired sessions, old rejected-tap records and stale import files.

Runs at start-up and then at most every 15 minutes, piggy-backed on normal traffic (no scheduler needed).
"""
from __future__ import annotations

import logging
import threading
import time

from sqlalchemy.orm import Session

log = logging.getLogger("geoattend.housekeeping")
INTERVAL_S = 900
_last = 0.0
_lock = threading.Lock()


def run(db: Session) -> None:
    from ..security import nonce, sessions
    from . import checkin, importer

    nonce.purge(db)
    sessions.purge_expired(db)
    checkin.purge_old_rejections(db)
    importer._clean_dir()


def maybe_run(db: Session) -> bool:
    global _last
    now = time.monotonic()
    if now - _last < INTERVAL_S:
        return False
    with _lock:
        if now - _last < INTERVAL_S:  # pragma: no cover - another thread just ran it
            return False
        _last = now
    try:
        run(db)
    except Exception:  # pragma: no cover - clean-up must never break a request
        db.rollback()
        log.exception("housekeeping failed")
    return True
