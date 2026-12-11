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
    settings = Settings(database_path=tmp_path / "host.db", allowed_hosts=("api.example.com", "*.example.com"))
    with TestClient(create_app(settings)) as host_client:
        assert host_client.get("/api/v1/health", headers={"Host": "evil.attacker.com"}).status_code == 400
        assert host_client.get("/api/v1/health", headers={"Host": "api.example.com"}).status_code == 200
        assert host_client.get("/api/v1/health", headers={"Host": "sub.example.com"}).status_code == 200
