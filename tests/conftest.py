from datetime import datetime, timezone
import pytest
from fastapi.testclient import TestClient
from app.core.config import Settings
from app.main import create_app


@pytest.fixture
def clock():
    return [datetime(2026, 12, 11, 3, 0, tzinfo=timezone.utc)]


@pytest.fixture
def client(tmp_path, clock):
    app = create_app(Settings(database_path=tmp_path / "attendance.db", timezone="Asia/Kolkata", log_dir=tmp_path / "logs"), lambda: clock[0])
    with TestClient(app) as client:
        yield client
