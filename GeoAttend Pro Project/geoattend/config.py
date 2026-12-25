# GeoAttend Pro - GPS geofenced attendance PWA
# Developer: Syed Abue Tayeb Al-Zeyed
"""Runtime configuration from environment variables (and the project .env file).

Nothing secret has a default. In production a missing SECRET_KEY stops the app.
"""
from __future__ import annotations

import logging
import os
import secrets
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlparse

PROJECT_DIR = Path(__file__).resolve().parent.parent
log = logging.getLogger("geoattend.config")


def _read_dotenv(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if not path.is_file():
        return values
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        values[key.strip()] = value
    return values


def _bool(v: str | None, default: bool = False) -> bool:
    if v is None or v == "":
        return default
    return v.strip().lower() in {"1", "true", "yes", "on"}


def _int(v: str | None, default: int) -> int:
    try:
        return int(str(v).strip())
    except (TypeError, ValueError):
        return default


@dataclass
class Settings:
    app_env: str = "development"
    secret_key: str = ""
    database_url: str = ""
    data_dir: Path = field(default_factory=lambda: PROJECT_DIR / "data")
    demo_mode: bool = False
    demo_password: str = ""
    admin_username: str = "admin"
    admin_password: str = ""
    frame_ancestors: str = ""
    map_tile_url: str = "https://tile.openstreetmap.org/{z}/{x}/{y}.png"
    map_attribution: str = "&copy; OpenStreetMap contributors"
    landing_first: bool = False
    remember_me_days: int = 30
    employee_session_hours: int = 12
    admin_session_hours: int = 12
    idle_minutes_admin: int = 60
    idle_minutes_employee: int = 720
    max_upload_mb: int = 5
    max_import_rows: int = 5000
    max_db_import_mb: int = 25
    log_level: str = "INFO"
    force_https: bool = False
    secret_generated: bool = False

    @property
    def is_production(self) -> bool:
        return self.app_env.lower() == "production"

    @property
    def framed(self) -> bool:
        return bool(self.frame_ancestors.strip())

    @property
    def cookie_secure(self) -> bool:
        return self.is_production or self.framed or self.force_https

    @property
    def sqlalchemy_url(self) -> str:
        url = self.database_url.strip()
        if not url:
            name = "geoattend-demo.sqlite3" if self.demo_mode else "geoattend.sqlite3"
            return f"sqlite:///{(self.data_dir / name).as_posix()}"
        if url.startswith("postgres://"):
            url = "postgresql+psycopg://" + url[len("postgres://"):]
        elif url.startswith("postgresql://"):
            url = "postgresql+psycopg://" + url[len("postgresql://"):]
        return url

    @property
    def tile_origin(self) -> str:
        """Scheme+host of the map tile server, for the CSP img-src allowance."""
        u = urlparse(self.map_tile_url.replace("{s}", "a"))
        if u.scheme != "https" or not u.netloc:
            return ""
        host = u.netloc
        if "{s}." in self.map_tile_url:
            host = "*." + host.split(".", 1)[1]
        return f"https://{host}"

    @property
    def frame_sources(self) -> list[str]:
        out = []
        for tok in self.frame_ancestors.split():
            u = urlparse(tok.replace("*.", "wildcard."))
            if u.scheme == "https" and u.netloc and not any(c in tok for c in ";'\""):
                out.append(tok)
        return out


def load_settings() -> Settings:
    file_values = _read_dotenv(PROJECT_DIR / ".env")

    def get(key: str, default: str = "") -> str:
        v = os.environ.get(key)
        if v is None:
            v = file_values.get(key, default)
        return v

    s = Settings(
        app_env=get("APP_ENV", "development") or "development",
        secret_key=get("SECRET_KEY"),
        database_url=get("DATABASE_URL"),
        data_dir=Path(get("DATA_DIR") or (PROJECT_DIR / "data")),
        demo_mode=_bool(get("DEMO_MODE")),
        demo_password=get("DEMO_PASSWORD"),
        admin_username=(get("ADMIN_USERNAME", "admin") or "admin").strip().lower(),
        admin_password=get("ADMIN_PASSWORD"),
        frame_ancestors=get("FRAME_ANCESTORS"),
        map_tile_url=get("MAP_TILE_URL") or Settings.map_tile_url,
        map_attribution=get("MAP_ATTRIBUTION") or Settings.map_attribution,
        landing_first=_bool(get("LANDING_FIRST"), default=_bool(get("DEMO_MODE"))),
        remember_me_days=min(90, max(1, _int(get("REMEMBER_ME_DAYS"), 30))),
        employee_session_hours=_int(get("EMPLOYEE_SESSION_HOURS"), 12),
        admin_session_hours=_int(get("ADMIN_SESSION_HOURS"), 12),
        idle_minutes_admin=_int(get("ADMIN_IDLE_MINUTES"), 60),
        idle_minutes_employee=_int(get("EMPLOYEE_IDLE_MINUTES"), 720),
        max_upload_mb=_int(get("MAX_UPLOAD_MB"), 5),
        max_import_rows=_int(get("MAX_IMPORT_ROWS"), 5000),
        max_db_import_mb=min(500, max(1, _int(get("MAX_DB_IMPORT_MB"), 25))),
        log_level=get("LOG_LEVEL", "INFO") or "INFO",
        force_https=_bool(get("FORCE_HTTPS")),
    )
    if len(s.secret_key) < 32:
        if s.is_production:
            raise RuntimeError("SECRET_KEY must be set (32+ characters) when APP_ENV=production. Run: py tools/make_env.py")
        s.secret_key = secrets.token_urlsafe(48)
        s.secret_generated = True
        log.warning("SECRET_KEY not set - using a temporary key; sessions end when the server restarts.")
    if s.demo_mode and s.is_production and len(s.demo_password) < 8:
        raise RuntimeError("DEMO_PASSWORD (8+ characters) is required when DEMO_MODE=true in production.")
    return s


_settings: Settings | None = None


def get_settings() -> Settings:
    global _settings
    if _settings is None:
        _settings = load_settings()
    return _settings


def reset_settings() -> None:
    """Used by tests and tools after changing environment variables."""
    global _settings
    _settings = None
