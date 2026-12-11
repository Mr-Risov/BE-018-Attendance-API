"""SQLite repository; atomic inserts are the authority for uniqueness."""
from contextlib import contextmanager
from pathlib import Path
import sqlite3
from typing import Any, Iterator

SCHEMA = """
CREATE TABLE IF NOT EXISTS attendance (
    id INTEGER PRIMARY KEY,
    employee_id TEXT NOT NULL,
    attendance_date TEXT NOT NULL,
    checked_in_at TEXT NOT NULL,
    UNIQUE (employee_id, attendance_date)
);
"""


class DuplicateCheckIn(Exception):
    pass


class AttendanceRepository:
    def __init__(self, path: Path, timeout_seconds: float = 1.5) -> None:
        self.path = path
        self.timeout_seconds = timeout_seconds

    @contextmanager
    def connection(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.path, timeout=self.timeout_seconds)
        conn.row_factory = sqlite3.Row
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    def initialize(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connection() as conn:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=NORMAL")
            conn.execute("PRAGMA foreign_keys=ON")
            conn.execute(SCHEMA)

    def insert(self, employee_id: str, attendance_date: str, checked_in_at: str) -> dict[str, Any]:
        with self.connection() as conn:
            # A single statement, not a race-prone SELECT followed by INSERT.
            row = conn.execute(
                """INSERT INTO attendance (employee_id, attendance_date, checked_in_at)
                   VALUES (?, ?, ?) ON CONFLICT(employee_id, attendance_date) DO NOTHING
                   RETURNING id, employee_id, attendance_date, checked_in_at""",
                (employee_id, attendance_date, checked_in_at),
            ).fetchone()
            if row is None:
                raise DuplicateCheckIn
            return dict(row)

    def find(self, employee_id: str, attendance_date: str) -> dict[str, Any] | None:
        with self.connection() as conn:
            row = conn.execute(
                "SELECT id, employee_id, attendance_date, checked_in_at FROM attendance WHERE employee_id = ? AND attendance_date = ?",
                (employee_id, attendance_date),
            ).fetchone()
            return dict(row) if row else None

    def ping(self) -> None:
        with self.connection() as conn:
            conn.execute("SELECT 1 FROM attendance LIMIT 1").fetchone()
