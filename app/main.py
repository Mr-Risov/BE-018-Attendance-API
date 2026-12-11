"""Application composition and startup lifecycle."""
from contextlib import asynccontextmanager
from datetime import datetime
import html
import logging
from pathlib import Path
from typing import Callable
from zoneinfo import ZoneInfo
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.openapi.docs import get_redoc_html, get_swagger_ui_html
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from app.api.routes import router
from app.core.config import Settings
from app.core.errors import register_handlers
from app.core.logging_config import configure_logging
from app.core.security import SlidingWindowRateLimiter, register_security_middleware
from app.repositories.attendance import AttendanceRepository
from app.services.attendance import AttendanceService, utc_now

if not logging.getLogger().handlers:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )

_OPENAPI_TAGS = [
    {"name": "Attendance", "description": "Daily employee check-in and record lookup (one check-in per local calendar day)."},
    {"name": "Health", "description": "Service liveness and SQLite database connectivity probe."},
]

_STATIC_DIR = Path(__file__).resolve().parent / "docs_portal" / "static"
_PORTAL_TEMPLATE = (_STATIC_DIR / "portal.html").read_text(encoding="utf-8")
_SECONDARY_NAV_TEMPLATE = (_STATIC_DIR / "secondary_nav.html").read_text(encoding="utf-8")
_GITHUB_REPO_URL = "https://github.com/Mr-Risov/BE-018-Attendance-API"


def _render_portal_html(settings: Settings) -> HTMLResponse:
    content = (
        _PORTAL_TEMPLATE
        .replace("__TIMEZONE__", html.escape(settings.timezone, quote=True))
        .replace("__AUTH_REQUIRED__", "true" if settings.api_key else "false")
        .replace("__GITHUB_URL__", html.escape(_GITHUB_REPO_URL, quote=True))
    )
    return HTMLResponse(content=content)


def _wrap_secondary_docs_html(base_html: str, active: str) -> HTMLResponse:
    """Inject external secondary.css and secondary_nav.html into Swagger UI or ReDoc."""
    css_link = '<link rel="stylesheet" href="/static/docs/secondary.css" />'
    nav_html = (
        _SECONDARY_NAV_TEMPLATE
        .replace("__SWAGGER_ACTIVE__", "active" if active == "swagger" else "")
        .replace("__REDOC_ACTIVE__", "active" if active == "redoc" else "")
    )
    styled = (
        base_html
        .replace("</head>", f"{css_link}</head>", 1)
        .replace("<body>", f"<body>{nav_html}", 1)
        .replace("</body>", "</div></body>", 1)
    )
    return HTMLResponse(content=styled)


def create_app(settings: Settings | None = None, clock: Callable[[], datetime] = utc_now) -> FastAPI:
    settings = settings or Settings()
    configure_logging(settings.log_dir, settings.log_max_bytes, settings.log_backup_count)
    repository = AttendanceRepository(settings.database_path, timeout_seconds=settings.db_timeout_seconds)
    service = AttendanceService(repository, ZoneInfo(settings.timezone), clock)
    rate_limiter = SlidingWindowRateLimiter(settings.rate_limit_per_minute)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        repository.initialize()
        yield

    openapi_url = "/openapi.json" if settings.is_docs_enabled else None

    app = FastAPI(
        title="Attendance API | BE-018",
        version="1.0.0",
        description=(
            "Production attendance service enforcing one check-in per employee per local calendar day. "
            "Server derives the attendance date in the configured timezone and stores UTC timestamps."
        ),
        openapi_tags=_OPENAPI_TAGS,
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
        openapi_url=openapi_url,
    )
    app.state.settings = settings
    app.state.repository = repository
    app.state.service = service

    if settings.cors_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=list(settings.cors_origins),
            allow_methods=["GET", "POST"],
            allow_headers=["Content-Type", "X-API-Key", "X-Request-ID"],
        )

    if settings.allowed_hosts:
        app.add_middleware(TrustedHostMiddleware, allowed_hosts=list(settings.allowed_hosts))
    register_security_middleware(app, rate_limiter, settings.max_body_bytes)
    register_handlers(app)
    app.include_router(router)

    if settings.is_docs_enabled and openapi_url:
        app.mount("/static/docs", StaticFiles(directory=str(_STATIC_DIR)), name="docs-static")

        @app.get("/docs", include_in_schema=False)
        def documentation_portal() -> HTMLResponse:
            return _render_portal_html(settings)

        @app.get("/swagger", include_in_schema=False)
        def swagger_ui() -> HTMLResponse:
            raw = get_swagger_ui_html(openapi_url=openapi_url, title=f"{app.title} — Swagger UI").body.decode("utf-8")
            return _wrap_secondary_docs_html(raw, "swagger")

        @app.get("/redoc", include_in_schema=False)
        def redoc_ui() -> HTMLResponse:
            raw = get_redoc_html(openapi_url=openapi_url, title=f"{app.title} — ReDoc").body.decode("utf-8")
            return _wrap_secondary_docs_html(raw, "redoc")

    @app.get("/", include_in_schema=False)
    def root():
        if settings.is_docs_enabled:
            return _render_portal_html(settings)
        return JSONResponse({"service": "Attendance API | BE-018", "health": "/api/v1/health"})

    return app


app = create_app()
