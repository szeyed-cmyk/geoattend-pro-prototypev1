# GeoAttend Pro - GPS geofenced attendance PWA
# Developer: Syed Abue Tayeb Al-Zeyed
"""Report builders. Each returns a Report (columns + row iterator); the web layer previews or streams to Excel."""
from __future__ import annotations

import datetime as dt
from collections.abc import Callable, Iterator
from dataclasses import dataclass

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..models import Location, Tap, User
from . import attendance as att
from .settings_store import Cfg
from .xlsx_util import write_xlsx

MAX_RANGE_DAYS = 93
REPORT_TYPES = ("daily", "monthly", "employee", "location", "raw")


@dataclass
class Report:
    kind: str
    title: str
    subtitle: str
    columns: list[tuple[str, int]]
    rows: Callable[[], Iterator[list[object]]]
    filename: str
    number_formats: dict[int, str] | None = None

    def preview(self, limit: int = 200) -> tuple[list[list[object]], bool]:
        out, more = [], False
        for i, r in enumerate(self.rows()):
            if i >= limit:
                more = True
                break
            out.append(r)
        return out, more

    def xlsx(self) -> bytes:
        return write_xlsx(self.title, self.subtitle, self.columns, self.rows(), number_formats=self.number_formats)


def _hm(d: dt.datetime | None) -> str:
    return d.strftime("%H:%M") if d else ""


def _emps(db: Session, include_inactive: bool = False) -> list[User]:
    q = select(User).where(User.role == "employee")
    if not include_inactive:
        q = q.where(User.is_active.is_(True))
    return list(db.scalars(q.order_by(User.employee_code, User.full_name)).all())


def _status_label(t: Callable[[str], str], s: str) -> str:
    return t("st_" + s)


def daily(db: Session, cfg: Cfg, day: dt.date, t: Callable[[str], str], company: str) -> Report:
    def rows() -> Iterator[list[object]]:
        emps = _emps(db)
        ids = [e.id for e in emps]
        aggs = att.aggregates(db, day, day, ids)
        leaves = att.leave_map(db, day, day, ids)
        hol = att.holiday_map(db, day, day).get(day)
        locs = {loc.id: loc.name for loc in db.scalars(select(Location)).all()}
        first_loc: dict[int, int | None] = {}
        last_loc: dict[int, int | None] = {}
        for uid, lid in db.execute(select(Tap.user_id, Tap.location_id).where(Tap.local_date == day).order_by(Tap.ts)).all():
            first_loc.setdefault(uid, lid)
            last_loc[uid] = lid
        now_l = att.local_now(cfg)
        for e in emps:
            r = att.classify(day, aggs.get((e.id, day)), cfg, joined=e.joined_on, leave=leaves.get((e.id, day)), holiday=hol, now_local=now_l)
            if r.status == "not_joined":
                continue
            yield [e.employee_code or "", e.full_name, e.department, _status_label(t, r.status), _hm(r.first_local),
                   _hm(r.last_local) if r.count > 1 else "", r.hours or None, r.late_min or None, r.count,
                   locs.get(first_loc.get(e.id) or 0, ""), locs.get(last_loc.get(e.id) or 0, "") if r.count > 1 else ""]

    cols = [(t("col_code"), 12), (t("col_name"), 26), (t("col_dept"), 18), (t("col_status"), 12), (t("col_first_in"), 10),
            (t("col_last_out"), 10), (t("col_hours"), 8), (t("col_late_min"), 10), (t("col_taps"), 7), (t("col_first_loc"), 22),
            (t("col_last_loc"), 22)]
    return Report("daily", f"{company} - {t('rep_daily')}", day.strftime("%A, %d %B %Y"), cols, rows,
                  f"attendance-daily-{day.isoformat()}.xlsx", {6: "0.00"})


def monthly(db: Session, cfg: Cfg, year: int, month: int, t: Callable[[str], str], company: str) -> Report:
    start, end = att.month_bounds(year, month)

    def rows() -> Iterator[list[object]]:
        emps = _emps(db)
        ids = [e.id for e in emps]
        aggs = att.aggregates(db, start, end, ids)
        leaves = att.leave_map(db, start, end, ids)
        hol = att.holiday_map(db, start, end)
        now_l = att.local_now(cfg)
        days = list(att.daterange(start, end))
        for e in emps:
            res = [att.classify(d, aggs.get((e.id, d)), cfg, joined=e.joined_on, leave=leaves.get((e.id, d)), holiday=hol.get(d), now_local=now_l)
                   for d in days]
            s = att.summarize(res)
            workdays = int(s.get("on_time", 0) + s.get("late", 0) + s.get("absent", 0) + s.get("leave", 0))
            yield [e.employee_code or "", e.full_name, e.department, workdays, int(s.get("present", 0)), int(s.get("on_time", 0)),
                   int(s.get("late", 0)), int(s.get("absent", 0)), int(s.get("leave", 0)), s.get("hours", 0), s.get("avg_hours", 0),
                   int(s.get("late_min", 0)), (s.get("rate", 0) or 0) / 100]

    cols = [(t("col_code"), 12), (t("col_name"), 26), (t("col_dept"), 18), (t("col_workdays"), 10), (t("col_present"), 9),
            (t("col_on_time"), 9), (t("col_late"), 8), (t("col_absent"), 8), (t("col_leave"), 8), (t("col_total_hours"), 11),
            (t("col_avg_hours"), 10), (t("col_late_min"), 10), (t("col_rate"), 10)]
    return Report("monthly", f"{company} - {t('rep_monthly')}", start.strftime("%B %Y"), cols, rows,
                  f"attendance-monthly-{start:%Y-%m}.xlsx", {9: "0.00", 10: "0.00", 12: "0%"})


