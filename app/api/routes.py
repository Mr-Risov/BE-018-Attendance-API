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
    dependencies=[Depends(verify_api_key)],
    responses={**common_errors, 409: {"model": ErrorResponse, "description": "Already checked in today"}},
)
def check_in(payload: CheckInRequest, request: Request) -> dict[str, Any]:
    return request.app.state.service.check_in(payload.employee_id)


@router.get(
    "/attendance/records/{employee_id}",
    response_model=AttendanceRecord,
    tags=["Attendance"],
    dependencies=[Depends(verify_api_key)],
    responses={**common_errors, 404: {"model": ErrorResponse}},
)
def get_attendance(employee_id: EmployeeId, date: date, request: Request) -> dict[str, Any]:
    return request.app.state.service.get_record(employee_id, date)
