"""
Admin report schemas
"""

from datetime import datetime
from typing import Dict, List, Literal, Optional, Union
from pydantic import BaseModel

ReportType = Literal["energy", "users", "appliances", "savings", "subscriptions", "subscription_income"]
ColumnKind = Literal["month", "text", "integer", "number", "currency", "percent"]
ReportValue = Union[str, int, float]


class ReportColumn(BaseModel):
    """One column of a report; the label is also the CSV header"""

    key: str
    label: str
    kind: ColumnKind


class ReportResponse(BaseModel):
    """A generated report: the same columns, rows and totals are shown and exported"""

    type: ReportType
    title: str
    description: str
    from_month: Optional[str] = None
    to_month: Optional[str] = None
    location: Optional[str] = None
    generated_at: datetime
    columns: List[ReportColumn]
    rows: List[Dict[str, ReportValue]]
    totals: Dict[str, ReportValue]


class ReportTypeInfo(BaseModel):
    """A report admins can generate"""

    type: ReportType
    title: str
    description: str
    uses_period: bool


class ReportOptions(BaseModel):
    """What the report filters can be set to"""

    reports: List[ReportTypeInfo]
    locations: List[str]
    max_months: int
