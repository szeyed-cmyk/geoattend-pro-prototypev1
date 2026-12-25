# GeoAttend Pro - GPS geofenced attendance PWA
# Developer: Syed Abue Tayeb Al-Zeyed
"""Create "GeoAttend Pro Project/.env" from the root .env.example with fresh secrets.

    py tools/make_env.py            # normal mode: generates SECRET_KEY (the admin password is created on the /setup page)
    py tools/make_env.py --demo     # also sets DEMO_MODE=true (sample company, one-click demo logins)
    py tools/make_env.py --force    # overwrite an existing .env (a backup .env.bak is kept)
    py tools/make_env.py --set FRAME_ANCESTORS=https://vibe96.com

An existing .env is never overwritten without --force. No admin password is generated: on first launch the admin
opens the app and creates the admin password on the setup page. ADMIN_PASSWORD stays empty unless you set it
yourself (optional, for headless installs).
"""
from __future__ import annotations

import argparse
import re
import secrets
import shutil
import string
import sys
from pathlib import Path

PROJECT = Path(__file__).resolve().parent.parent
ROOT = PROJECT.parent
ENV = PROJECT / ".env"
CANDIDATES = [ROOT / ".env.example", PROJECT / ".env.example"]
FALLBACK = "APP_ENV=development\nSECRET_KEY=\nADMIN_USERNAME=admin\nADMIN_PASSWORD=\nDEMO_MODE=false\nDEMO_PASSWORD=\nFRAME_ANCESTORS=\n"


def strong_password(n: int = 16) -> str:
    alphabet = string.ascii_letters + string.digits
    while True:
        pw = "".join(secrets.choice(alphabet) for _ in range(n - 1)) + secrets.choice("#@%+=")
        if any(c.islower() for c in pw) and any(c.isupper() for c in pw) and any(c.isdigit() for c in pw):
            return pw


def set_value(text: str, key: str, value: str) -> str:
    pattern = re.compile(rf"^(#\s*)?{re.escape(key)}=.*$", re.MULTILINE)
    line = f"{key}={value}"
    if pattern.search(text):
        return pattern.sub(lambda _m: line, text, count=1)
    return text.rstrip("\n") + f"\n{line}\n"


def get_value(text: str, key: str) -> str:
    m = re.search(rf"^{re.escape(key)}=([^#\n]*)", text, re.MULTILINE)
    return m.group(1).strip() if m else ""


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--demo", action="store_true", help="enable demo mode (sample data + one-click demo logins)")
    ap.add_argument("--no-demo", action="store_true", help="disable demo mode in an existing .env")
    ap.add_argument("--force", action="store_true", help="recreate .env even if it exists")
    ap.add_argument("--set", action="append", default=[], metavar="KEY=VALUE", help="set a value in .env")
    args = ap.parse_args(argv)

    if ENV.exists() and not args.force:
        text = ENV.read_text(encoding="utf-8")
        changed = False
        if args.demo or args.no_demo:
            text = set_value(text, "DEMO_MODE", "true" if args.demo else "false")
            if args.demo and not get_value(text, "DEMO_PASSWORD"):
                text = set_value(text, "DEMO_PASSWORD", strong_password(14))
            changed = True
        for kv in args.set:
            if "=" not in kv:
                print(f"Ignoring --set {kv!r} (expected KEY=VALUE)")
                continue
            k, v = kv.split("=", 1)
            text = set_value(text, k.strip().upper(), v.strip())
            changed = True
        if not get_value(text, "SECRET_KEY"):
            text = set_value(text, "SECRET_KEY", secrets.token_urlsafe(48))
            changed = True
        if changed:
            ENV.write_text(text, encoding="utf-8")
            print(f"Updated {ENV}")
        else:
            print(f"{ENV} already exists - keeping it (use --force to recreate).")
        return 0

    src = next((p for p in CANDIDATES if p.exists()), None)
    text = src.read_text(encoding="utf-8") if src else FALLBACK
    if ENV.exists():
        shutil.copy2(ENV, ENV.with_suffix(".bak"))
    text = set_value(text, "SECRET_KEY", secrets.token_urlsafe(48))
    if not args.demo:
        text = set_value(text, "ADMIN_PASSWORD", "")
    if not get_value(text, "DEMO_PASSWORD"):
        text = set_value(text, "DEMO_PASSWORD", strong_password(14))
    text = set_value(text, "DEMO_MODE", "true" if args.demo else "false")
    for kv in args.set:
        if "=" in kv:
            k, v = kv.split("=", 1)
            text = set_value(text, k.strip().upper(), v.strip())
    ENV.write_text(text, encoding="utf-8")
    try:
        ENV.chmod(0o600)
    except OSError:  # pragma: no cover - Windows
        pass
    print(f"Created {ENV}")
    if not args.demo:
        print("")
        print("  On first launch, open the app and create your admin password.")
        print("")
    if args.demo:
        print("  Demo mode is ON: open http://127.0.0.1:8000 and use the one-click demo buttons.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
