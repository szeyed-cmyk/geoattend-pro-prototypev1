# GeoAttend Pro - GPS geofenced attendance PWA
# Developer: Syed Abue Tayeb Al-Zeyed
"""1.3.0 database backup as one JSON file, and the restore from it. Works the same on SQLite and PostgreSQL.

Export: every data table, one record per line. Password hashes, device hashes, lockout counters, sessions and
"Remember me" tokens are never written to the file.
Restore: the whole file is checked first (keys, types, lengths, links between tables). Then one transaction replaces the
data; any error rolls everything back. The admin who restores keeps the own account, other accounts that exist on this
server keep their current password, and accounts that are new here get a random password nobody knows.
"""
from __future__ import annotations

import datetime as dt
import json
import math
import os
import secrets
from collections import Counter
from dataclasses import dataclass

from sqlalchemy import Boolean, Column, Date, DateTime, Float, Integer, Table, bindparam, delete, func, insert, select, text, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from .. import __version__
from ..config import get_settings
from ..models import (
    ROLES,
    AuditLog,
    Holiday,
    Leave,
    LeaveRequest,
    Location,
    PunchRequest,
    RememberToken,
    Tap,
    TapRejection,
    User,
    UserSession,
    user_locations,
)
from ..security.passwords import hash_password
from ..security.uploads import safe_private_path
from . import approvals, audit, geo, leave_requests, punches
from . import settings_store as store
from .attendance import local_now
from .users import CODE_RE, normalize_username, username_errors

APP = "GeoAttend Pro"
FORMAT = 2  # 2 (1.4.0): users.approver_id and the leave_requests table. Files with format 1 can still be restored
MAX_ID = 2**31 - 1
KEEP_COPIES = 5
SETTINGS = "app_settings"
# parents first, so inserting in this order never breaks a foreign key (deleting goes the other way round)
TABLES: list[Table] = [Location.__table__, User.__table__, user_locations, Tap.__table__, TapRejection.__table__,  # type: ignore[list-item]
                       Leave.__table__, Holiday.__table__, PunchRequest.__table__, LeaveRequest.__table__,
                       AuditLog.__table__]
NAMES = [SETTINGS, *(t.name for t in TABLES)]
# never exported; a restored account that already exists on this server keeps its current values
SECRET_COLUMNS = ("password_hash", "device_hash", "device_bound_at", "failed_logins", "locked_until")
# a plain constant on purpose; a test checks that it names every table
LOCK_SQL = ("LOCK TABLE locations, users, user_locations, taps, tap_rejections, leaves, holidays, punch_requests, leave_requests, audit_log, app_settings"
            " IN SHARE ROW EXCLUSIVE MODE")
Rows = list[dict]


class BackupError(Exception):
    """The file cannot be restored. The text says where the problem is."""


@dataclass
class Restored:
    counts: dict[str, int]
    admin_id: int
    new_accounts: int


def file_name(day: dt.date) -> str:
    return f"GeoAttendDB_{day.isoformat()}.json"


def _columns(table: Table) -> list[Column]:
    return [c for c in table.columns if not (table.name == "users" and c.name in SECRET_COLUMNS)]


# ------------------------------------------------------------------ export
def _to_json(v: object) -> object:
    if isinstance(v, dt.datetime):
        return v.isoformat() + "Z"  # stored as naive UTC
    return v.isoformat() if isinstance(v, dt.date) else v


def _snapshot(db: Session) -> None:
    """Read all tables from one consistent snapshot, even while people are checking in."""
    db.rollback()
    if db.get_bind().dialect.name == "sqlite":
        db.connection().exec_driver_sql("BEGIN")
    else:  # pragma: no cover - needs a Postgres server
        db.connection(execution_options={"isolation_level": "REPEATABLE READ"})


def export(db: Session) -> tuple[bytes, dict[str, int]]:
    """The backup file and the number of records per table."""
    _snapshot(db)
    try:
        cfg = store.load(db, fresh=True)
        data: dict[str, Rows] = {SETTINGS: [{"key": k, "value": v} for k, v in cfg.raw.items()]}
        for table in TABLES:
            cols = _columns(table)
            rows = db.execute(select(*cols).order_by(*table.primary_key.columns))
            data[table.name] = [{c.name: _to_json(v) for c, v in zip(cols, row, strict=True)} for row in rows]
    finally:
        db.rollback()
    counts = {k: len(v) for k, v in data.items()}
    head = {"app": APP, "format_version": FORMAT, "app_version": __version__, "exported_at": local_now(cfg).isoformat(timespec="seconds"),
            "counts": counts}
    out = json.dumps(head, ensure_ascii=False, indent=2)[:-2] + ',\n  "tables": {\n'
    parts = []
    for name, rows_ in data.items():
        lines = ",\n".join("      " + json.dumps(r, ensure_ascii=False, allow_nan=False) for r in rows_)
        parts.append(f'    "{name}": [' + (f"\n{lines}\n    ]" if lines else "]"))
    return (out + ",\n".join(parts) + "\n  }\n}\n").encode("utf-8"), counts


