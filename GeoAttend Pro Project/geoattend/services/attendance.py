# GeoAttend Pro - GPS geofenced attendance PWA
# Developer: Syed Abue Tayeb Al-Zeyed
"""Attendance rules: first tap = check-in, last tap = check-out, late / absent / off-day computation.

All heavy lifting uses grouped SQL (min/max/count per user per day) so reports stay fast for thousands of staff.
"""
from __future__ import annotations

import datetime as dt
from collections import defaultdict
from dataclasses import dataclass
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..models import Holiday, Leave, Location, Tap, User, utcnow
from .settings_store import Cfg

STATUSES = ("on_time", "late", "absent", "leave", "holiday", "off", "not_yet", "future", "not_joined")


def to_local(ts: dt.datetime, tz: ZoneInfo) -> dt.datetime:
    return ts.replace(tzinfo=dt.UTC).astimezone(tz)


def local_now(cfg: Cfg) -> dt.datetime:
    return to_local(utcnow(), cfg.tz)


def local_today(cfg: Cfg) -> dt.date:
    return local_now(cfg).date()


def daterange(start: dt.date, end: dt.date):
    d = start
    while d <= end:
        yield d
        d += dt.timedelta(days=1)


@dataclass
class DayAgg:
    first: dt.datetime  # UTC naive
    last: dt.datetime
    count: int


@dataclass
class DayResult:
    day: dt.date
    status: str
    first_local: dt.datetime | None = None
    last_local: dt.datetime | None = None
    count: int = 0
    hours: float = 0.0
    late_min: int = 0
    note: str = ""


def aggregates(db: Session, start: dt.date, end: dt.date, user_ids: list[int] | None = None) -> dict[tuple[int, dt.date], DayAgg]:
    q = (select(Tap.user_id, Tap.local_date, func.min(Tap.ts), func.max(Tap.ts), func.count(Tap.id))
         .where(Tap.local_date >= start, Tap.local_date <= end)
         .group_by(Tap.user_id, Tap.local_date))
    if user_ids is not None:
        if not user_ids:
            return {}
        if len(user_ids) <= 900:
            q = q.where(Tap.user_id.in_(user_ids))
    wanted = set(user_ids) if user_ids is not None else None
    return {(u, d): DayAgg(a, b, c) for u, d, a, b, c in db.execute(q).all() if wanted is None or u in wanted}


def leave_map(db: Session, start: dt.date, end: dt.date, user_ids: list[int] | None = None) -> dict[tuple[int, dt.date], str]:
    q = select(Leave).where(Leave.start_date <= end, Leave.end_date >= start)
    wanted = set(user_ids) if user_ids is not None else None
    out: dict[tuple[int, dt.date], str] = {}
    for lv in db.scalars(q).all():
        if wanted is not None and lv.user_id not in wanted:
            continue
        for d in daterange(max(lv.start_date, start), min(lv.end_date, end)):
            out[(lv.user_id, d)] = lv.kind
    return out


def holiday_map(db: Session, start: dt.date, end: dt.date) -> dict[dt.date, str]:
    return {h.day: h.name for h in db.scalars(select(Holiday).where(Holiday.day >= start, Holiday.day <= end)).all()}


