"""
Admin reports and analytics endpoints (admin role required)
"""

from typing import Annotated, Optional
from fastapi import APIRouter, Depends, Query, Response, status

from app.dependencies.auth import get_current_admin
from app.dependencies.services import get_report_service
from app.schemas.auth import User
from app.schemas.report import ReportOptions, ReportResponse, ReportType
from app.services.report_service import ReportService
from app.utils.ph_time import today_in_ph

router = APIRouter(
    prefix="/admin/reports",
    tags=["Admin/Reports"],
    responses={
        401: {"description": "Not authenticated"},
        403: {"description": "Admin access required or account suspended"},
    },
)

MONTH_PATTERN = r"^\d{4}-(0[1-9]|1[0-2])$"
DEFAULT_PERIOD_MONTHS = 6


def _default_period() -> tuple[str, str]:
    """The last six months, ending with the current Philippine month"""
    today = today_in_ph()
    total = today.year * 12 + today.month - 1 - (DEFAULT_PERIOD_MONTHS - 1)
    return f"{total // 12}-{total % 12 + 1:02d}", today.strftime("%Y-%m")


class ReportFilters:
    """Shared query parameters for generating and exporting a report"""

    def __init__(
        self,
        from_month: Annotated[Optional[str], Query(pattern=MONTH_PATTERN)] = None,
        to_month: Annotated[Optional[str], Query(pattern=MONTH_PATTERN)] = None,
        location: Annotated[Optional[str], Query(max_length=200)] = None,
    ):
        default_from, default_to = _default_period()
        self.from_month = from_month or default_from
        self.to_month = to_month or default_to
        self.location = location


@router.get("/options", response_model=ReportOptions, status_code=status.HTTP_200_OK)
def get_report_options(
    _admin: Annotated[User, Depends(get_current_admin)],
    service: Annotated[ReportService, Depends(get_report_service)],
):
    """Available reports and the barangays/cities households are in"""
    return service.get_options()


@router.get(
    "/{report_type}",
    response_model=ReportResponse,
    status_code=status.HTTP_200_OK,
    responses={400: {"description": "Invalid or too long period"}},
)
def generate_report(
    report_type: ReportType,
    filters: Annotated[ReportFilters, Depends()],
    _admin: Annotated[User, Depends(get_current_admin)],
    service: Annotated[ReportService, Depends(get_report_service)],
):
    """Generate a report for the selected period and location"""
    return service.build(report_type, filters.from_month, filters.to_month, filters.location)


@router.get(
    "/{report_type}/export",
    status_code=status.HTTP_200_OK,
    response_class=Response,
    responses={
        200: {"content": {"text/csv": {}}, "description": "The report as CSV"},
        400: {"description": "Invalid or too long period"},
    },
)
def export_report(
    report_type: ReportType,
    filters: Annotated[ReportFilters, Depends()],
    _admin: Annotated[User, Depends(get_current_admin)],
    service: Annotated[ReportService, Depends(get_report_service)],
):
    """Download a report as CSV with the same headers and values shown on screen"""
    report = service.build(report_type, filters.from_month, filters.to_month, filters.location)
    # The byte-order mark lets Excel read names like "Parañaque" correctly
    return Response(
        content="﻿" + service.to_csv(report),
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="{service.export_filename(report)}"'
        },
    )
