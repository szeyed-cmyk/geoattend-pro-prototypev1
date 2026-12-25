# GeoAttend Pro - GPS geofenced attendance PWA
# Developer: Syed Abue Tayeb Al-Zeyed
"""Append-only audit log of admin actions."""
from __future__ import annotations

from sqlalchemy.orm import Session

from ..models import AuditLog, User


def record(db: Session, actor: User | None, action: str, target: str = "", detail: str = "", ip: str = "", commit: bool = True) -> None:
    db.add(AuditLog(actor_id=actor.id if actor else None, actor_name=(actor.username if actor else "system")[:120],
                    action=action[:60], target=target[:160], detail=detail[:500], ip=ip[:64]))
    if commit:
        db.commit()