def save_safety_copy(db: Session) -> str:
    """The data as it was just before a restore, in DATA_DIR/backups (private to the server, the newest ones are kept)."""
    folder = get_settings().data_dir / "backups"
    folder.mkdir(parents=True, exist_ok=True)
    name = f"before-restore-{dt.datetime.now(dt.UTC):%Y%m%d-%H%M%S-%f}.json"
    data, _ = export(db)
    fd = os.open(folder / name, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(data)
    for old in sorted(folder.glob("before-restore-*.json"))[:-KEEP_COPIES]:
        old.unlink(missing_ok=True)
    return name


# ------------------------------------------------------------------ checking the file
def _no_constant(name: str) -> object:
    raise ValueError(f"{name} is not allowed")


def _unique_keys(pairs: list[tuple[str, object]]) -> dict[str, object]:
    d = dict(pairs)
    if len(d) != len(pairs):
        raise ValueError("a key appears twice")
    return d


def _value(col: Column, v: object, where: str) -> object:
    """One JSON value -> the Python value for this column, with a strict type check (no guessing, no conversion)."""
    if v is None:
        if col.nullable:
            return None
        raise BackupError(f"{where} is empty")
    kind = col.type
    try:
        if isinstance(kind, Boolean):
            if isinstance(v, bool):
                return v
        elif isinstance(kind, Integer):
            if isinstance(v, int) and not isinstance(v, bool) and abs(v) <= MAX_ID and (v > 0 or not (col.primary_key or col.foreign_keys)):
                return v
        elif isinstance(kind, Float):
            if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v):
                return float(v)
        elif not isinstance(v, str):
            pass
        elif isinstance(kind, DateTime):
            d = dt.datetime.fromisoformat(v)
            return d.astimezone(dt.UTC).replace(tzinfo=None) if d.tzinfo else d
        elif isinstance(kind, Date):
            return dt.date.fromisoformat(v)
        else:
            v.encode("utf-8")  # refuses broken surrogate characters
            if "\x00" not in v and len(v) <= (getattr(kind, "length", None) or 2000):
                return v
    except (ValueError, OverflowError):
        pass
    raise BackupError(f"{where} has a wrong value")


def _table_rows(table: Table, rows: object) -> Rows:
    if not isinstance(rows, list):
        raise BackupError(f"{table.name} must be a list")
    cols = {c.name: c for c in _columns(table)}
    out = []
    for i, r in enumerate(rows):
        if not isinstance(r, dict) or r.keys() != cols.keys():
            raise BackupError(f"{table.name} record {i + 1} does not have the expected fields")
        out.append({k: _value(c, r[k], f"{table.name} record {i + 1}: {k}") for k, c in cols.items()})
    pk = [c.name for c in table.primary_key.columns]
    if len({tuple(r[k] for k in pk) for r in out}) != len(out):
        raise BackupError(f"{table.name} has a repeated id")
    return out


def _settings_rows(rows: object) -> dict[str, object]:
    if not isinstance(rows, list) or not all(isinstance(r, dict) and r.keys() == {"key", "value"} and isinstance(r["key"], str) for r in rows):
        raise BackupError(f"{SETTINGS} does not have the expected fields")
    values = {r["key"]: r["value"] for r in rows}
    for k, v in values.items():
        if k not in store.DEFAULTS or type(v) is not type(store.DEFAULTS[k]) or (isinstance(v, list) and any(type(x) is not int for x in v)):
            raise BackupError(f"{SETTINGS}: {k[:40]} has a wrong value")
    clean, errors = store.validate(values)
    if errors or len(values) != len(rows):
        raise BackupError(f"{SETTINGS}: {(errors or ['a key'])[0]} has a wrong value")
    return clean


def _check(ok: bool, where: str) -> None:
    if not ok:
        raise BackupError(where + " has a wrong value")


