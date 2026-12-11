from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from threading import Barrier
import sqlite3
import pytest
from fastapi.testclient import TestClient
from app.core.config import Settings
from app.main import create_app

POST = "/api/v1/attendance/check-in"
GET = "/api/v1/attendance/records/EMP-001"


def test_health(client):
    assert client.get("/api/v1/health").json() == {"status": "ok"}


def test_success(client):
    r = client.post(POST, json={"employee_id": "EMP-001"})
    assert r.status_code == 201
    assert r.json() == {"id": 1, "employee_id": "EMP-001", "attendance_date": "2026-12-11", "checked_in_at": "2026-12-11T03:00:00Z"}
    assert client.get(GET, params={"date": "2026-12-11"}).json() == r.json()


def test_duplicate_preserves_original(client):
    first = client.post(POST, json={"employee_id": "EMP-001"}).json()
    for _ in range(3):
        r = client.post(POST, json={"employee_id": "EMP-001"})
        assert r.status_code == 409
        assert r.json()["error"]["code"] == "DUPLICATE_CHECK_IN"
    assert client.get(GET, params={"date": first["attendance_date"]}).json() == first


def test_different_employees(client):
    for employee in ["EMP-001", "EMP-002"]:
        assert client.post(POST, json={"employee_id": employee}).status_code == 201


@pytest.mark.parametrize("body", [{}, {"employee_id": None}, {"employee_id": 123}, {"employee_id": "AB"}, {"employee_id": "A"*33}, {"employee_id": "emp-001"}, {"employee_id": " EMP-001"}, {"employee_id": "EMP-001\n"}, {"employee_id": "EMP-001", "attendance_date": "2026-12-10"}, {"employee_id": "X'; DROP TABLE attendance;--"}, []])
def test_invalid_payload(client, body):
    r = client.post(POST, json=body)
    assert r.status_code == 422
    assert r.json()["error"]["code"] == "VALIDATION_ERROR"
    assert client.get(GET, params={"date": "2026-12-11"}).status_code == 404


def test_malformed_json(client):
    r = client.post(POST, content="{", headers={"Content-Type": "application/json"})
    assert r.status_code == 422
    assert r.json()["error"]["code"] == "VALIDATION_ERROR"


@pytest.mark.parametrize("employee_id", ["ABC", "A"*32])
def test_valid_id_boundaries(client, employee_id):
    assert client.post(POST, json={"employee_id": employee_id}).status_code == 201


def test_midnight_boundary(client, clock):
    clock[0] = datetime(2026, 12, 11, 18, 29, 59, tzinfo=timezone.utc)
    first = client.post(POST, json={"employee_id": "EMP-001"})
    assert first.json()["attendance_date"] == "2026-12-11"
    clock[0] = datetime(2026, 12, 11, 18, 30, tzinfo=timezone.utc)
    second = client.post(POST, json={"employee_id": "EMP-001"})
    assert second.status_code == 201
    assert second.json()["attendance_date"] == "2026-12-12"
    assert client.post(POST, json={"employee_id": "EMP-001"}).status_code == 409


def test_persistence_across_restart(tmp_path, clock):
    settings = Settings(database_path=tmp_path / "persist.db")
    with TestClient(create_app(settings, lambda: clock[0])) as c:
        original = c.post(POST, json={"employee_id": "EMP-001"}).json()
    with TestClient(create_app(settings, lambda: clock[0])) as c:
        assert c.post(POST, json={"employee_id": "EMP-001"}).status_code == 409
        assert c.get(GET, params={"date": "2026-12-11"}).json() == original


def test_concurrent_duplicate_requests(client):
    count = 8
    barrier = Barrier(count)
    def send(_):
        barrier.wait(timeout=10)
        return client.post(POST, json={"employee_id": "EMP-001"}).status_code
    with ThreadPoolExecutor(max_workers=count) as pool:
        results = list(pool.map(send, range(count)))
    assert sorted(results) == [201] + [409] * (count - 1)
    with sqlite3.connect(client.app.state.repository.path) as conn:
        assert conn.execute("SELECT COUNT(*) FROM attendance").fetchone()[0] == 1


@pytest.mark.parametrize("params", [{}, {"date": "not-a-date"}, {"date": "2026-02-30"}])
def test_bad_date(client, params):
    assert client.get(GET, params=params).status_code == 422


def test_missing_record(client):
    r = client.get(GET, params={"date": "2026-12-11"})
    assert r.status_code == 404
    assert r.json()["error"]["code"] == "ATTENDANCE_NOT_FOUND"


def test_http_errors(client):
    assert client.get("/not-real").json()["error"]["code"] == "NOT_FOUND"
    assert client.get(POST).status_code == 405


def test_openapi(client):
    doc = client.get("/openapi.json").json()
    assert "409" in doc["paths"][POST]["post"]["responses"]


def test_busy_database(tmp_path):
    settings = Settings(database_path=tmp_path / "busy.db", db_timeout_seconds=0.01)
    with TestClient(create_app(settings)) as busy_client:
        with sqlite3.connect(busy_client.app.state.repository.path) as conn:
            conn.execute("BEGIN IMMEDIATE")
            r = busy_client.post(POST, json={"employee_id": "EMP-001"})
            assert r.status_code == 503
            assert r.json()["error"]["code"] == "DATABASE_BUSY"
            assert r.headers["Retry-After"] == "1"
            conn.rollback()
        assert busy_client.post(POST, json={"employee_id": "EMP-001"}).status_code == 201
