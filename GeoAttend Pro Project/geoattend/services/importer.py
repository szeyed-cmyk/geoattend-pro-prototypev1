# GeoAttend Pro - GPS geofenced attendance PWA
# Developer: Syed Abue Tayeb Al-Zeyed
"""Bulk employee import from CSV / XLSX with per-row validation, a preview step and an error report."""
from __future__ import annotations

import csv
import datetime as dt
import io
import json
import secrets
import time
from dataclasses import dataclass, field
from pathlib import Path

from openpyxl import load_workbook
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..models import Location, User
from ..security.passwords import generate_password, policy_errors
from ..security.uploads import UploadError, sniff_spreadsheet
from . import approvals
from .users import CODE_RE, clean_text, create_user, normalize_username, username_errors
from .xlsx_util import safe_csv, write_xlsx

HEADERS = ["full_name", "employee_code", "username", "department", "designation", "locations", "role", "joined_on", "approver", "password"]
ALIASES = {"name": "full_name", "full name": "full_name", "employee name": "full_name", "code": "employee_code",
           "employee code": "employee_code", "employee id": "employee_code", "id": "employee_code", "user": "username",
           "login": "username", "dept": "department", "title": "designation", "location": "locations", "offices": "locations",
           "joined": "joined_on", "join date": "joined_on", "joining date": "joined_on", "approved by": "approver",
           "approver username": "approver"}
TOKEN_TTL = 3600


@dataclass
class Row:
    line: int
    data: dict[str, str]
    errors: list[str] = field(default_factory=list)


def _norm(h: object) -> str:
    k = str(h or "").strip().lower().replace("_", " ")
    k = ALIASES.get(k, k).replace(" ", "_")
    return k


def read_rows(filename: str, data: bytes, max_rows: int) -> list[dict[str, str]]:
    kind = sniff_spreadsheet(filename, data, get_settings().max_upload_mb)
    out: list[dict[str, str]] = []
    if kind == "xlsx":
        try:
            wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
        except Exception as exc:  # openpyxl raises many types for broken files
            raise UploadError("bad_spreadsheet") from exc
        ws = wb.worksheets[0]
        it = ws.iter_rows(values_only=True)
        header = [_norm(h) for h in next(it, [])]
        for vals in it:
            if len(out) > max_rows:
                break
            rec = {}
            for h, v in zip(header, vals, strict=False):
                if isinstance(v, (dt.datetime, dt.date)):
                    v = v.strftime("%Y-%m-%d")
                elif isinstance(v, float) and v.is_integer():
                    v = int(v)
                rec[h] = "" if v is None else str(v).strip()
            if any(rec.values()):
                out.append(rec)
        wb.close()
    else:
        text = data.decode("utf-8-sig")
        reader = csv.reader(io.StringIO(text))
        header = [_norm(h) for h in next(reader, [])]
        for vals in reader:
            if len(out) > max_rows:
                break
            rec = {h: (v or "").strip() for h, v in zip(header, vals, strict=False)}
            if any(rec.values()):
                out.append(rec)
    if len(out) > max_rows:
        raise UploadError("too_many_rows")
    return out


def validate(db: Session, records: list[dict[str, str]], password_mode: str, default_password: str) -> list[Row]:
    loc_by_name = {loc.name.strip().lower(): loc.id for loc in db.scalars(select(Location)).all()}
    existing_users = {u.lower() for u in db.scalars(select(func.lower(User.username))).all()}
    can_approve = {k.lower(): u.id for u in approvals.eligible(db) for k in (u.employee_code, u.username) if k}  # a username wins over an ID
    existing_codes = {c for c in db.scalars(select(User.employee_code)).all() if c}
    seen_u: set[str] = set()
    seen_c: set[str] = set()
    rows: list[Row] = []
    for i, rec in enumerate(records, start=2):
        name = clean_text(rec.get("full_name"), 120)
        code = clean_text(rec.get("employee_code"), 32)
        uname = normalize_username(rec.get("username")) or normalize_username(code)
        role = (clean_text(rec.get("role"), 16).lower() or "employee")
        r = Row(i, {"full_name": name, "employee_code": code, "username": uname,
                    "department": clean_text(rec.get("department"), 80), "designation": clean_text(rec.get("designation"), 80),
                    "locations": clean_text(rec.get("locations"), 400), "role": role, "joined_on": clean_text(rec.get("joined_on"), 10),
                    "approver": clean_text(rec.get("approver"), 100),
                    "password": ""})  # nosec B105  # mode name / empty placeholder, not a secret
        if not name:
            r.errors.append("err_name_required")
        if not code:
            r.errors.append("err_code_required")
        elif not CODE_RE.match(code):
            r.errors.append("err_code_format")
        elif code in existing_codes or code in seen_c:
            r.errors.append("err_code_taken")
        name_errs = username_errors(uname)
        if name_errs:
            r.errors += name_errs
        elif uname in existing_users or uname in seen_u:
            r.errors.append("err_username_taken")
        if role not in ("employee", "manager"):
            r.errors.append("err_role")
        if r.data["joined_on"]:
            try:
                dt.date.fromisoformat(r.data["joined_on"])
            except ValueError:
                r.errors.append("err_date")
        approver = r.data["approver"].lower()
        if approver and approver not in can_approve:
            r.errors.append("err_approver")
        r.data["approver_id"] = str(can_approve.get(approver, ""))
        ids = []
        for part in r.data["locations"].replace("|", ";").replace(",", ";").split(";"):
            p = part.strip().lower()
            if not p:
                continue
            if p in ("all", "*"):
                ids.append(-1)
            elif p in loc_by_name:
                ids.append(loc_by_name[p])
            else:
                r.errors.append("err_unknown_location")
                break
        r.data["location_ids"] = json.dumps(ids)
        if password_mode == "column":  # noqa: S105  # nosec B105  # mode name / empty placeholder, not a secret
            pw = (rec.get("password") or "").strip()
            r.errors += policy_errors(pw)
            r.data["password"] = pw
        elif password_mode == "same":  # noqa: S105  # nosec B105  # mode name / empty placeholder, not a secret
            r.data["password"] = default_password
        else:
            r.data["password"] = generate_password()
        seen_u.add(uname)
        if code:
            seen_c.add(code)
        rows.append(r)
    return rows


