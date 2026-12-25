# GeoAttend Pro - GPS geofenced attendance PWA
# Developer: Syed Abue Tayeb Al-Zeyed
"""Load test and Excel timing (offline, temporary database, no network beyond 127.0.0.1).

    py tools/load_test.py --checkins 500 --concurrency 50      # real uvicorn server, N employees tap at once
    py tools/load_test.py --excel 500 --days 31                # build N employees x D days of taps, time every report
    py tools/load_test.py --checkins 500 --excel 500 --json ../docs/loadtest.json

The check-in test goes through the whole stack: session cookie, CSRF header, signed nonce, server-side
distance check, database write. Each simulated phone first asks for a nonce and then taps.
"""
from __future__ import annotations

import argparse
import base64
import datetime as dt
import http.client
import json
import os
import platform
import secrets
import socket
import statistics
import subprocess  # nosec B404  # starts our own server process
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urlencode

PROJECT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT))
LAT, LNG = 23.7925, 90.4148


def pct(values: list[float], p: float) -> float:
    if not values:
        return 0.0
    values = sorted(values)
    k = max(0, min(len(values) - 1, round(p / 100 * (len(values) - 1))))
    return round(values[k], 1)


def summary(values: list[float]) -> dict:
    if not values:
        return {"n": 0}
    return {"n": len(values), "min": round(min(values), 1), "p50": pct(values, 50), "p95": pct(values, 95),
            "p99": pct(values, 99), "max": round(max(values), 1), "mean": round(statistics.fmean(values), 1)}


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _env(data_dir: str, secret: str) -> dict:
    env = dict(os.environ)
    env.update({"DATA_DIR": data_dir, "SECRET_KEY": secret, "DEMO_MODE": "false", "ADMIN_PASSWORD": "", "DATABASE_URL": "",  # nosec B105  # mode name / empty placeholder, not a secret
                "LOG_LEVEL": "WARNING", "APP_ENV": "development", "FRAME_ANCESTORS": ""})
    return env


def seed_employees(n: int) -> list[tuple[str, str]]:
    """Create one location and n employees; return (session_id, csrf) per employee."""
    from geoattend import db
    from geoattend.migrations import run_migrations
    from geoattend.models import Location, User
    from geoattend.security import sessions
    from geoattend.security.passwords import hash_password

    run_migrations()
    out = []
    with db.session_factory()() as s:
        s.add(Location(name="Load Office", lat=LAT, lng=LNG, radius_m=200, open_to_all=True))
        pw = hash_password(secrets.token_urlsafe(12))
        users = [User(username=f"load{i}", full_name=f"Load Tester {i}", role="employee", employee_code=f"LD-{i:05d}",
                      password_hash=pw, must_change_password=False) for i in range(n)]
        s.add_all(users)
        s.commit()
        for u in users:
            out.append((sessions.create_session(s, u, "127.0.0.1", "load-test"), secrets.token_urlsafe(32)))
    db.dispose()
    return out


def session_cookie(secret: str, sid: str, csrf: str) -> str:
    from itsdangerous import TimestampSigner

    payload = base64.b64encode(json.dumps({"sid": sid, "csrf": csrf}).encode())
    return TimestampSigner(secret).sign(payload).decode()


def _http(port: int, method: str, path: str, headers: dict, body: bytes | None = None, timeout: float = 60) -> tuple[int, bytes]:
    """Plain HTTP to our own server on 127.0.0.1 only."""
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
    try:
        conn.request(method, path, body=body, headers=headers)
        resp = conn.getresponse()
        return resp.status, resp.read()
    finally:
        conn.close()


def one_phone(port: int, cookie: str, csrf: str) -> dict:
    hdr = {"Cookie": f"ga_session={cookie}", "Accept": "application/json"}
    t0 = time.perf_counter()
    try:
        status, raw = _http(port, "GET", "/api/checkin/nonce", hdr)
        if status != 200:
            raise RuntimeError(f"nonce HTTP {status}")
        nonce = json.loads(raw)["nonce"]
        t1 = time.perf_counter()
        body = urlencode({"nonce": nonce, "lat": LAT + 0.0003, "lng": LNG, "accuracy": 9}).encode()
        status, raw = _http(port, "POST", "/api/checkin", {**hdr, "X-CSRF-Token": csrf, "Origin": f"http://127.0.0.1:{port}",
                                                         "Content-Type": "application/x-www-form-urlencoded"}, body)
        ok = status == 200 and json.loads(raw).get("ok") is True
        t2 = time.perf_counter()
        return {"ok": ok, "nonce_ms": (t1 - t0) * 1000, "tap_ms": (t2 - t1) * 1000, "total_ms": (t2 - t0) * 1000,
                **({} if ok else {"error": f"HTTP {status}"})}
    except Exception as exc:  # noqa: BLE001 - report every failure
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"[:160]}


