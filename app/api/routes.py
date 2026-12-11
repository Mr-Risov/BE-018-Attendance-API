"""HTTP adapter: validation, authentication, status codes, and OpenAPI documentation."""
from datetime import date
from typing import Any
from fastapi import APIRouter, Depends, Request
from app.core.security import verify_api_key
from app.schemas import AttendanceRecord, CheckInRequest, EmployeeId, ErrorResponse, HealthResponse

router = APIRouter(prefix="/api/v1")
common_errors = {
    401: {"model": ErrorResponse},
    422: {"model": ErrorResponse},
    429: {"model": ErrorResponse},
    500: {"model": ErrorResponse},
    503: {"model": ErrorResponse},
}


@router.get(
    "/health",
    response_model=HealthResponse,
    tags=["Health"],
    summary="Service & database health check",
    description="Verifies that the API process is running and SQLite storage is reachable. Publicly accessible without an API key.",
    responses={500: common_errors[500], 503: common_errors[503]},
)
def health(request: Request) -> dict[str, str]:
    request.app.state.repository.ping()
    return {"status": "ok"}


@router.post(
    "/attendance/check-in",
    status_code=201,
    response_model=AttendanceRecord,
    tags=["Attendance"],
    summary="Record daily employee check-in",
    description=(
        "Creates a single check-in record for the employee on the current server-derived calendar day "
        "(`Asia/Kolkata`). Duplicate check-ins on the same day return `409 DUPLICATE_CHECK_IN`."
    ),
    dependencies=[Depends(verify_api_key)],
    responses={**common_errors, 409: {"model": ErrorResponse, "description": "Already checked in today"}},
)
def check_in(payload: CheckInRequest, request: Request) -> dict[str, Any]:
    return request.app.state.service.check_in(payload.employee_id)


@router.get(
    "/attendance/records/{employee_id}",
    response_model=AttendanceRecord,
    tags=["Attendance"],
    summary="Get employee attendance record by date",
    description="Looks up an existing check-in record for `employee_id` on the specified `date` (`YYYY-MM-DD`).",
    dependencies=[Depends(verify_api_key)],
    responses={**common_errors, 404: {"model": ErrorResponse}},
)
def get_attendance(employee_id: EmployeeId, date: date, request: Request) -> dict[str, Any]:
    return request.app.state.service.get_record(employee_id, date)
