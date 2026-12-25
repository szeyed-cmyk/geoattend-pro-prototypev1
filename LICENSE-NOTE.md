# Licence note - GeoAttend Pro v1.4.0

Developer: Syed Abue Tayeb Al-Zeyed

## Your licence
Buying GeoAttend Pro from the Vibe96 marketplace gives you the right to:
- install and use it for your own organisation or for your clients' organisations
- change the source code as you need
- deploy it on as many servers as you need

You may not resell or redistribute the source code itself, in original or modified form, as a competing product or template. The full terms are those shown on the Vibe96 listing at the time of purchase.

The software is provided "as is", without warranty of any kind. GPS readings come from the user's device. Like every browser-based attendance system, it cannot fully detect GPS-spoofing apps on rooted or jailbroken phones (see docs/SECURITY-AUDIT.md). Use it together with your normal HR controls.

## Third-party components (all permissive licences)
| Component | Licence | Use |
|---|---|---|
| FastAPI, Starlette, Pydantic | MIT | web framework |
| Uvicorn | BSD-3-Clause | ASGI server |
| SQLAlchemy | MIT | database layer |
| psycopg | LGPL-3.0 (unmodified, dynamically used) | PostgreSQL driver (optional at run time) |
| Jinja2, MarkupSafe, itsdangerous | BSD-3-Clause | templates, signing |
| argon2-cffi | MIT | password hashing |
| Pillow | MIT-CMU (HPND) | image re-encoding |
| openpyxl, et-xmlfile | MIT | Excel files |
| python-multipart | Apache-2.0 | form parsing |
| tzdata | Apache-2.0 | time zones on Windows |
| Leaflet 1.9.4 | BSD-2-Clause (file: static/vendor/leaflet/LICENSE) | maps |
| Chart.js 4 | MIT | dashboard charts |
| Inter, Plus Jakarta Sans | SIL Open Font License 1.1 | fonts |
| OpenStreetMap tiles | © OpenStreetMap contributors (ODbL); follow the tile usage policy or use your own tile server for heavy traffic (MAP_TILE_URL) | map tiles |