def run_checkins(n: int, concurrency: int) -> dict:
    tmp = tempfile.mkdtemp(prefix="ga-load-")
    secret = secrets.token_urlsafe(48)
    os.environ.update(_env(tmp, secret))
    from geoattend.config import reset_settings

    reset_settings()
    creds = seed_employees(n)
    port = free_port()
    proc = subprocess.Popen([sys.executable, "-m", "uvicorn", "main:app", "--host", "127.0.0.1", "--port", str(port),  # nosec B603
                             "--log-level", "warning"], cwd=str(PROJECT), env=_env(tmp, secret))
    try:
        for _ in range(100):
            try:
                if _http(port, "GET", "/healthz", {}, timeout=1)[0] == 200:
                    break
            except OSError:
                time.sleep(0.2)
        cookies = [(session_cookie(secret, sid, csrf), csrf) for sid, csrf in creds]
        t0 = time.perf_counter()
        with ThreadPoolExecutor(max_workers=concurrency) as pool:
            results = list(pool.map(lambda c: one_phone(port, *c), cookies))
        wall = time.perf_counter() - t0
    finally:
        proc.terminate()
        proc.wait(timeout=20)
    ok = [r for r in results if r.get("ok")]
    errors = sorted({r.get("error", "not ok") for r in results if not r.get("ok")})[:5]
    return {"employees": n, "concurrency": concurrency, "succeeded": len(ok), "failed": n - len(ok), "errors": errors,
            "wall_s": round(wall, 2), "taps_per_s": round(len(ok) / wall, 1) if wall else 0,
            "tap_ms": summary([r["tap_ms"] for r in ok]), "nonce_ms": summary([r["nonce_ms"] for r in ok])}


def run_excel(n: int, days: int) -> dict:
    tmp = tempfile.mkdtemp(prefix="ga-excel-")
    os.environ.update(_env(tmp, secrets.token_urlsafe(48)))
    from geoattend import db
    from geoattend.config import reset_settings
    from geoattend.migrations import run_migrations
    from geoattend.models import Location, Tap, User
    from geoattend.services import reports, settings_store
    from geoattend.services.attendance import local_today

    reset_settings()
    db.dispose()
    run_migrations()
    rng = secrets.SystemRandom()
    with db.session_factory()() as s:
        loc = Location(name="Head Office", lat=LAT, lng=LNG, radius_m=150, open_to_all=True)
        s.add(loc)
        users = [User(username=f"x{i}", full_name=f"Employee {i}", role="employee", employee_code=f"E-{i:05d}", password_hash="x",  # noqa: S106  # nosec B106  # mode name / empty placeholder, not a secret
                      must_change_password=False, department=("Ops", "HR", "Sales")[i % 3]) for i in range(n)]
        s.add_all(users)
        s.commit()
        cfg = settings_store.load(s, fresh=True)
        today = local_today(cfg)
        first = today.replace(day=1) - dt.timedelta(days=1)
        month_start = first.replace(day=1)
        t0 = time.perf_counter()
        rows = []
        for d in range(days):
            day = month_start + dt.timedelta(days=d)
            if day.weekday() in cfg.weekly_off:
                continue
            for u in users:
                if rng.random() < 0.06:
                    continue
                start = dt.datetime.combine(day, dt.time(2, 40)) + dt.timedelta(minutes=rng.randrange(40))  # ~08:40-09:20 Dhaka, stored as UTC
                for ts in (start, start + dt.timedelta(hours=8, minutes=rng.randrange(90))):
                    rows.append({"user_id": u.id, "location_id": loc.id, "ts": ts, "local_date": day, "lat": LAT, "lng": LNG,
                                 "accuracy": 8.0, "distance_m": 12.0})
        s.execute(Tap.__table__.insert(), rows)
        s.commit()
        seed_s = time.perf_counter() - t0
        t = lambda k, **kw: k  # noqa: E731

        def timed(name, fn):
            a = time.perf_counter()
            rep = fn()
            b = time.perf_counter()
            data = rep.xlsx()
            c = time.perf_counter()
            return name, {"build_s": round(b - a, 2), "xlsx_s": round(c - b, 2), "rows": sum(1 for _ in rep.rows()), "bytes": len(data)}

        last = month_start + dt.timedelta(days=days - 1)
        out = dict([
            timed("monthly", lambda: reports.monthly(s, cfg, month_start.year, month_start.month, t, "Load Test Ltd")),
            timed("daily", lambda: reports.daily(s, cfg, month_start + dt.timedelta(days=2), t, "Load Test Ltd")),
            timed("location", lambda: reports.location(s, cfg, month_start, last, None, t, "Load Test Ltd")),
            timed("raw", lambda: reports.raw(s, cfg, month_start, last, t, "Load Test Ltd")),
            timed("employee", lambda: reports.employee(s, cfg, users[0], month_start, last, t, "Load Test Ltd")),
        ])
    db.dispose()
    return {"employees": n, "days": days, "taps": len(rows), "seed_s": round(seed_s, 1), "reports": out}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="GeoAttend Pro load test")
    ap.add_argument("--checkins", type=int, default=0, help="number of employees that tap at the same time")
    ap.add_argument("--concurrency", type=int, default=50)
    ap.add_argument("--excel", type=int, default=0, help="employees for the Excel timing test")
    ap.add_argument("--days", type=int, default=31)
    ap.add_argument("--json", help="write results to this file")
    args = ap.parse_args(argv)
    os.chdir(PROJECT)
    res: dict = {"python": platform.python_version(), "platform": platform.platform(), "cpus": os.cpu_count()}
    if args.checkins:
        res["checkins"] = run_checkins(args.checkins, args.concurrency)
        print(json.dumps(res["checkins"], indent=1))
    if args.excel:
        res["excel"] = run_excel(args.excel, args.days)
        print(json.dumps(res["excel"], indent=1))
    if not (args.checkins or args.excel):
        ap.print_help()
        return 2
    if args.json:
        Path(args.json).write_text(json.dumps(res, indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
