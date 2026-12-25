# GeoAttend Pro - GPS geofenced attendance PWA
# Developer: Syed Abue Tayeb Al-Zeyed
"""Demo mode: sample company, ~50 employees and 30 days of history, kept current day by day.

Random numbers here only shape fake demo data (never used for security), hence the nosec markers.
"""
from __future__ import annotations

import datetime as dt
import json
import logging
import math
import random
import secrets

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..models import AppSetting, AuditLog, Holiday, Leave, LeaveRequest, Location, PunchRequest, Tap, TapRejection, User, utcnow
from ..security.passwords import hash_password
from . import geo, leave_requests, punches
from . import settings_store as store
from .attendance import local_now

log = logging.getLogger("geoattend.demo")

COMPANY = "Padma Infra Ltd."
LOCATIONS = [
    ("Head Office", "House 12, Road 45, Gulshan-2, Dhaka", 23.7925, 90.4148, 150, True, False),
    ("Project Office 1", "Road 11, Banani, Dhaka", 23.7962, 90.4062, 100, True, False),
    ("Project Office 2", "Pragati Sarani, Baridhara, Dhaka", 23.8012, 90.4205, 250, True, False),
    ("Project Office 3", "Bir Uttam Rafiqul Islam Ave, Badda, Dhaka", 23.7858, 90.4240, 180, True, False),
    ("Central Warehouse", "Tejgaon Industrial Area, Dhaka", 23.7860, 90.4060, 300, True, False),
    ("Project Office 4", "Mohakhali DOHS, Dhaka", 23.7990, 90.4125, 120, False, False),
]
FIRST = ["Rahim", "Karim", "Nusrat", "Tanvir", "Sadia", "Arif", "Mitu", "Rafiq", "Shirin", "Imran", "Farzana", "Sohel",
         "Jannat", "Mahmud", "Ruma", "Habib", "Tania", "Sabbir", "Lima", "Fahim", "Popy", "Masud", "Rokeya", "Nayeem",
         "Shampa", "Jahid", "Moushumi", "Rakib", "Afsana", "Zahid", "Mim", "Shakil", "Nadia", "Asif", "Rumana", "Kamrul",
         "Sumaiya", "Parvez", "Taslima", "Riyad", "Laboni", "Mizan", "Shapla", "Tushar", "Ayesha", "Biplob", "Dilruba",
         "Emon", "Farhan", "Ishrat"]
LAST = ["Uddin", "Ahmed", "Hossain", "Islam", "Rahman", "Akter", "Chowdhury", "Khan", "Begum", "Sarkar", "Miah", "Talukder",
        "Sheikh", "Bhuiyan", "Haque", "Mollah", "Siddique", "Karim", "Alam", "Das"]
DEPTS = [("Engineering", "Site Engineer"), ("Engineering", "Civil Engineer"), ("Operations", "Site Supervisor"),
         ("Operations", "Foreman"), ("Accounts", "Accountant"), ("HR", "HR Executive"), ("Procurement", "Purchase Officer"),
         ("Logistics", "Store Keeper"), ("Engineering", "Draftsman"), ("Operations", "Safety Officer")]
LOC_SETS = [["Head Office"], ["Project Office 1", "Head Office", "Project Office 2"], ["Project Office 2"],
            ["Project Office 3"], ["Central Warehouse"], ["Project Office 1"], ["Head Office", "Project Office 3"]]
DAYS = 30
N_EMP = 50


def _rng(seed: str) -> random.Random:
    return random.Random(seed)  # nosec B311  # deterministic fake demo data only


def _password() -> str:
    pw = get_settings().demo_password
    return pw if pw else secrets.token_urlsafe(18)


