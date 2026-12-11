"""Security controls: API key authentication, rate limiting, body size limits, and security headers."""
from collections import defaultdict, deque
import hmac
import logging
from threading import Lock
import time
from uuid import uuid4
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from app.core.errors import ApiError, error_response

access_logger = logging.getLogger("attendance.access")
error_logger = logging.getLogger("attendance.error")
security_logger = logging.getLogger("attendance.security")


class SlidingWindowRateLimiter:
    """Thread-safe per-client sliding-window rate limiter (60-second window)."""

    def __init__(self, max_requests: int, window_seconds: float = 60.0) -> None:
        self.max_requests = max_requests
        self.window_seconds = window_seconds
        self._hits: dict[str, deque[float]] = defaultdict(deque)
        self._lock = Lock()
        self._last_prune = time.monotonic()

    def allow(self, key: str) -> tuple[bool, int]:
        """Return (allowed, retry_after_seconds)."""
        if self.max_requests <= 0:
            return True, 0
        now = time.monotonic()
        cutoff = now - self.window_seconds
        with self._lock:
            if now - self._last_prune > self.window_seconds:
                self._prune(cutoff)
                self._last_prune = now
            bucket = self._hits[key]
            while bucket and bucket[0] <= cutoff:
                bucket.popleft()
            if len(bucket) >= self.max_requests:
                retry_after = max(1, int(self.window_seconds - (now - bucket[0])) + 1)
                return False, retry_after
            bucket.append(now)
            return True, 0

    def _prune(self, cutoff: float) -> None:
        stale = [k for k, q in self._hits.items() if not q or q[-1] <= cutoff]
        for k in stale:
            del self._hits[k]


def verify_api_key(request: Request) -> None:
    """Enforce X-API-Key authentication when ATTENDANCE_API_KEY is configured."""
    expected: str | None = request.app.state.settings.api_key
    if not expected:
        return
    provided = request.headers.get("X-API-Key", "")
    if not provided or not hmac.compare_digest(provided, expected):
        raise ApiError(401, "UNAUTHORIZED", "Missing or invalid API key.")


def _client_ip(request: Request) -> str:
    if request.client and request.client.host:
        return request.client.host
    return "unknown"


def register_security_middleware(app: FastAPI, rate_limiter: SlidingWindowRateLimiter, max_body_bytes: int) -> None:
    """Register request ID, body-size guard, rate limiting, security headers, and structured file logging."""

    @app.middleware("http")
    async def security_middleware(request: Request, call_next):
        started = time.perf_counter()
        request_id = request.headers.get("X-Request-ID") or uuid4().hex
        ip = _client_ip(request)
        method = request.method
        path = request.url.path

        def finish(resp, security_event: str | None = None):
            duration_ms = (time.perf_counter() - started) * 1000.0
            status = resp.status_code
            access_logger.info(
                "request_id=%s ip=%s method=%s path=%s status=%d duration_ms=%.2f",
                request_id, ip, method, path, status, duration_ms,
            )
            if security_event is not None:
                security_logger.warning(
                    "event=%s request_id=%s ip=%s host=%s method=%s path=%s status=%d",
                    security_event, request_id, ip, request.headers.get("host", "-"), method, path, status,
                )
            elif status == 401:
                security_logger.warning(
                    "event=unauthorized_api_key request_id=%s ip=%s method=%s path=%s status=401",
                    request_id, ip, method, path,
                )
            elif status == 400:
                security_logger.warning(
                    "event=untrusted_host_or_bad_request request_id=%s ip=%s host=%s method=%s path=%s status=400",
                    request_id, ip, request.headers.get("host", "-"), method, path,
                )
            elif status >= 500:
                error_logger.error(
                    "request_id=%s ip=%s method=%s path=%s status=%d duration_ms=%.2f",
                    request_id, ip, method, path, status, duration_ms,
                )
            return _attach_headers(resp, request_id, path)

        content_length = request.headers.get("content-length")
        if content_length is not None:
            try:
                if int(content_length) > max_body_bytes:
                    return finish(
                        error_response(413, "PAYLOAD_TOO_LARGE", "Request body exceeds maximum allowed size."),
                        security_event="payload_too_large",
                    )
            except ValueError:
                return finish(
                    error_response(400, "INVALID_CONTENT_LENGTH", "Invalid Content-Length header."),
                    security_event="invalid_content_length",
                )

        if method in {"POST", "PUT", "PATCH"}:
            body = await request.body()
            if len(body) > max_body_bytes:
                return finish(
                    error_response(413, "PAYLOAD_TOO_LARGE", "Request body exceeds maximum allowed size."),
                    security_event="payload_too_large",
                )

        if path != "/api/v1/health":
            allowed, retry_after = rate_limiter.allow(ip)
            if not allowed:
                return finish(
                    error_response(
                        429,
                        "RATE_LIMIT_EXCEEDED",
                        "Too many requests. Please retry later.",
                        headers={"Retry-After": str(retry_after)},
                    ),
                    security_event="rate_limit_exceeded",
                )

        response = await call_next(request)
        return finish(response)


def _attach_headers(response: JSONResponse | object, request_id: str, path: str):
    response.headers["X-Request-ID"] = request_id
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "no-referrer"
    if path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store"
    return response
