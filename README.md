# Attendance API — BE-018

Production-hardened attendance service built for Northstar Demo Office (synthetic identifiers; no external employee registry required).

## Live Deployment

- **Base URL (Swagger UI)**: <https://be-018-attendance-api.onrender.com/>
- **Interactive Docs**: <https://be-018-attendance-api.onrender.com/docs>
- **Health Check / Uptime Ping**: <https://be-018-attendance-api.onrender.com/api/v1/health>

## Goal

Accept one check-in per employee per calendar day. A duplicate returns `409 Conflict` without changing the original record. The server determines the day in `Asia/Kolkata`; timestamps are stored in UTC. An atomic SQLite unique constraint protects against concurrent duplicate requests.

## Quick start

Requirements: Python 3.11+ (tested on 3.13.5), SQLite 3.35+ (Python's bundled SQLite supports `RETURNING` on typical current installations), and a terminal. On Windows, use PowerShell; on Linux/macOS/Termux, use a shell.

```bash
python -m venv .venv
# Linux/macOS/Termux:
source .venv/bin/activate
# Windows PowerShell (instead): .venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Open <http://127.0.0.1:8000/docs> for interactive testing. No external account is required. The database is created automatically at `data/attendance.db`.

Optional settings (defaults shown in `.env.example`):

```bash
export ATTENDANCE_ENV=development
export ATTENDANCE_DB_PATH=data/attendance.db
export ATTENDANCE_TIMEZONE=Asia/Kolkata
# Required when ATTENDANCE_ENV=production:
# export ATTENDANCE_API_KEY=replace-with-strong-random-key
export ATTENDANCE_ALLOWED_HOSTS=localhost,127.0.0.1
```

On PowerShell use `$env:ATTENDANCE_DB_PATH = 'data/attendance.db'` and `$env:ATTENDANCE_TIMEZONE = 'Asia/Kolkata'`. The application reads environment variables directly; it does not automatically load `.env`. Restart after changing configuration. Keep timezone stable for a given database to preserve the meaning of historical days.

## API contract

| Method | Route | Success | Main errors |
|---|---|---|---|
| POST | `/api/v1/attendance/check-in` | 201 | 400 host, 401 auth, 409 duplicate, 413 size, 422 invalid, 429 rate limit, 503 busy |
| GET | `/api/v1/attendance/records/{employee_id}?date=YYYY-MM-DD` | 200 | 400 host, 401 auth, 404 missing, 422 invalid, 429 rate limit, 503 busy |
| GET | `/api/v1/health` | 200 | 400 host, 500 storage failure, 503 busy (public probe) |
| GET | `/docs` | 200 | Interactive OpenAPI docs (disabled by default in production) |

Employee ID: string of 3–32 characters, starts with uppercase A–Z or a digit; remaining characters may also include hyphen/underscore. Case-sensitive, no whitespace. Any syntactically valid synthetic ID is accepted. Extra JSON fields are rejected. When `ATTENDANCE_API_KEY` is configured (mandatory when `ATTENDANCE_ENV=production`), attendance endpoints require `X-API-Key`.

```bash
curl -i -X POST http://127.0.0.1:8000/api/v1/attendance/check-in \
  -H 'Content-Type: application/json' \
  -d '{"employee_id":"EMP-001"}'
```

Send the same command again on the same local day to see `409`. Send `EMP-002` for a new employee or a new synthetic ID if you already ran the demo today.

```json
{"error":{"code":"DUPLICATE_CHECK_IN","message":"Employee has already checked in for this attendance date."}}
```

Retrieve the first record using its returned `attendance_date` (example date below):

```bash
curl -i 'http://127.0.0.1:8000/api/v1/attendance/records/EMP-001?date=2026-12-11'
curl -i http://127.0.0.1:8000/api/v1/health
```

Invalid input returns 422 with `error.code=VALIDATION_ERROR`, a message and safe field/type details. Missing records return 404, unsupported methods return 405, temporary database locks return 503 with `Retry-After: 1`, and unexpected failures return a generic 500. The API does not return raw SQL errors or submitted invalid values.

## Run tests

```bash
python -m pip install -r requirements-dev.txt
python -m pytest -q
```

The tests use temporary databases, an injected clock and fictional IDs. They never modify the normal application database. Tests are configured for GitHub Actions on push and pull requests.

## Structure

```text
be-018-attendance/
├── app/
│   ├── main.py                  # Application, middleware, and startup lifecycle
│   ├── schemas.py               # Request/response schemas
│   ├── api/routes.py            # HTTP contract and API key guard
│   ├── core/config.py           # Fail-fast environment settings
│   ├── core/errors.py           # Error handlers
│   ├── core/security.py         # Auth, rate limiting, body limit, security headers
│   ├── services/attendance.py   # Business rules
│   └── repositories/attendance.py # SQLite persistence
├── tests/                       # Functional, concurrency, and security tests
├── docs/                        # Implementation notes, examples, OpenAPI
├── .github/workflows/tests.yml  # Continuous integration
├── Dockerfile                   # Non-root production container
├── .dockerignore
├── .env.example
├── .gitignore
├── requirements.txt
├── requirements-dev.txt
└── pyproject.toml
```

## Design and security

- SQLite unique key `(employee_id, attendance_date)` is the final authority, not a preliminary lookup.
- The single INSERT uses parameter binding and conflict handling; successful writes are committed before the response is returned.
- WAL mode, `PRAGMA synchronous=NORMAL`, and a configurable busy timeout (`1.5s` default) support concurrent requests.
- Security controls include constant-time `X-API-Key` auth (fail-closed in `production`), `TrustedHostMiddleware` domain protection (`ATTENDANCE_ALLOWED_HOSTS`), sliding-window rate limiting (`429`), 16 KB body size limit (`413`), security headers, `X-Request-ID` tracing, and auto-disabled `/docs` in `production`.
- No secrets are committed to Git; local databases, `.env` files, and caches are ignored by `.gitignore`.