def seed(db: Session) -> None:
    if db.scalar(select(User.id).where(User.username.like("demo.%"), User.is_demo.is_(False)).limit(1)) is not None:
        log.warning("demo data not added: this database already has real accounts named demo.*")
        return
    if db.scalar(select(User).where(User.username == "demo.admin")) is not None:
        _seed_approvals(db)  # sample data made by 1.3.0 or older has no approvers yet
        db.commit()
        top_up(db)
        return
    store.save(db, {"company_name": COMPANY, "timezone": "Asia/Dhaka", "weekly_off": [4, 5]})
    locs = {}
    for name, addr, lat, lng, r, active, open_all in LOCATIONS:
        loc = Location(name=name, address=addr, lat=lat, lng=lng, radius_m=r, is_active=active, open_to_all=open_all)
        db.add(loc)
        locs[name] = loc
    db.flush()
    pw_hash = hash_password(_password())
    cfg = store.load(db, fresh=True)
    today = local_now(cfg).date()
    join = today - dt.timedelta(days=400)

    def mk(username, name, role, code, dept, desig, loc_names, all_locs=False):
        u = User(username=username, full_name=name, role=role, employee_code=code, department=dept, designation=desig,
                 password_hash=pw_hash, must_change_password=False, is_demo=True, all_locations=all_locs, joined_on=join,
                 password_changed_at=utcnow())
        u.locations = [locs[n] for n in loc_names]
        db.add(u)
        return u

    mk("demo.admin", "Farhana Rahman", "admin", "ADM-001", "HR", "HR Admin", [], True)
    mk("demo.manager", "Kamal Hossain", "manager", "MGR-002", "Operations", "Operations Manager", [], True)
    mk("demo.employee", "Rahim Uddin", "employee", "EMP-0147", "Engineering", "Site Engineer",
       ["Project Office 1", "Head Office", "Project Office 2"])
    rng = _rng("geoattend-demo-staff")
    used = {"Rahim Uddin"}
    for i in range(N_EMP - 1):
        while True:
            name = f"{rng.choice(FIRST)} {rng.choice(LAST)}"
            if name not in used:
                used.add(name)
                break
        dept, desig = DEPTS[i % len(DEPTS)]
        mk(f"demo.emp{i + 1:02d}", name, "employee", f"EMP-{201 + i:04d}", dept, desig, LOC_SETS[i % len(LOC_SETS)])
    db.flush()
    # holidays and a few leaves
    db.add(Holiday(day=dt.date(today.year, 12, 16), name="Victory Day"))
    db.add(Holiday(day=dt.date(today.year, 3, 26), name="Independence Day"))
    db.add(Holiday(day=dt.date(today.year, 2, 21), name="International Mother Language Day"))
    staff = list(db.scalars(select(User).where(User.is_demo.is_(True), User.role == "employee", User.username != "demo.employee").order_by(User.id)).all())
    for k, u in enumerate(staff[:6]):
        s = today - dt.timedelta(days=3 + k * 4)
        db.add(Leave(user_id=u.id, start_date=s, end_date=s + dt.timedelta(days=k % 3), kind=["Casual", "Sick", "Annual"][k % 3]))
    today_leave = staff[7] if len(staff) > 7 else None
    if today_leave is not None:
        db.add(Leave(user_id=today_leave.id, start_date=today, end_date=today + dt.timedelta(days=1), kind="Annual"))
    db.flush()
    _seed_approvals(db)
    db.commit()
    _gen_days(db, [d for d in (today - dt.timedelta(days=x) for x in range(DAYS, -1, -1))])
    _seed_activity(db, staff, list(locs.values()))
    log.info("demo data seeded")


LEAVE_REQUESTS = [  # (staff index or username, days from today, length, type, reason, status, note)
    ("demo.employee", 6, 3, "Annual", "Family wedding in Sylhet. Tanvir covers my site visits.", "pending", ""),
    ("demo.manager", 12, 5, "Annual", "Yearly family trip. Shift plans are ready before I leave.", "pending", ""),
    (5, 2, 1, "Casual", "Bank and passport office appointment.", "pending", ""),
    (12, 9, 2, "Annual", "Moving to a new flat.", "pending", ""),
    ("demo.employee", -16, 2, "Sick", "Fever, the doctor advised two days of rest.", "approved", "Get well soon."),
    (14, 20, 4, "Annual", "Visiting my parents in Khulna.", "approved", ""),
    ("demo.manager", -30, 1, "Casual", "Parents' day at my daughter's school.", "approved", ""),
    (10, 4, 3, "Casual", "Trip with friends.", "rejected", "Slab casting is on these days. Please choose the week after."),
]


def _seed_approvals(db: Session) -> None:
    """Approvers and leave requests, so the whole chain can be tried: employee -> manager -> admin."""
    who = {u.username: u for u in db.scalars(select(User).where(User.is_demo.is_(True)).order_by(User.id)).all()}
    boss, manager = who.get("demo.admin"), who.get("demo.manager")
    if boss is None or manager is None or manager.approver_id is not None:
        return
    manager.approver_id = boss.id
    staff = [u for u in who.values() if u.role == "employee" and u.username != "demo.employee"]
    for i, u in enumerate(staff):  # a few people report to the admin, to show both routes
        u.approver_id = boss.id if i % 4 == 0 else manager.id
    if "demo.employee" in who:
        who["demo.employee"].approver_id = manager.id
    db.flush()
    today = local_now(store.load(db)).date()
    now = utcnow()
    for k, (person, offset, length, kind, reason, status, note) in enumerate(LEAVE_REQUESTS):
        u = who.get(person) if isinstance(person, str) else staff[person % len(staff)] if staff else None
        if u is None:
            continue
        start = today + dt.timedelta(days=offset)
        req = LeaveRequest(user_id=u.id, approver_id=u.approver_id, leave_type=kind, start_date=start, end_date=start + dt.timedelta(days=length - 1),
                           reason=reason, created_at=now + dt.timedelta(days=min(offset, 0) - 1, hours=k, minutes=13 * k))
        db.add(req)
        db.flush()
        if status != "pending" and u.approver_id is not None:
            db.refresh(req)
            decider = boss if u.approver_id == boss.id else manager
            if leave_requests.decide(db, req, decider, note, status == "approved") is None:
                req.reviewed_at = req.created_at + dt.timedelta(hours=3)
    db.flush()