def classify(day: dt.date, agg: DayAgg | None, cfg: Cfg, *, joined: dt.date | None, leave: str | None,
             holiday: str | None, now_local: dt.datetime) -> DayResult:
    tz = cfg.tz
    today = now_local.date()
    if agg is not None:
        fl, ll = to_local(agg.first, tz), to_local(agg.last, tz)
        hours = round((agg.last - agg.first).total_seconds() / 3600, 2) if agg.count > 1 else 0.0
        workday = day.weekday() not in cfg.weekly_off and holiday is None
        late_min = 0
        status = "on_time"
        if workday and fl.time() > cfg.late_after:
            status = "late"
            start = dt.datetime.combine(day, cfg.work_start, tzinfo=tz)
            late_min = int((fl - start).total_seconds() // 60)
        return DayResult(day, status, fl, ll, agg.count, hours, late_min, "" if workday else (holiday or "off_day"))
    if day > today:
        return DayResult(day, "future")
    if joined and day < joined:
        return DayResult(day, "not_joined")
    if holiday is not None:
        return DayResult(day, "holiday", note=holiday)
    if day.weekday() in cfg.weekly_off:
        return DayResult(day, "off")
    if leave is not None:
        return DayResult(day, "leave", note=leave)
    if day == today and now_local.time() < cfg.absent_after:
        return DayResult(day, "not_yet")
    return DayResult(day, "absent")


def user_days(db: Session, user: User, cfg: Cfg, start: dt.date, end: dt.date) -> list[DayResult]:
    aggs = aggregates(db, start, end, [user.id])
    leaves = leave_map(db, start, end, [user.id])
    hol = holiday_map(db, start, end)
    now_l = local_now(cfg)
    return [classify(d, aggs.get((user.id, d)), cfg, joined=user.joined_on, leave=leaves.get((user.id, d)),
                     holiday=hol.get(d), now_local=now_l) for d in daterange(start, end)]


def summarize(days: list[DayResult]) -> dict[str, float]:
    s: dict[str, float] = defaultdict(float)
    for r in days:
        s[r.status] += 1
        s["hours"] += r.hours
        if r.count:
            s["present"] += 1
        s["late_min"] += r.late_min
    worked = int(s["present"])
    s["avg_hours"] = round(s["hours"] / worked, 2) if worked else 0.0
    s["hours"] = round(s["hours"], 2)
    workdays = s["on_time"] + s["late"] + s["absent"] + s["leave"]
    s["rate"] = round(100 * (s["on_time"] + s["late"]) / workdays) if workdays else 0
    return dict(s)


def month_bounds(year: int, month: int) -> tuple[dt.date, dt.date]:
    start = dt.date(year, month, 1)
    nxt = dt.date(year + (month == 12), month % 12 + 1, 1)
    return start, nxt - dt.timedelta(days=1)


def taps_for_day(db: Session, user_id: int, day: dt.date) -> list[Tap]:
    return list(db.scalars(select(Tap).where(Tap.user_id == user_id, Tap.local_date == day).order_by(Tap.ts)).all())


def active_employees(db: Session) -> list[User]:
    return list(db.scalars(select(User).where(User.role == "employee", User.is_active.is_(True)).order_by(User.full_name)).all())


def today_overview(db: Session, cfg: Cfg) -> dict:
    """Counts and per-person rows for the admin dashboard."""
    now_l = local_now(cfg)
    today = now_l.date()
    emps = active_employees(db)
    ids = [e.id for e in emps]
    aggs = aggregates(db, today, today, ids)
    leaves = leave_map(db, today, today, ids)
    hol = holiday_map(db, today, today).get(today)
    last_loc: dict[int, int | None] = {}
    for uid, loc_id in db.execute(select(Tap.user_id, Tap.location_id).where(Tap.local_date == today).order_by(Tap.ts)).all():
        last_loc[uid] = loc_id
    counts = dict.fromkeys(("total", "present", "on_time", "late", "absent", "leave", "not_yet", "off", "holiday"), 0)
    rows = []
    for e in emps:
        r = classify(today, aggs.get((e.id, today)), cfg, joined=e.joined_on, leave=leaves.get((e.id, today)), holiday=hol, now_local=now_l)
        if r.status in ("not_joined", "future"):
            continue
        counts["total"] += 1
        counts[r.status] = counts.get(r.status, 0) + 1
        if r.count:
            counts["present"] += 1
        rows.append((e, r, last_loc.get(e.id)))
    locs = db.scalars(select(Location).where(Location.is_active.is_(True)).order_by(Location.name)).all()
    per_loc: dict[int, int] = defaultdict(int)
    for _e, r, lid in rows:
        if r.count and lid:
            per_loc[lid] += 1
    return {"now": now_l, "today": today, "counts": counts, "rows": rows,
            "where": [(loc, per_loc.get(loc.id, 0)) for loc in locs], "holiday": hol}


def trend(db: Session, cfg: Cfg, days: int = 7) -> list[dict]:
    """On-time / late / absent per working day for the last N working days (bar chart)."""
    now_l = local_now(cfg)
    today = now_l.date()
    hol = holiday_map(db, today - dt.timedelta(days=60), today)
    picked: list[dt.date] = []
    d = today
    while len(picked) < days and (today - d).days < 60:
        if d.weekday() not in cfg.weekly_off and d not in hol:
            picked.append(d)
        d -= dt.timedelta(days=1)
    picked.reverse()
    emps = active_employees(db)
    ids = [e.id for e in emps]
    aggs = aggregates(db, picked[0], picked[-1], ids) if picked else {}
    leaves = leave_map(db, picked[0], picked[-1], ids) if picked else {}
    out = []
    for day in picked:
        c = {"on_time": 0, "late": 0, "absent": 0}
        for e in emps:
            r = classify(day, aggs.get((e.id, day)), cfg, joined=e.joined_on, leave=leaves.get((e.id, day)), holiday=None, now_local=now_l)
            if r.status in c:
                c[r.status] += 1
        out.append({"day": day.isoformat(), **c})
    return out
