"""
Electricity bill endpoints: AI bill reading and the household's saved bills
"""

from typing import Annotated, List
from fastapi import APIRouter, Depends, File, UploadFile, status

from app.dependencies.auth import get_current_user
from app.dependencies.services import get_bill_service
from app.dependencies.system import require_ai_enabled
from app.dependencies.subscription import require_savings_report
from app.schemas.auth import User
from app.schemas.bill import BillCreate, BillExtraction, BillResponse
from app.services.bill_service import MAX_UPLOAD_BYTES, BillService

router = APIRouter(
    prefix="/bills",
    tags=["Bills"],
    responses={401: {"description": "Not authenticated"}},
)


@router.post(
    "/extract",
    response_model=BillExtraction,
    status_code=status.HTTP_200_OK,
    dependencies=[Depends(require_ai_enabled)],
    responses={
        413: {"description": "File larger than 4 MB"},
        415: {"description": "Not a JPG, PNG, WEBP, HEIC or PDF file"},
        422: {"description": "Not an electricity bill, or nothing readable"},
        429: {"description": "Too many scans in the last hour"},
        503: {"description": "Bill reader unavailable or AI features turned off"},
    },
)
async def extract_bill(
    file: Annotated[UploadFile, File(description="Photo or PDF of the bill, up to 4 MB")],
    current_user: Annotated[User, Depends(get_current_user)],
    service: Annotated[BillService, Depends(get_bill_service)],
):
    """Read a bill with AI. The file is processed in memory and never stored."""
    # Read one byte past the limit so oversized files are rejected without loading them fully
    content = await file.read(MAX_UPLOAD_BYTES + 1)
    await file.close()
    return await service.extract(current_user, content)


@router.get("", response_model=List[BillResponse], status_code=status.HTTP_200_OK)
def list_bills(
    current_user: Annotated[User, Depends(get_current_user)],
    service: Annotated[BillService, Depends(get_bill_service)],
):
    """Your saved bills, newest first, each compared with the previous one"""
    return service.list_bills(current_user)


@router.get("/report-input", response_model=list[BillResponse], dependencies=[Depends(require_savings_report)])
def report_input(
    current_user: Annotated[User, Depends(get_current_user)],
    service: Annotated[BillService, Depends(get_bill_service)],
):
    return service.list_bills(current_user)


@router.post(
    "",
    response_model=BillResponse,
    status_code=status.HTTP_201_CREATED,
    responses={409: {"description": "A bill for this billing month already exists"}},
)
def save_bill(
    data: BillCreate,
    current_user: Annotated[User, Depends(get_current_user)],
    service: Annotated[BillService, Depends(get_bill_service)],
):
    """Save a reviewed bill; it also becomes that month's dashboard record"""
    return service.save_bill(current_user, data)


@router.delete(
    "/{bill_id}",
    status_code=status.HTTP_200_OK,
    responses={404: {"description": "Bill not found"}},
)
def delete_bill(
    bill_id: str,
    current_user: Annotated[User, Depends(get_current_user)],
    service: Annotated[BillService, Depends(get_bill_service)],
):
    """Delete one of your bills"""
    service.delete_bill(current_user, bill_id)
    return {"message": "Bill deleted"}
