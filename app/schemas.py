"""Public API schemas. Employee IDs are synthetic and case-sensitive."""
from datetime import date, datetime
from typing import Annotated
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

EmployeeId = Annotated[str, StringConstraints(strict=True, min_length=3, max_length=32, pattern=r"^[A-Z0-9][A-Z0-9_-]{2,31}$")]


class CheckInRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    employee_id: EmployeeId = Field(examples=["EMP-001"])


class AttendanceRecord(BaseModel):
    id: int
    employee_id: EmployeeId
    attendance_date: date
    checked_in_at: datetime


class ErrorDetail(BaseModel):
    field: str
    type: str


class ErrorInfo(BaseModel):
    code: str
    message: str
    details: list[ErrorDetail] | None = None


class ErrorResponse(BaseModel):
    error: ErrorInfo


class HealthResponse(BaseModel):
    status: str