REJECTIONS = [  # (hours ago, reason, detail, metres outside / None, accuracy)
    (2, "outside", "Project Office 1", 420.0, 14.0), (5, "poor_accuracy", "limit 100 m", None, 640.0),
    (9, "too_soon", "wait 41s", None, 9.0), (26, "device_mismatch", "", None, 12.0),
    (31, "outside", "Head Office", 1830.0, 22.0), (50, "bad_reading", "", None, None),
    (74, "outside", "Project Office 2", 265.0, 18.0), (98, "poor_accuracy", "limit 100 m", None, 1200.0),
]
AUDIT = [  # (hours ago, actor, action, target, detail)
    (1, "Farhana Rahman", "report_downloaded", "monthly", "attendance-monthly.xlsx"),
    (3, "Farhana Rahman", "location_updated", "Project Office 2", "radius 200 -> 250 m"),
    (20, "Kamal Hossain", "device_reset", "demo.emp07", "new phone"),
    (27, "Farhana Rahman", "user_created", "demo.emp49", "role=employee"),
    (48, "Farhana Rahman", "settings_changed", "late_after", "09:15 -> 09:30"),
    (70, "Farhana Rahman", "users_imported", "12 users", "staff.xlsx"),
    (96, "Farhana Rahman", "location_created", "Central Warehouse", "r=300 m"),
]


def _seed_activity(db: Session, staff: list[User], locs: list[Location]) -> None:
    """Sample rejected taps, flagged taps and audit entries so those admin pages are not empty in the demo."""
    now = utcnow()
    for k, (h, reason, detail, dist, acc) in enumerate(REJECTIONS):
        u = staff[(k * 5) % len(staff)]
        db.add(TapRejection(user_id=u.id, ts=now - dt.timedelta(hours=h, minutes=7 * k), reason=reason, detail=detail,
                            lat=23.79 + k / 1000, lng=90.41 + k / 1000, accuracy=acc, distance_m=dist, ip="demo"))
    taps = db.scalars(select(Tap).where(Tap.ts < now - dt.timedelta(days=1)).order_by(Tap.ts.desc()).limit(40)).all()
    for t, why in zip(taps[::13], ["impossible jump: 4.2 km in 3 min", "accuracy near limit (96 m)", "new device for this account"], strict=False):
        t.flagged, t.flag_reason = True, why
    _seed_punches(db, staff)
    admin = db.scalar(select(User).where(User.username == "demo.admin"))
    for h, actor, action, target, detail in AUDIT:
        db.add(AuditLog(ts=now - dt.timedelta(hours=h), actor_id=admin.id if admin and actor == admin.full_name else None,
                        actor_name=actor, action=action, target=target, detail=detail, ip="demo"))
    db.commit()


PUNCHES = [  # (staff index, working days ago, kind, time, reason, status)
    (3, 1, "out", "18:10", "Phone battery died before I left the site.", "pending"),
    (12, 1, "in", "08:55", "Went straight to the client meeting in the morning.", "pending"),
    (21, 2, "out", "18:25", "Forgot to tap while closing the warehouse.", "pending"),
    (30, 3, "in", "09:05", "No mobile network at the basement gate.", "approved"),
    (9, 4, "out", "18:00", "Left with the delivery truck.", "approved"),
    (17, 5, "in", "08:40", "Phone was at the repair shop.", "rejected"),
]


def _seed_punches(db: Session, staff: list[User]) -> None:
    """Missed-punch requests so the approval queue has something to try."""
    cfg = store.load(db)
    today = local_now(cfg).date()
    work = [d for d in (today - dt.timedelta(days=x) for x in range(1, 30)) if d.weekday() not in cfg.weekly_off]
    bosses = {u.id: u for u in db.scalars(select(User).where(User.is_demo.is_(True), User.role != "employee")).all()}
    for idx, back, kind, hhmm, reason, status in PUNCHES:
        u, day = staff[idx % len(staff)], work[back - 1]
        local = dt.datetime.combine(day, dt.time.fromisoformat(hhmm), tzinfo=cfg.tz)
        ts = local.astimezone(dt.UTC).replace(tzinfo=None)
        req = PunchRequest(user_id=u.id, location_id=u.locations[0].id if u.locations else None, punch_date=day, punch_ts=ts, kind=kind,
                           reason=reason, created_at=ts + dt.timedelta(hours=2))
        db.add(req)
        db.flush()
        boss = bosses.get(u.approver_id)
        if status == "approved" and boss is not None:
            punches.approve(db, req, boss, "")
        if status != "pending" and boss is not None:
            req.status, req.decided_by, req.decided_at = status, boss.id, req.created_at + dt.timedelta(hours=1, minutes=20 + 11 * back)
    db.commit()


