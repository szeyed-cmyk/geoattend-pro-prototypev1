# GeoAttend Pro - GPS geofenced attendance PWA
# Developer: Syed Abue Tayeb Al-Zeyed
"""Simple, versioned schema migrations (no Alembic needed).

Version 1 creates every table from the models. Later versions append small, idempotent steps to MIGRATIONS.
"""
from __future__ import annotations

import logging
from collections.abc import Callable

from sqlalchemy import inspect, select
from sqlalchemy.engine import Connection

from . import models  # noqa: F401  (registers tables)
from .db import Base, engine

log = logging.getLogger("geoattend.migrations")


def _v1(conn: Connection) -> None:
    Base.metadata.create_all(conn)


def _v2(conn: Connection) -> None:
    """1.0.1: per-office accuracy limit and location check mode, low-accuracy flag, accuracy default 50 m -> 150 m."""
    from sqlalchemy import text

    cols = {c["name"] for c in inspect(conn).get_columns("locations")}
    if "min_accuracy_m" not in cols:
        conn.execute(text("ALTER TABLE locations ADD COLUMN min_accuracy_m INTEGER"))
    if "location_mode" not in cols:
        conn.execute(text("ALTER TABLE locations ADD COLUMN location_mode VARCHAR(10)"))
    tcols = {c["name"] for c in inspect(conn).get_columns("taps")}
    if "low_accuracy" not in tcols:
        conn.execute(text("ALTER TABLE taps ADD COLUMN low_accuracy BOOLEAN NOT NULL DEFAULT FALSE"))
    if inspect(conn).has_table("app_settings"):
        row = conn.execute(text("SELECT value FROM app_settings WHERE key = 'min_accuracy_m'")).first()
        if row is not None and str(row[0]).strip() in ("50", "50.0", "100", "100.0"):
            # only the untouched old defaults are raised; a value the admin chose on purpose is kept
            conn.execute(text("UPDATE app_settings SET value = '150' WHERE key = 'min_accuracy_m'"))


def _v3(conn: Connection) -> None:
    """1.0.3: missed-punch requests. A new table only; create_all adds missing tables and leaves existing ones alone."""
    Base.metadata.create_all(conn)


def _v4(conn: Connection) -> None:
    """1.2.0: remembered sign-ins ("Remember me"). A new table only."""
    Base.metadata.create_all(conn)


def _v5(conn: Connection) -> None:
    """1.3.0: usernames may be up to 100 characters. SQLite does not enforce VARCHAR lengths, so only PostgreSQL needs it."""
    from sqlalchemy import text

    if conn.dialect.name == "postgresql":  # pragma: no cover - needs a Postgres server
        conn.execute(text("ALTER TABLE users ALTER COLUMN username TYPE VARCHAR(100)"))


def _v6(conn: Connection) -> None:
    """1.4.0: an approver for every employee and manager, and leave requests."""
    from sqlalchemy import text

    if "approver_id" not in {c["name"] for c in inspect(conn).get_columns("users")}:
        conn.execute(text("ALTER TABLE users ADD COLUMN approver_id INTEGER REFERENCES users (id) ON DELETE SET NULL"))
    if "ix_users_approver_id" not in {i["name"] for i in inspect(conn).get_indexes("users")}:
        conn.execute(text("CREATE INDEX ix_users_approver_id ON users (approver_id)"))
    Base.metadata.create_all(conn)  # adds leave_requests


MIGRATIONS: list[tuple[int, str, Callable[[Connection], None]]] = [
    (1, "initial schema", _v1),
    (2, "per-office accuracy limit, indoor-friendly accuracy default", _v2),
    (3, "missed-punch requests", _v3),
    (4, "remember-me sign-ins", _v4),
    (5, "usernames up to 100 characters", _v5),
    (6, "approvers and leave requests", _v6),
]
LATEST = MIGRATIONS[-1][0]


def current_version(conn: Connection) -> int:
    if not inspect(conn).has_table("schema_version"):
        return 0
    v = conn.execute(select(models.SchemaVersion.version).order_by(models.SchemaVersion.version.desc())).first()
    return int(v[0]) if v else 0


def run_migrations() -> int:
    eng = engine()
    with eng.begin() as conn:
        have = current_version(conn)
        for version, name, fn in MIGRATIONS:
            if version > have:
                log.info("applying migration %s: %s", version, name)
                fn(conn)
                conn.execute(models.SchemaVersion.__table__.insert().values(version=version))
        return max(have, LATEST)