def employee(db: Session, cfg: Cfg, user: User, start: dt.date, end: dt.date, t: Callable[[str], str], company: str) -> Report:
    def rows() -> Iterator[list[object]]:
        for r in att.user_days(db, user, cfg, start, end):
            if r.status == "future":
                continue
            yield [r.day, t("dow_" + str(r.day.weekday())), _status_label(t, r.status), _hm(r.first_local),
                   _hm(r.last_local) if r.count > 1 else "", r.hours or None, r.late_min or None, r.count,
                   t("off_day") if r.note == "off_day" else r.note]

    cols = [(t("col_date"), 12), (t("col_day"), 10), (t("col_status"), 12), (t("col_first_in"), 10), (t("col_last_out"), 10),
            (t("col_hours"), 8), (t("col_late_min"), 10), (t("col_taps"), 7), (t("col_note"), 24)]
    code = user.employee_code or user.username
    return Report("employee", f"{company} - {user.full_name} ({code})", f"{start:%d %b %Y} - {end:%d %b %Y}", cols, rows,
                  f"attendance-{code}-{start.isoformat()}-{end.isoformat()}.xlsx".replace("/", "-"), {0: "yyyy-mm-dd", 5: "0.00"})


def location(db: Session, cfg: Cfg, start: dt.date, end: dt.date, location_id: int | None, t: Callable[[str], str], company: str) -> Report:
    def rows() -> Iterator[list[object]]:
        q = (select(Tap.local_date, Location.name, User.employee_code, User.full_name, func.min(Tap.ts), func.max(Tap.ts), func.count(Tap.id))
             .join(Location, Location.id == Tap.location_id).join(User, User.id == Tap.user_id)
             .where(Tap.local_date >= start, Tap.local_date <= end)
             .group_by(Tap.local_date, Location.name, User.employee_code, User.full_name)
             .order_by(Tap.local_date, Location.name, User.full_name))
        if location_id:
            q = q.where(Tap.location_id == location_id)
        tz = cfg.tz
        for d, lname, code, name, a, b, c in db.execute(q).yield_per(2000):
            yield [d, lname, code or "", name, att.to_local(a, tz).strftime("%H:%M"), att.to_local(b, tz).strftime("%H:%M") if c > 1 else "", c]

    cols = [(t("col_date"), 12), (t("col_location"), 24), (t("col_code"), 12), (t("col_name"), 26), (t("col_first_tap"), 10),
            (t("col_last_tap"), 10), (t("col_taps"), 7)]
    lname = ""
    if location_id:
        loc = db.get(Location, location_id)
        lname = f" - {loc.name}" if loc else ""
    return Report("location", f"{company} - {t('rep_location')}{lname}", f"{start:%d %b %Y} - {end:%d %b %Y}", cols, rows,
                  f"attendance-by-location-{start.isoformat()}-{end.isoformat()}.xlsx", {0: "yyyy-mm-dd"})


def raw(db: Session, cfg: Cfg, start: dt.date, end: dt.date, t: Callable[[str], str], company: str) -> Report:
    def rows() -> Iterator[list[object]]:
        q = (select(Tap.ts, User.employee_code, User.full_name, Location.name, Tap.distance_m, Tap.accuracy, Tap.lat, Tap.lng,
                    Tap.flagged, Tap.flag_reason, Tap.simulated, Tap.low_accuracy)
             .join(User, User.id == Tap.user_id).outerjoin(Location, Location.id == Tap.location_id)
             .where(Tap.local_date >= start, Tap.local_date <= end).order_by(Tap.ts))
        tz = cfg.tz
        for ts, code, name, lname, dist, acc, lat, lng, flagged, why, sim, low in db.execute(q).yield_per(5000):
            lt = att.to_local(ts, tz)
            yield [lt.replace(tzinfo=None), code or "", name, lname or "", dist, acc, lat, lng,
                   (why or t("yes")) if flagged else "", t("yes") if low else "", t("yes") if sim else ""]

    cols = [(t("col_time"), 18), (t("col_code"), 12), (t("col_name"), 26), (t("col_location"), 24), (t("col_distance"), 11),
            (t("col_accuracy"), 11), (t("col_lat"), 11), (t("col_lng"), 11), (t("col_flag"), 22), (t("col_low_accuracy"), 13), (t("col_simulated"), 10)]
    return Report("raw", f"{company} - {t('rep_raw')}", f"{start:%d %b %Y} - {end:%d %b %Y}", cols, rows,
                  f"attendance-raw-log-{start.isoformat()}-{end.isoformat()}.xlsx", {0: "yyyy-mm-dd hh:mm:ss"})
