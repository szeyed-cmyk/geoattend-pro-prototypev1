# GeoAttend Pro - GPS geofenced attendance PWA
# Developer: Syed Abue Tayeb Al-Zeyed
"""1.3.0 Database backup and restore (JSON). Admin only, CSRF protected, switched off in demo mode."""
from __future__ import annotations

from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile
from fastapi.responses import Response
from sqlalchemy.orm import Session

from ...config import get_settings
from ...models import User
from ...security import remember
from ...security.ratelimit import limiter
from ...services import attendance as att
from ...services import audit, backup, settings_store
from ..deps import admin, client_ip, get_db
from ..templating import flash
from .common import CSRF, login_user, redirect

router = APIRouter(prefix="/admin/settings", dependencies=CSRF)
IMPORT_PATH = "/admin/settings/db-import"
BACK = "/admin/settings#s-backup"
JSON_TYPES = ("application/json", "text/json", "text/plain", "application/octet-stream", "")


def _not_in_demo() -> None:
    if get_settings().demo_mode:
        raise HTTPException(403, "Backup and restore are switched off in the live demo.")


@router.post("/db-export")
def db_export(request: Request, user: User = Depends(admin), db: Session = Depends(get_db)):
    _not_in_demo()
    uid, limit = user.id, get_settings().max_db_import_mb
    data, counts = backup.export(db)
    name = backup.file_name(att.local_today(settings_store.load(db)))
    audit.record(db, db.get(User, uid), "db_export", name, f"{sum(counts.values())} records", client_ip(request))
    if len(data) > limit * 1024 * 1024:
        flash(request, "warn", "msg_backup_large", n=limit)
    return Response(data, media_type="application/json",
                    headers={"Content-Disposition": f'attachment; filename="{name}"', "Cache-Control": "no-store, private"})


def _failed(request: Request, db: Session, uid: int, key: str, detail: str = ""):
    db.rollback()
    audit.record(db, db.get(User, uid), "db_import_failed", "nothing changed", detail or key, client_ip(request))
    flash(request, "error", key, detail=detail)
    return redirect(BACK)


@router.post("/db-import")
def db_import(request: Request, file: UploadFile = File(...), user: User = Depends(admin), db: Session = Depends(get_db)):
    _not_in_demo()
    uid, limit = user.id, get_settings().max_db_import_mb
    if not limiter.hit(f"db-import:{uid}", 10, 600):
        return _failed(request, db, uid, "too_many_attempts")
    kind = (file.content_type or "").split(";")[0].strip().lower()
    if not (file.filename or "").lower().endswith(".json") or kind not in JSON_TYPES:
        return _failed(request, db, uid, "err_restore", "The file is not a .json file")
    raw = file.file.read(limit * 1024 * 1024 + 1)
    if not raw:
        return _failed(request, db, uid, "err_empty_file")
    if len(raw) > limit * 1024 * 1024:
        return _failed(request, db, uid, "err_file_too_large")
    stay = remember.belongs_to(db, request.cookies.get(remember.COOKIE), uid)
    try:
        data = backup.parse(raw)
        backup.save_safety_copy(db)
        done = backup.restore(db, data, uid, client_ip(request))
    except backup.BackupError as exc:
        return _failed(request, db, uid, "err_restore", str(exc))
    me = db.get(User, done.admin_id)
    if me is None:  # pragma: no cover - restore() always keeps the acting admin
        raise HTTPException(500)
    resp = redirect(BACK)
    login_user(request, db, me, resp, stay=stay)  # every session was ended, so give this browser a new one
    request.session["db_restored"] = {**done.counts, "new_accounts": done.new_accounts}
    return resp
