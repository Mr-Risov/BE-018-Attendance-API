"""Consistent public error format; never expose raw internal exceptions."""
import logging
import sqlite3
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException

logger = logging.getLogger("attendance.error")


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str) -> None:
        self.status, self.code, self.message = status, code, message
        super().__init__(message)


def error_response(
    status: int,
    code: str,
    message: str,
    details: list[dict[str, str]] | None = None,
    headers: dict[str, str] | None = None,
) -> JSONResponse:
    payload: dict[str, object] = {"code": code, "message": message}
    if details is not None:
        payload["details"] = details
    return JSONResponse(status_code=status, content={"error": payload}, headers=headers)


def register_handlers(app: FastAPI) -> None:
    @app.exception_handler(ApiError)
    async def domain_error(_: Request, exc: ApiError):
        return error_response(exc.status, exc.code, exc.message)

    @app.exception_handler(RequestValidationError)
    async def validation_error(_: Request, exc: RequestValidationError):
        details = [{"field": ".".join(map(str, e["loc"])), "type": e["type"]} for e in exc.errors()]
        return error_response(422, "VALIDATION_ERROR", "Request validation failed.", details)

    @app.exception_handler(HTTPException)
    async def http_error(_: Request, exc: HTTPException):
        messages = {404: ("NOT_FOUND", "Resource not found."), 405: ("METHOD_NOT_ALLOWED", "HTTP method not allowed.")}
        code, message = messages.get(exc.status_code, ("HTTP_ERROR", "Request could not be completed."))
        return error_response(exc.status_code, code, message, headers=exc.headers)

    @app.exception_handler(sqlite3.OperationalError)
    async def storage_error(_: Request, exc: sqlite3.OperationalError):
        if (getattr(exc, "sqlite_errorcode", 0) & 0xff) in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
            logger.warning("Database busy/locked; returning 503")
            return error_response(503, "DATABASE_BUSY", "Storage is temporarily busy. Retry later.", headers={"Retry-After": "1"})
        logger.exception("Database operation failed")
        return error_response(500, "INTERNAL_ERROR", "An unexpected error occurred.")

    @app.exception_handler(Exception)
    async def unexpected_error(_: Request, exc: Exception):
        logger.exception("Unexpected error")
        return error_response(500, "INTERNAL_ERROR", "An unexpected error occurred.")