def _gen_days(db: Session, days: list[dt.date]) -> None:
    cfg = store.load(db, fresh=True)
    tz = cfg.tz
    now_l = local_now(cfg)
    today = now_l.date()
    users = db.scalars(select(User).where(User.is_demo.is_(True), User.role == "employee", User.is_active.is_(True))).all()
    leaves = {(lv.user_id, d) for lv in db.scalars(select(Leave)).all()
              for d in (lv.start_date + dt.timedelta(days=i) for i in range((lv.end_date - lv.start_date).days + 1))}
    hol = {h.day for h in db.scalars(select(Holiday)).all()}
    batch = []
    for day in days:
        if day.weekday() in cfg.weekly_off or day in hol:
            continue
        for u in users:
            if (u.id, day) in leaves:
                continue
            if u.username == "demo.employee" and day == today:
                continue  # the visitor checks in themselves
            r = _rng(f"{u.id}-{day.isoformat()}")
            if r.random() < 0.08:
                continue  # absent
            late = r.random() < 0.16
            start_min = 9 * 60 + (r.randint(17, 75) if late else r.randint(-32, 13))
            end_min = 17 * 60 + 30 + r.randint(0, 95)
            locs = u.locations or []
            if not locs:
                continue
            loc = locs[0]
            if u.id % 5 == 0:  # night-shift crew: the demo shows live taps at any hour a visitor opens it
                start_min, end_min = r.randint(0, 6), 8 * 60 + r.randint(0, 40)
            times = [start_min, end_min]
            if r.random() < 0.3:
                times.insert(1, r.randint(12 * 60 + 50, 14 * 60 + 10))
            prev = None
            for j, m in enumerate(times):
                local = dt.datetime.combine(day, dt.time(m // 60, m % 60, r.randint(0, 59)), tzinfo=tz)
                if local > now_l:
                    break
                tap_loc = loc if j == 0 or len(locs) == 1 or r.random() < 0.7 else locs[r.randrange(len(locs))]
                ang, dist = r.random() * 2 * math.pi, r.random() * tap_loc.radius_m * 0.7
                lat, lng = geo.offset(tap_loc.lat, tap_loc.lng, dist * math.cos(ang), dist * math.sin(ang))
                ts = local.astimezone(dt.UTC).replace(tzinfo=None)
                if prev is not None and ts <= prev:
                    continue
                prev = ts
                batch.append(Tap(user_id=u.id, location_id=tap_loc.id, ts=ts, local_date=day, lat=round(lat, 6), lng=round(lng, 6),
                                 accuracy=float(r.randint(5, 30)), distance_m=round(dist, 1), ip="demo", user_agent="demo"))
    db.add_all(batch)
    row = db.get(AppSetting, "_demo_through")
    if row is None:
        db.add(AppSetting(key="_demo_through", value=json.dumps([today.isoformat(), now_l.strftime("%H:%M")])))
    else:
        row.value = json.dumps([today.isoformat(), now_l.strftime("%H:%M")])
    db.commit()


def top_up(db: Session) -> None:
    """Fill demo history up to now (called at start-up and from the dashboard) so 'today' always looks alive."""
    row = db.get(AppSetting, "_demo_through")
    if row is None:
        return
    try:
        last_day_s, _hm = json.loads(row.value)
        last_day = dt.date.fromisoformat(last_day_s)
    except (ValueError, TypeError):  # pragma: no cover
        return
    cfg = store.load(db)
    now_l = local_now(cfg)
    today = now_l.date()
    if last_day > today:  # pragma: no cover - clock moved backwards
        return
    # regenerate the last generated day and every day since (only taps after the stored time are new)
    start = max(last_day, today - dt.timedelta(days=DAYS))
    db.query(Tap).filter(Tap.local_date >= start, Tap.ip == "demo").delete()
    db.commit()
    _gen_days(db, [start + dt.timedelta(days=i) for i in range((today - start).days + 1)])
    db.query(Tap).filter(Tap.local_date < today - dt.timedelta(days=DAYS + 5), Tap.ip == "demo").delete()
    db.commit()