def _dir() -> Path:
    d = get_settings().data_dir / "imports"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _clean_dir() -> None:
    now = time.time()
    for p in _dir().iterdir():  # previews (*.json) and one-time credential files (*.creds.xlsx / *.owner)
        if p.is_file() and now - p.stat().st_mtime > TOKEN_TTL:
            p.unlink(missing_ok=True)


def stash(rows: list[Row], owner_id: int, password_mode: str) -> str:
    """Keep validated rows server-side until the admin confirms (nothing sensitive goes back to the browser)."""
    _clean_dir()
    token = secrets.token_urlsafe(24)
    payload = {"owner": owner_id, "mode": password_mode, "rows": [r.data for r in rows if not r.errors],
               "invalid": [{"line": r.line, "data": {k: v for k, v in r.data.items() if k != "password"}, "errors": r.errors}
                           for r in rows if r.errors]}
    (_dir() / f"{token}.json").write_text(json.dumps(payload), encoding="utf-8")
    return token


def _token_path(token: str) -> Path | None:
    if not token or len(token) > 64 or not all(c.isalnum() or c in "-_" for c in token):
        return None
    p = _dir() / f"{token}.json"
    return p if p.is_file() else None


def load_invalid(token: str, owner_id: int) -> list[Row] | None:
    p = _token_path(token)
    if p is None:
        return None
    payload = json.loads(p.read_text(encoding="utf-8"))
    if payload.get("owner") != owner_id:
        return None
    return [Row(x["line"], x["data"], x["errors"]) for x in payload.get("invalid", [])]


def commit(db: Session, token: str, owner_id: int) -> tuple[int, bytes | None]:
    """Create the stashed users. Returns (count, credentials workbook for generated passwords or None)."""
    p = _token_path(token)
    if p is None or time.time() - p.stat().st_mtime > TOKEN_TTL:
        raise UploadError("import_expired")
    payload = json.loads(p.read_text(encoding="utf-8"))
    p.unlink(missing_ok=True)
    if payload.get("owner") != owner_id:
        raise UploadError("import_expired")
    created, creds = 0, []
    for d in payload["rows"]:
        ids = json.loads(d.get("location_ids") or "[]")
        joined = dt.date.fromisoformat(d["joined_on"]) if d.get("joined_on") else None
        u, errs = create_user(db, username=d["username"], full_name=d["full_name"], password=d["password"], role=d["role"],
                              code=d["employee_code"], department=d["department"], designation=d["designation"],
                              location_ids=[i for i in ids if i > 0], all_locations=-1 in ids, joined_on=joined,
                              commit=False, check_password=False, approver_id=approvals.check(db, d.get("approver_id", ""), d["role"], None)[0])
        if u is not None:
            created += 1
            if payload["mode"] == "generate":
                creds.append([d["employee_code"], d["full_name"], d["username"], d["password"]])
        db.flush()
    db.commit()
    data = None
    if creds:
        data = write_xlsx("Initial passwords", "Hand these over privately. Employees must change them at first login.",
                          [("Code", 14), ("Name", 28), ("Username", 20), ("Temporary password", 22)], creds, sheet="Passwords")
    return created, data


def error_report_csv(rows: list[Row], t) -> str:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["line", *HEADERS[:-1], "errors"])
    for r in rows:
        if r.errors:
            w.writerow([r.line, *[safe_csv(r.data.get(h, "")) for h in HEADERS[:-1]], "; ".join(t(e) for e in r.errors)])
    return buf.getvalue()


def template_csv() -> str:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(HEADERS)
    w.writerow(["Rahim Uddin", "EMP-0147", "rahim", "Engineering", "Site Engineer", "Head Office; Project Office 1", "employee", "2025-01-15", "", ""])
    return buf.getvalue()