def _check_rules(data: dict[str, Rows]) -> None:
    """The same limits the forms apply, and every link between tables."""
    for table in TABLES:
        for col in table.columns:
            for fk in col.foreign_keys:
                ids = {r["id"] for r in data[fk.column.table.name]}
                if any(r[col.name] is not None and r[col.name] not in ids for r in data[table.name]):
                    raise BackupError(f"{table.name}: {col.name} points to a record that is not in the file")
    for i, u in enumerate(data["users"], 1):
        u["username"] = normalize_username(u["username"])
        _check(not username_errors(u["username"]), f"users record {i}: username")
        _check(bool(u["full_name"].strip()), f"users record {i}: full_name")
        _check(u["role"] in ROLES, f"users record {i}: role")
        _check(u["employee_code"] is None or bool(CODE_RE.match(u["employee_code"])), f"users record {i}: employee_code")
        _check(u["lang"] is None or u["lang"] in store.LANGUAGES, f"users record {i}: lang")
    codes = [u["employee_code"] for u in data["users"] if u["employee_code"]]
    if len({u["username"] for u in data["users"]}) != len(data["users"]) or len(set(codes)) != len(codes):
        raise BackupError("users has a repeated username or Employee ID")
    for i, loc in enumerate(data["locations"], 1):
        _check(geo.valid_point(loc["lat"], loc["lng"]), f"locations record {i}: lat, lng")
        _check(1 <= loc["radius_m"] <= 100_000, f"locations record {i}: radius_m")
        _check(loc["location_mode"] is None or loc["location_mode"] in store.LOCATION_MODES, f"locations record {i}: location_mode")
    for i, tap in enumerate(data["taps"], 1):
        _check(geo.valid_point(tap["lat"], tap["lng"]), f"taps record {i}: lat, lng")
    for i, lv in enumerate(data["leaves"], 1):
        _check(0 <= (lv["end_date"] - lv["start_date"]).days <= 366, f"leaves record {i}: end_date")
    for i, pr in enumerate(data["punch_requests"], 1):
        _check(pr["kind"] in punches.KINDS and pr["status"] in punches.STATUSES, f"punch_requests record {i}: kind or status")
    for i, lr in enumerate(data["leave_requests"], 1):
        _check(lr["status"] in leave_requests.STATUSES and bool(lr["leave_type"].strip()), f"leave_requests record {i}: status or leave_type")
        _check(0 <= (lr["end_date"] - lr["start_date"]).days <= leave_requests.MAX_BACK_DAYS + leave_requests.MAX_AHEAD_DAYS,
               f"leave_requests record {i}: end_date")
    if len({h["day"] for h in data["holidays"]}) != len(data["holidays"]):
        raise BackupError("holidays has a repeated date")


def _from_format_1(tables: object) -> object:
    """A backup made by 1.3.0: nobody had an approver and there were no leave requests."""
    if not isinstance(tables, dict) or "leave_requests" in tables:
        return tables
    users = tables.get("users")
    if isinstance(users, list):
        users = [{**u, "approver_id": None} if isinstance(u, dict) and "approver_id" not in u else u for u in users]
    return {**tables, "users": users, "leave_requests": []}


def parse(raw: bytes) -> dict:
    """Checked data of a backup file: {"app_settings": {...}, "users": [...], ...}. Raises BackupError; never touches the database."""
    try:
        doc = json.loads(raw.decode("utf-8-sig"), parse_constant=_no_constant, object_pairs_hook=_unique_keys)
    except (ValueError, RecursionError):  # UnicodeDecodeError and JSONDecodeError are ValueErrors
        raise BackupError("The file is not valid UTF-8 JSON") from None
    if not isinstance(doc, dict) or doc.get("app") != APP:
        raise BackupError("The file is not a GeoAttend Pro backup")
    if type(doc.get("format_version")) is not int or not 1 <= doc["format_version"] <= FORMAT:
        raise BackupError("The backup format is not supported by this version")
    tables = _from_format_1(doc.get("tables")) if doc["format_version"] == 1 else doc.get("tables")
    if not isinstance(tables, dict) or set(tables) != set(NAMES):
        raise BackupError("The file does not contain exactly the expected tables")
    data: dict = {t.name: _table_rows(t, tables[t.name]) for t in TABLES}
    data[SETTINGS] = _settings_rows(tables[SETTINGS])
    _check_rules(data)
    return data


# ------------------------------------------------------------------ restore
def _lock(db: Session) -> None:
    db.rollback()
    if db.get_bind().dialect.name == "sqlite":
        db.connection().exec_driver_sql("BEGIN IMMEDIATE")
    else:  # pragma: no cover - needs a Postgres server
        db.execute(text(LOCK_SQL))


def _merge_users(rows: Rows, current: Rows, me: dict, unknown_hash: str) -> tuple[Rows, int, int]:
    """Backup accounts + the passwords this server already has. Returns (rows, id of the acting admin, new accounts)."""
    in_backup = {r["username"] for r in rows}
    by_name = {c["username"]: c for c in current}
    by_id = {c["id"]: c for c in current}
    out, my_id, fresh = [], 0, 0
    for r in rows:
        cur = by_name.get(r["username"])
        if cur is None:  # renamed since the backup: the same row, not merely the same number on another server
            cur = by_id.get(r["id"])
            if cur is not None and (cur["created_at"] != r["created_at"] or cur["username"] in in_backup):
                cur = None
        if cur is None:
            fresh += 1
            out.append(dict(r, password_hash=unknown_hash, must_change_password=True, device_hash=None, device_bound_at=None,
                            failed_logins=0, locked_until=None))
        elif cur["id"] == me["id"]:
            my_id = r["id"]
            out.append({**me, "id": my_id})
        else:
            out.append({**r, **{k: cur[k] for k in (*SECRET_COLUMNS, "must_change_password", "password_changed_at")}})
    if not my_id:
        ids = {r["id"] for r in rows}
        my_id = me["id"] if me["id"] not in ids else max(ids) + 1
        out.append({**me, "id": my_id})
    codes = {r["employee_code"] for r in out if r["id"] != my_id}
    for r in out:
        if r["id"] == my_id and r["employee_code"] in codes:
            r["employee_code"] = None
    return out, my_id, fresh


