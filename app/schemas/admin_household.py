"""
Admin household data maintenance schemas
"""

from datetime import datetime
from typing import List, Optional
from pydantic import BaseModel, Field
from app.schemas.admin_user import AdminUserResponse
from app.schemas.energy import ApplianceResponse


class MonthlyEnergyRecord(BaseModel):
    """One month of a household's bill history"""

    month: str
    kwh: float
    cost_php: float
    rate_php_kwh: Optional[float] = None
    created_at: Optional[datetime] = None
    source_bill_id: Optional[str] = None
    is_bill_linked: bool = False


class AdminHouseholdResponse(BaseModel):
    """A household's account, appliances and bill history as seen by admins"""

    user: AdminUserResponse
    electricity_rate_php_kwh: float
    appliances: List[ApplianceResponse]
    monthly_energy: List[MonthlyEnergyRecord]


class AdminMonthlyEnergyUpdate(BaseModel):
    """Admin correction to an existing month; the household and month can't change"""

    kwh: float = Field(..., gt=0, le=100000, allow_inf_nan=False)
    cost_php: Optional[float] = Field(
        default=None,
        ge=0,
        le=10000000,
        allow_inf_nan=False,
        description="Bill amount in PHP; recalculated from the month's rate if omitted",
    )
