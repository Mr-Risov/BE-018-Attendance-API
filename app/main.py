"""Application composition and startup lifecycle."""
from contextlib import asynccontextmanager
from datetime import datetime
import logging
from typing import Callable
from zoneinfo import ZoneInfo
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import JSONResponse, RedirectResponse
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

    docs_url = "/docs" if settings.is_docs_enabled else None
    redoc_url = "/redoc" if settings.is_docs_enabled else None
    openapi_url = "/openapi.json" if settings.is_docs_enabled else None

    app = FastAPI(
        title="Attendance API | BE-018",
        version="1.0.0",
        description="Production attendance service. One check-in per employee per local calendar day.",
        lifespan=lifespan,
        docs_url=docs_url,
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

    @app.get("/", include_in_schema=False)
    def root():
        if settings.is_docs_enabled:
            return RedirectResponse(url="/docs")
        return JSONResponse({"service": "Attendance API | BE-018", "health": "/api/v1/health"})

    return app


app = create_app()
