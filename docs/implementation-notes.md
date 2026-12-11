# BE-018 — Implementation notes

## Scenario and scope
Northstar Demo Office is a simulated attendance service. It accepts synthetic identifiers such as `EMP-001` and prevents duplicate daily check-ins. An employee may check in on a new day or another employee may check in on the same day. There is no external employee registry integration.

## Three-day execution plan
| Day | Expected work | Evidence in this package |
|---|---|---|
| 1 | Define service contract, data schema, success/error cases | README, schemas, routes, OpenAPI |
| 2 | Implement core operation, validation, persistence and automated tests | Layered app, SQLite repository, pytest suite |
| 3 | Run success/invalid/boundary cases, document setup, remove secrets | Test results, smoke evidence, documentation, .gitignore |

The package was built and tested in one session; the above maps completed work to the assignment's three-day plan, not a claim of work performed on three separate days.

## Data model
| Field | SQLite type | Constraint |
|---|---|---|
| id | INTEGER | Primary key |
| employee_id | TEXT | Required, validated by Pydantic |
| attendance_date | TEXT | Required, server-derived local ISO date |
| checked_in_at | TEXT | Required, UTC ISO timestamp |

Unique constraint: `(employee_id, attendance_date)`. If two requests compete, SQLite can commit only one row for the same key. The losing insert returns no row and the service maps that to HTTP 409. No initial SELECT is used to decide whether to insert. GET uses a parameterized SELECT. The returned record is validated by the response model.

## Acceptance traceability
| Requirement | Implementation | Verification |
|---|---|---|
| Valid request documented result | POST + response model | test_success |
| Invalid request controlled error | strict schema + error handlers | test_invalid_payload, test_malformed_json |
| Reject duplicate daily check-ins | SQL UNIQUE + ON CONFLICT | test_duplicate_preserves_original |
| Repeated requests behave as documented | original unchanged | duplicate and concurrency tests |
| Persistence | file-backed SQLite | test_persistence_across_restart |
| Boundary cases | length, calendar rollover | test_valid_id_boundaries, test_midnight_boundary |
| No secrets | environment configuration, ignored local data | manual source review; no credentials required |

## Error model and security controls
All application errors use an error object with a stable code and human-readable message. Validation errors include field/type details only. Query parameters are bound, not concatenated into SQL. A strict ID pattern limits input; `extra="forbid"` prevents clients from overriding timestamps.

Production hardening in `app/core/security.py`, `app/core/config.py`, and `app/main.py` includes:
- Constant-time `X-API-Key` authentication (`hmac.compare_digest`), enforced fail-closed when `ATTENDANCE_ENV=production`.
- `TrustedHostMiddleware` domain protection via `ATTENDANCE_ALLOWED_HOSTS`.
- Per-IP sliding-window rate limiting (`429 RATE_LIMIT_EXCEEDED` with `Retry-After`).
- Request body size guard (`413 PAYLOAD_TOO_LARGE`, 16 KB default).
- Security response headers (`X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`, `Cache-Control: no-store`), `X-Request-ID` tracing, and `/docs` auto-disabled in `production`.
- Non-root `Dockerfile` with `HEALTHCHECK`.

## Verification
The test suite (`tests/test_attendance.py` and `tests/test_security_and_production.py`) passes **38 / 38** tests in **0.95s** on Python 3.12.3, covering 8-thread concurrent check-ins, midnight rollover at 18:30 UTC for `Asia/Kolkata`, temporary database lock handling (`503`), restart persistence, `X-API-Key` auth (`401`), rate limiting (`429`), body size limits (`413`), and `TrustedHostMiddleware` domain protection (`400`).

## Explain in an evaluation
1. Why SQLite? Lightweight, zero-dependency persistence with WAL mode and database-enforced uniqueness for single-node deployments.
2. Why a composite unique key? The same employee can check in on different dates; many employees can check in on one date.
3. Why not just SELECT first? Concurrent requests might both see no existing row. The unique index makes the insert atomic.
4. Why HTTP 409? The request is valid but conflicts with existing state; 422 is reserved for invalid input.
5. Why UTC and a separate local date? UTC is an unambiguous event timestamp; the business day follows the configured timezone.
6. How is persistence verified? The test creates a fresh application instance with the same database and confirms the old record and duplicate rejection.
7. What would multi-node enterprise scale add? OAuth2/JWT RBAC with an employee registry, Redis-backed distributed rate limiting, PostgreSQL, external TLS termination, and automated DB backups.
