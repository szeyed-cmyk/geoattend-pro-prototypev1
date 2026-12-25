# GeoAttend Pro - GPS geofenced attendance PWA
# Developer: Syed Abue Tayeb Al-Zeyed
"""Start the web app with uvicorn.

    py tools/run_server.py                  # http://127.0.0.1:8000
    py tools/run_server.py --demo           # demo mode for this run only
    py tools/run_server.py --host 0.0.0.0   # reachable from phones on the same Wi-Fi (GPS still needs HTTPS - see HowToSetup.md)
"""
from __future__ import annotations

import argparse
import os
import sys
import webbrowser
from pathlib import Path

PROJECT = Path(__file__).resolve().parent.parent


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Run GeoAttend Pro")
    ap.add_argument("--demo", action="store_true", help="force DEMO_MODE=true for this run")
    ap.add_argument("--host", default=os.environ.get("HOST", "127.0.0.1"))
    ap.add_argument("--port", type=int, default=int(os.environ.get("PORT", "8000")))
    ap.add_argument("--reload", action="store_true", help="auto-reload on code changes (development)")
    ap.add_argument("--open", action="store_true", help="open the browser")
    ap.add_argument("--workers", type=int, default=1, help="uvicorn worker processes (use PostgreSQL when > 1)")
    args = ap.parse_args(argv)
    os.chdir(PROJECT)
    sys.path.insert(0, str(PROJECT))
    if args.demo:
        os.environ["DEMO_MODE"] = "true"
        os.environ.setdefault("DEMO_PASSWORD", "")
    import uvicorn

    url = f"http://{'127.0.0.1' if args.host in ('0.0.0.0', '::') else args.host}:{args.port}"  # noqa: S104  # nosec B104  # display only
    print(f"GeoAttend Pro is starting on {url}  (Ctrl+C to stop)")
    if args.open:
        webbrowser.open(url)
    uvicorn.run("main:app", host=args.host, port=args.port, reload=args.reload, workers=None if args.reload else args.workers,
                proxy_headers=True, forwarded_allow_ips=os.environ.get("FORWARDED_ALLOW_IPS", "127.0.0.1"),
                server_header=False, log_level=os.environ.get("UVICORN_LOG_LEVEL", "info"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
