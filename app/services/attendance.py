"""Business logic: derive the attendance day from a trusted server clock."""
from datetime import date, datetime, timezone
from typing import Any, Callable
from zoneinfo import ZoneInfo
from app.core.errors import ApiError
from app.repositories.attendance import AttendanceRepository, DuplicateCheckIn


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class AttendanceService:
    def __init__(self, repository: AttendanceRepository, tz: ZoneInfo, clock: Callable[[], datetime] = utc_now) -> None:
        self.repository, self.tz, self.clock = repository, tz, clock

    def check_in(self, employee_id: str) -> dict[str, Any]:
        now = self.clock()
        if now.tzinfo is None or now.utcoffset() is None:
            raise ValueError("Clock must return an aware timestamp")
        day = now.astimezone(self.tz).date().isoformat()
        try:
            return self.repository.insert(employee_id, day, now.astimezone(timezone.utc).isoformat())
        except DuplicateCheckIn as exc:
            raise ApiError(409, "DUPLICATE_CHECK_IN", "Employee has already checked in for this attendance date.") from exc

    def get_record(self, employee_id: str, day: date) -> dict[str, Any]:
        record = self.repository.find(employee_id, day.isoformat())
        if record is None:
            raise ApiError(404, "ATTENDANCE_NOT_FOUND", "No attendance record exists for this employee and date.")
        return record
