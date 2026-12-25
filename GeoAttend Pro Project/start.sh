#!/usr/bin/env bash
# GeoAttend Pro - start script for macOS / Linux
# Developer: Syed Abue Tayeb Al-Zeyed
#   ./start.sh          normal mode
#   ./start.sh --demo   demo mode (sample company + one-click demo logins)
set -euo pipefail
cd "$(dirname "$0")"
PY="${PYTHON:-python3.12}"
command -v "$PY" >/dev/null 2>&1 || PY=python3
if [ ! -x .venv/bin/python ]; then
  echo "Creating virtual environment with $PY ..."
  "$PY" -m venv .venv
fi
if [ ! -f .venv/.deps-1.4.0 ]; then
  .venv/bin/python -m pip install --upgrade pip
  .venv/bin/python -m pip install --require-hashes -r requirements.lock
  touch .venv/.deps-1.4.0
fi
if [ ! -f .env ]; then
  if [ "${1:-}" = "--demo" ]; then .venv/bin/python tools/make_env.py --demo; else .venv/bin/python tools/make_env.py; fi
fi
exec .venv/bin/python tools/run_server.py "$@"
