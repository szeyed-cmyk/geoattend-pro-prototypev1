# GeoAttend Pro - GPS geofenced attendance PWA
# Developer: Syed Abue Tayeb Al-Zeyed
"""Command line: python -m geoattend [create-admin USERNAME | migrate | seed-demo | version]"""
from __future__ import annotations

import getpass
import sys

from . import __version__


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    cmd = args[0] if args else "help"
    if cmd == "version":
        print(__version__)
        return 0
    if cmd == "migrate":
        from .migrations import run_migrations

        v = run_migrations()
        print(f"database schema at version {v}")
        return 0
    if cmd == "create-admin":
        from .db import session_factory
        from .security.passwords import policy_errors
        from .services.users import create_user, normalize_username

        if len(args) < 2:
            print("usage: python -m geoattend create-admin USERNAME")
            return 2
        from .migrations import run_migrations

        run_migrations()
        username = normalize_username(args[1])
        pw = getpass.getpass("New admin password (10+ characters, 3 of: upper case, lower case, numbers, symbols): ")
        errs = policy_errors(pw)
        if errs:
            print("Password too weak:", ", ".join(errs))
            return 1
        with session_factory()() as db:
            u, errs = create_user(db, username=username, full_name="Administrator", password=pw, role="admin", all_locations=True,
                                  must_change=False)
            if u is None:
                print("Could not create admin:", ", ".join(errs))
                return 1
        print(f"admin '{username}' created")
        return 0
    print(__doc__ or "")
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
