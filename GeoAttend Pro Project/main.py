# GeoAttend Pro - GPS geofenced attendance PWA
# Developer: Syed Abue Tayeb Al-Zeyed
"""ASGI entry point for uvicorn / gunicorn: uvicorn main:app"""
from geoattend.main import app

__all__ = ["app"]
