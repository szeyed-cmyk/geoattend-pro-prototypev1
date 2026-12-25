# GeoAttend Pro - GPS geofenced attendance PWA
# Developer: Syed Abue Tayeb Al-Zeyed
"""ASGI entry point: uvicorn geoattend.main:app"""
from __future__ import annotations

from .web.app import create_app

app = create_app()
