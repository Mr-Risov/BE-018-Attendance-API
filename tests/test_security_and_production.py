import sqlite3
from datetime import datetime, timezone
import pytest
from fastapi.testclient import TestClient
from app.core.config import Settings
from app.main import create_app

POST = "/api/v1/attendance/check-in"
GET = "/api/v1/attendance/records/EMP-001"


@pytest.mark.parametrize("bad_id", ["ab", "emp-001", "A" * 33, "-EMP001"])
def test_get_invalid_employee_id(client, bad_id):
    r = client.get(f"/api/v1/attendance/records/{bad_id}", params={"date": "2026-12-11"})
    assert r.status_code == 422
    assert r.json()["error"]["code"] == "VALIDATION_ERROR"


def test_security_headers_and_request_id(client):
    r = client.get("/api/v1/health", headers={"X-Request-ID": "req-123"})
    assert r.status_code == 200
    assert r.headers["X-Request-ID"] == "req-123"
    assert r.headers["X-Content-Type-Options"] == "nosniff"
    assert r.headers["X-Frame-Options"] == "DENY"
    assert r.headers["Referrer-Policy"] == "no-referrer"
    assert r.headers["Cache-Control"] == "no-store"

    r2 = client.get("/api/v1/health")
    assert len(r2.headers["X-Request-ID"]) == 32


def test_production_requires_api_key(tmp_path):
    with pytest.raises(ValueError, match="ATTENDANCE_API_KEY"):
        Settings(database_path=tmp_path / "prod.db", env="production", api_key=None)


def test_api_key_authentication_and_docs_disabled_in_production(tmp_path):
    settings = Settings(
        database_path=tmp_path / "prod.db",
        env="production",
        api_key="super-secret-key",
    )
    fixed_clock = lambda: datetime(2026, 12, 11, 3, 0, tzinfo=timezone.utc)
    with TestClient(create_app(settings, fixed_clock)) as prod_client:
        # Health remains public for probes
        assert prod_client.get("/api/v1/health").status_code == 200
        # Root returns service info JSON when docs are disabled
        root_resp = prod_client.get("/")
        assert root_resp.status_code == 200
        assert root_resp.json()["health"] == "/api/v1/health"
        # Docs are disabled in production by default
        assert prod_client.get("/docs").status_code == 404
        assert prod_client.get("/openapi.json").status_code == 404

        # Missing or wrong key -> 401
        r_missing = prod_client.post(POST, json={"employee_id": "EMP-001"})
        assert r_missing.status_code == 401
        assert r_missing.json()["error"]["code"] == "UNAUTHORIZED"

        r_wrong = prod_client.post(POST, json={"employee_id": "EMP-001"}, headers={"X-API-Key": "wrong"})
        assert r_wrong.status_code == 401

        assert prod_client.get(GET, params={"date": "2026-12-11"}).status_code == 401

        # Valid key -> 201 / 200
        headers = {"X-API-Key": "super-secret-key"}
        assert prod_client.post(POST, json={"employee_id": "EMP-001"}, headers=headers).status_code == 201
        assert prod_client.get(GET, params={"date": "2026-12-11"}, headers=headers).status_code == 200


def test_rate_limiting(tmp_path):
    settings = Settings(database_path=tmp_path / "rl.db", rate_limit_per_minute=2)
    with TestClient(create_app(settings)) as rl_client:
        assert rl_client.get(GET, params={"date": "2026-12-11"}).status_code == 404
        assert rl_client.get(GET, params={"date": "2026-12-11"}).status_code == 404
        limited = rl_client.get(GET, params={"date": "2026-12-11"})
        assert limited.status_code == 429
        assert limited.json()["error"]["code"] == "RATE_LIMIT_EXCEEDED"
        assert int(limited.headers["Retry-After"]) >= 1
        # Health endpoint is exempt from rate limiting
        assert rl_client.get("/api/v1/health").status_code == 200


def test_payload_too_large(tmp_path):
    settings = Settings(database_path=tmp_path / "size.db", max_body_bytes=64)
    with TestClient(create_app(settings)) as size_client:
        r = size_client.post(POST, json={"employee_id": "EMP-001", "extra": "x" * 100})
        assert r.status_code == 413
        assert r.json()["error"]["code"] == "PAYLOAD_TOO_LARGE"


def test_trusted_host_domain_protection(tmp_path):
    settings = Settings(database_path=tmp_path / "host.db", log_dir=tmp_path / "logs", allowed_hosts=("api.example.com", "*.example.com"))
    with TestClient(create_app(settings)) as host_client:
        assert host_client.get("/api/v1/health", headers={"Host": "evil.attacker.com"}).status_code == 400
        assert host_client.get("/api/v1/health", headers={"Host": "api.example.com"}).status_code == 200
        assert host_client.get("/api/v1/health", headers={"Host": "sub.example.com"}).status_code == 200


def test_documentation_portal_and_secondary_routes(client):
    root = client.get("/")
    assert root.status_code == 200
    assert "Attendance API" in root.text
    assert "/static/docs/app.js" in root.text

    docs = client.get("/docs")
    assert docs.status_code == 200
    assert "BE-018" in docs.text

    assert client.get("/swagger").status_code == 200
    assert client.get("/redoc").status_code == 200
    assert client.get("/static/docs/styles.css").status_code == 200
    assert client.get("/static/docs/app.js").status_code == 200


def test_persistent_log_files(tmp_path):
    log_dir = tmp_path / "logs"
    settings = Settings(
        database_path=tmp_path / "log.db",
        log_dir=log_dir,
        env="production",
        api_key="secret-key",
        rate_limit_per_minute=2,
        db_timeout_seconds=0.01,
        allowed_hosts=("api.example.com",),
    )
    with TestClient(create_app(settings)) as c:
        headers = {"Host": "api.example.com", "X-API-Key": "secret-key"}
        # Normal traffic -> app.log
        assert c.get("/api/v1/health", headers={"Host": "api.example.com"}).status_code == 200
        # Auth attack -> security.log
        assert c.post(POST, json={"employee_id": "EMP-001"}, headers={"Host": "api.example.com", "X-API-Key": "bad"}).status_code == 401
        # Host spoofing attack -> security.log
        assert c.get("/api/v1/health", headers={"Host": "evil.com"}).status_code == 400
        # DB busy error -> error.log
        with sqlite3.connect(c.app.state.repository.path) as conn:
            conn.execute("BEGIN IMMEDIATE")
            assert c.post(POST, json={"employee_id": "EMP-001"}, headers=headers).status_code == 503
            conn.rollback()

    app_log = (log_dir / "app.log").read_text()
    err_log = (log_dir / "error.log").read_text()
    sec_log = (log_dir / "security.log").read_text()

    assert "GET path=/api/v1/health status=200" in app_log
    assert "status=503" in err_log
    assert "event=unauthorized_api_key" in sec_log
    assert "event=untrusted_host_or_bad_request" in sec_log