def _clean_approvers(users: Rows) -> None:
    """The same rule as in the forms: only an active admin or manager approves, never for oneself, and admins have no approver."""
    can = {u["id"] for u in users if u["is_active"] and u["role"] in approvals.APPROVER_ROLES}
    for u in users:
        if u["role"] == "admin" or u["approver_id"] == u["id"] or u["approver_id"] not in can:
            u["approver_id"] = None


def _new_audit_rows(db: Session, rows: Rows) -> Rows:
    """The audit log is append-only, also here: current entries stay and only the missing ones are added."""
    keys = [c.name for c in _columns(AuditLog.__table__) if c.name not in ("id", "actor_id")]  # type: ignore[arg-type]
    have = Counter(tuple(r) for r in db.execute(select(*(AuditLog.__table__.c[k] for k in keys))))
    out = []
    for r in rows:
        key = tuple(r[k] for k in keys)
        if have[key]:
            have[key] -= 1
        else:
            out.append({k: v for k, v in r.items() if k != "id"})
    return out


def _image(folder: str, name: object) -> str | None:
    """Images are not in the JSON file; keep the link only when this server still has the picture."""
    return str(name) if name and safe_private_path(get_settings().data_dir / folder, str(name)) else None


def _reset_sequences(db: Session) -> None:  # pragma: no cover - needs a Postgres server
    for t in TABLES:
        if "id" in t.columns:
            next_id = select(func.coalesce(func.max(t.c.id), 0) + 1).scalar_subquery()
            db.execute(select(func.setval(func.pg_get_serial_sequence(t.name, "id"), next_id, False)))


def restore(db: Session, data: dict, actor_id: int, ip: str = "") -> Restored:
    """Replace the data with a parsed backup in one transaction. On any error nothing changes."""
    unknown_hash = hash_password(secrets.token_urlsafe(48))  # argon2id of a random value that is thrown away right here
    _lock(db)
    try:
        current = [dict(r) for r in db.execute(select(User.__table__)).mappings()]
        me = next((c for c in current if c["id"] == actor_id and c["role"] == "admin" and c["is_active"]), None)
        if me is None:
            raise BackupError("Your admin account is no longer active")
        users, my_id, fresh = _merge_users(data["users"], current, me, unknown_hash)
        _clean_approvers(users)
        # an approver may come after the person in the file, so all users are inserted first and linked afterwards
        links = [{"person": u["id"], "approver": u["approver_id"]} for u in users if u["approver_id"]]
        rows = {**data, "users": [{**u, "approver_id": None} for u in users], "audit_log": _new_audit_rows(db, data["audit_log"]),
                "taps": [{**r, "selfie_path": _image("selfies", r["selfie_path"])} for r in data["taps"]]}
        logo = _image("brand", data[SETTINGS].get("logo")) or store.load(db, fresh=True).logo
        for t in (RememberToken.__table__, UserSession.__table__, *reversed(TABLES)):
            if t.name != "audit_log":
                db.execute(delete(t))  # type: ignore[arg-type]
        db.expunge_all()
        for t in TABLES:
            for i in range(0, len(rows[t.name]), 2000):
                db.execute(insert(t), rows[t.name][i:i + 2000])
            if t.name == "users" and links:
                db.connection().execute(update(t).where(t.c.id == bindparam("person")).values(approver_id=bindparam("approver")), links)
        store.save(db, {**data[SETTINGS], "logo": logo}, commit=False)
        db.flush()
        if db.get_bind().dialect.name != "sqlite":  # pragma: no cover - needs a Postgres server
            _reset_sequences(db)
        counts = {name: len(data[name]) for name in NAMES}
        audit.record(db, db.get(User, my_id), "db_import", f"{sum(counts.values())} records", json.dumps(counts), ip, commit=False)
        db.commit()
    except SQLAlchemyError as exc:
        db.rollback()
        raise BackupError("The database refused the data") from exc
    except BaseException:
        db.rollback()
        raise
    finally:
        store.invalidate()
    return Restored(counts, my_id, fresh)
