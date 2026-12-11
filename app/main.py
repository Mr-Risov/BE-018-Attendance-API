"""Application composition and startup lifecycle."""
from contextlib import asynccontextmanager
from datetime import datetime
import logging
from typing import Callable
from zoneinfo import ZoneInfo
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.openapi.docs import get_swagger_ui_html
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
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

_DOCS_CUSTOM_HEAD = """
<style>
  :root { --be-navy: #0f2239; --be-teal: #0b8a82; --be-bg: #f4f7fa; --be-border: #d9e2ec; }
  *, *::before, *::after { box-sizing: border-box; }
  html, body { margin: 0; padding: 0; background: var(--be-bg); font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; overflow-x: hidden; }
  .be-banner {
    background: linear-gradient(135deg, #0f2239 0%, #163354 100%);
    color: #fff;
    border-bottom: 4px solid var(--be-teal);
    padding: 16px 24px;
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    justify-content: space-between;
    gap: 12px;
  }
  .be-banner-title { font-size: 20px; font-weight: 700; letter-spacing: 0.01em; margin: 0; }
  .be-banner-sub { font-size: 13px; color: #cbd8e6; margin: 4px 0 0; line-height: 1.4; }
  .be-links { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; }
  .be-pill {
    display: inline-block;
    padding: 6px 12px;
    border-radius: 6px;
    font-size: 12px;
    font-weight: 600;
    text-decoration: none;
    color: #fff;
    background: rgba(255,255,255,0.1);
    border: 1px solid rgba(255,255,255,0.2);
  }
  .be-pill:hover { background: var(--be-teal); border-color: var(--be-teal); }
  .be-pill.live { background: rgba(11,138,130,0.25); border-color: #3fd1c7; color: #8ff5ed; }

  /* Contain Swagger UI strictly inside its cards and viewport */
  .swagger-ui { width: 100%; overflow-x: hidden; }
  .swagger-ui .topbar { display: none; }
  .swagger-ui .wrapper { width: 100%; max-width: 1080px; margin: 0 auto; padding: 16px 18px 48px; }
  .swagger-ui .info {
    background: #fff;
    border: 1px solid var(--be-border);
    border-left: 5px solid var(--be-teal);
    border-radius: 10px;
    padding: 20px 22px;
    margin: 12px 0 20px;
    box-shadow: 0 2px 10px rgba(15,34,57,0.05);
  }
  .swagger-ui .info .title { color: var(--be-navy); font-size: 26px; line-height: 1.25; word-break: break-word; }
  .swagger-ui .info .description, .swagger-ui .info p { color: #334e68; font-size: 14px; line-height: 1.6; overflow-wrap: anywhere; }
  .swagger-ui .filter-container { margin: 0 0 16px; padding: 0; }
  .swagger-ui .filter .operation-filter-input {
    width: 100%;
    border-radius: 8px;
    border: 1px solid var(--be-border);
    padding: 10px 14px;
    font-size: 14px;
    background: #fff;
  }
  .swagger-ui .opblock-tag {
    font-size: 18px;
    color: var(--be-navy);
    border-bottom: 2px solid var(--be-border);
    padding: 10px 4px;
    margin: 12px 0;
  }
  .swagger-ui .opblock {
    background: #fff;
    border-radius: 10px;
    overflow: hidden;
    box-shadow: 0 2px 8px rgba(15,34,57,0.05);
    margin-bottom: 14px;
  }
  .swagger-ui .opblock .opblock-summary {
    flex-wrap: wrap;
    gap: 8px;
    padding: 10px 14px;
  }
  .swagger-ui .opblock .opblock-summary-path {
    max-width: 100%;
    min-width: 0;
    word-break: break-word;
    overflow-wrap: anywhere;
    white-space: normal;
  }
  .swagger-ui .opblock .opblock-summary-description {
    min-width: 0;
    flex: 1 1 200px;
    word-break: break-word;
    overflow-wrap: anywhere;
  }
  .swagger-ui .opblock-body,
  .swagger-ui .opblock-section,
  .swagger-ui .responses-wrapper,
  .swagger-ui .responses-inner,
  .swagger-ui .table-container {
    max-width: 100%;
    overflow-x: auto;
  }
  .swagger-ui pre,
  .swagger-ui pre.microlight,
  .swagger-ui code,
  .swagger-ui textarea {
    max-width: 100% !important;
    overflow-x: auto !important;
    white-space: pre-wrap !important;
    word-break: break-word !important;
    overflow-wrap: anywhere !important;
  }
  .swagger-ui table { width: 100%; border-collapse: collapse; }
  .swagger-ui table td, .swagger-ui table th {
    word-break: break-word;
    overflow-wrap: anywhere;
    vertical-align: top;
  }
  .swagger-ui .model-box { max-width: 100%; overflow-x: auto; display: block; }
  .swagger-ui .btn.execute { background-color: var(--be-teal); border-color: var(--be-teal); border-radius: 6px; }
  .swagger-ui .btn.try-out__btn { border-radius: 6px; }
  @media (max-width: 640px) {
    .be-banner { padding: 14px 16px; }
    .swagger-ui .wrapper { padding: 10px 12px 32px; }
    .swagger-ui .info { padding: 14px 16px; }
    .swagger-ui .info .title { font-size: 21px; }
  }
</style>
"""

_DOCS_BANNER = """
<div class="be-banner">
  <div>
    <div class="be-banner-title">BE-018 Attendance API</div>
    <div class="be-banner-sub">One employee &bull; One check-in &bull; One local calendar day (Asia/Kolkata) &bull; UTC timestamps</div>
  </div>
  <div class="be-links">
    <a class="be-pill live" href="/api/v1/health" target="_blank">Health: /api/v1/health</a>
    <a class="be-pill" href="/redoc" target="_blank">ReDoc</a>
    <a class="be-pill" href="/openapi.json" target="_blank">OpenAPI JSON</a>
  </div>
</div>
"""


def _render_custom_docs(openapi_url: str, title: str) -> HTMLResponse:
    base_html = get_swagger_ui_html(
        openapi_url=openapi_url,
        title=f"{title} — API Docs",
        swagger_ui_parameters={
            "docExpansion": "list",
            "defaultModelsExpandDepth": 1,
            "displayRequestDuration": True,
            "filter": True,
            "persistAuthorization": True,
        },
    ).body.decode("utf-8")
    styled = base_html.replace("</head>", f"{_DOCS_CUSTOM_HEAD}</head>", 1).replace("<body>", f"<body>{_DOCS_BANNER}", 1)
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

    redoc_url = "/redoc" if settings.is_docs_enabled else None
    openapi_url = "/openapi.json" if settings.is_docs_enabled else None

    app = FastAPI(
        title="Attendance API | BE-018",
        version="1.0.0",
        description=(
            "Production attendance service enforcing one check-in per employee per local calendar day. "
            "Try `POST /api/v1/attendance/check-in` with `{\"employee_id\": \"EMP-001\"}`."
        ),
        openapi_tags=_OPENAPI_TAGS,
        lifespan=lifespan,
        docs_url=None,
        redoc_url=redoc_url,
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
        @app.get("/docs", include_in_schema=False)
        def custom_swagger_ui() -> HTMLResponse:
            return _render_custom_docs(openapi_url, app.title)

    @app.get("/", include_in_schema=False)
    def root():
        if settings.is_docs_enabled:
            return RedirectResponse(url="/docs")
        return JSONResponse({"service": "Attendance API | BE-018", "health": "/api/v1/health"})

    return app


app = create_app()
