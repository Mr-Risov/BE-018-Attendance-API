"""Security controls: API key authentication, rate limiting, body size limits, and security headers."""
from collections import defaultdict, deque
import hmac
from threading import Lock
import time
from uuid import uuid4
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from app.core.errors import ApiError, error_response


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
    """Register request ID, body-size guard, rate limiting, and security response headers."""

    @app.middleware("http")
    async def security_middleware(request: Request, call_next):
        request_id = request.headers.get("X-Request-ID") or uuid4().hex

        content_length = request.headers.get("content-length")
        if content_length is not None:
            try:
                if int(content_length) > max_body_bytes:
                    return _attach_headers(
                        error_response(413, "PAYLOAD_TOO_LARGE", "Request body exceeds maximum allowed size."),
                        request_id,
                        request.url.path,
                    )
            except ValueError:
                return _attach_headers(
                    error_response(400, "INVALID_CONTENT_LENGTH", "Invalid Content-Length header."),
                    request_id,
                    request.url.path,
                )

        if request.method in {"POST", "PUT", "PATCH"}:
            body = await request.body()
            if len(body) > max_body_bytes:
                return _attach_headers(
                    error_response(413, "PAYLOAD_TOO_LARGE", "Request body exceeds maximum allowed size."),
                    request_id,
                    request.url.path,
                )

        if request.url.path != "/api/v1/health":
            allowed, retry_after = rate_limiter.allow(_client_ip(request))
            if not allowed:
                return _attach_headers(
                    error_response(
                        429,
                        "RATE_LIMIT_EXCEEDED",
                        "Too many requests. Please retry later.",
                        headers={"Retry-After": str(retry_after)},
                    ),
                    request_id,
                    request.url.path,
                )

        response = await call_next(request)
        return _attach_headers(response, request_id, request.url.path)


def _attach_headers(response: JSONResponse | object, request_id: str, path: str):
    response.headers["X-Request-ID"] = request_id
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "no-referrer"
    if path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store"
    return response
