"""
Electricity bills: AI bill reading, reviewed bill records and month-to-month comparison
"""

import logging
import uuid
from datetime import date, datetime, timezone
from typing import Any, Dict, List, Optional, cast

from fastapi import HTTPException, status
from pymongo.errors import DuplicateKeyError

from app.database.models import BillInDB
from app.database.redis import redis_client
from app.repositories.bill import BillRepository
from app.repositories.monthly_energy import MonthlyEnergyRepository
from app.repositories.user import UserRepository
from app.schemas.auth import User
from app.schemas.bill import BillComparison, BillCreate, BillExtraction, BillField, BillResponse
from app.services.bill_extractor import BillExtractor, BillReaderUnavailable, BillReading

logger = logging.getLogger(__name__)

MAX_UPLOAD_BYTES = 4 * 1024 * 1024  # Vercel functions accept request bodies up to 4.5 MB
SCANS_PER_HOUR = 10
PROVIDER_LABELS = {"visayan_electric": "Visayan Electric (VECO)"}
READING_FIELD_NAMES = {
    "provider": "provider",
    "billing_period_start": "billing_period_start",
    "billing_period_end": "billing_period_end",
    "kwh_used": "kwh",
    "kwh": "kwh",
    "amount_due_php": "amount_due_php",
    "due_date": "due_date",
}


def sniff_file_type(content: bytes) -> Optional[str]:
    """The real type of an upload from its first bytes; the file name and header are not trusted"""
    if content.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if content.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if content[:4] == b"RIFF" and content[8:12] == b"WEBP":
        return "image/webp"
    if content[4:12] in (b"ftypheic", b"ftypheix", b"ftypmif1", b"ftypmsf1", b"ftypheif"):
        return "image/heic"
    if content.startswith(b"%PDF-"):
        return "application/pdf"
    return None


def _change_percent(current: float, previous: float) -> Optional[float]:
    return round((current - previous) / previous * 100, 1) if previous else None


class BillService:
    """Reads bills with AI, saves reviewed bills and keeps the monthly history in sync"""

    def __init__(
        self,
        bill_repo: BillRepository,
        energy_repo: MonthlyEnergyRepository,
        user_repo: UserRepository,
        extractor: BillExtractor,
    ):
        self.bill_repo = bill_repo
        self.energy_repo = energy_repo
        self.user_repo = user_repo
        self.extractor = extractor

    # --- Reading -----------------------------------------------------------------

    async def _ensure_scan_allowed(self, user: User) -> None:
        key = f"bills:scans:{user.id}"
        count = await redis_client.incr(key)
        if count == 1:
            await redis_client.expire(key, 3600)
        if isinstance(count, int) and count > SCANS_PER_HOUR:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail=f"You've scanned {SCANS_PER_HOUR} bills in the last hour. "
                "Please wait a bit, or enter the details yourself.",
            )

    def _profile_provider(self, user: User) -> Optional[str]:
        """The provider the household chose in My Household, as a readable name"""
        user_db = self.user_repo.get_by_id(user.id)
        profile = getattr(user_db, "household_profile", None) if user_db else None
        if not profile:
            return None
        if profile.electricity_provider_id == "other":
            return profile.electricity_provider_other_name or None
        return PROVIDER_LABELS.get(profile.electricity_provider_id)

    async def extract(self, user: User, content: bytes) -> BillExtraction:
        """Read an uploaded bill. Nothing is saved; the household reviews the result first."""
        if not content:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="The file is empty.")
        if len(content) > MAX_UPLOAD_BYTES:
            raise HTTPException(
                status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                detail="That file is larger than 4 MB. Take a new photo or upload a smaller PDF.",
            )
        mime_type = sniff_file_type(content)
        if mime_type is None:
            raise HTTPException(
                status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
                detail="Upload a photo (JPG, PNG, WEBP or HEIC) or a PDF of your bill.",
            )

        await self._ensure_scan_allowed(user)
        try:
            reading = await self.extractor.read(content, mime_type)
        except BillReaderUnavailable as exc:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="The bill reader isn't available right now. Try again in a minute, "
                "or enter the details yourself.",
            ) from exc

        if not reading.is_electricity_bill:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="This doesn't look like an electricity bill. Upload a clear photo or PDF "
                "of the whole bill.",
            )
        logger.info("User %s scanned a bill", user.id)
        return self._to_extraction(user, reading)

    def _to_extraction(self, user: User, reading: BillReading) -> BillExtraction:
        kwh = reading.kwh_used if reading.kwh_used and reading.kwh_used > 0 else None
        amount = reading.amount_due_php if reading.amount_due_php is not None and reading.amount_due_php >= 0 else None
        provider = (reading.provider or "").strip() or None
        provider_from_profile = False
        if provider is None:
            provider = self._profile_provider(user)
            provider_from_profile = provider is not None

        extraction = BillExtraction(
            provider=provider,
            billing_period_start=reading.billing_period_start,
            billing_period_end=reading.billing_period_end,
            kwh=kwh,
            amount_due_php=amount,
            due_date=reading.due_date,
            provider_from_profile=provider_from_profile,
        )
        if all(
            getattr(extraction, f) is None
            for f in ("billing_period_start", "billing_period_end", "kwh", "amount_due_php", "due_date")
        ):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="We couldn't read the details on this bill. Try a sharper, well-lit photo "
                "of the whole page, or enter the details yourself.",
            )

        extraction.missing_fields = [
            cast(BillField, f) for f in ("provider", "billing_period_start", "billing_period_end", "kwh", "amount_due_php", "due_date")
            if getattr(extraction, f) is None
        ]
        unclear = {READING_FIELD_NAMES[f] for f in reading.unclear_fields if f in READING_FIELD_NAMES}
        if provider_from_profile:
            unclear.add("provider")
        extraction.unclear_fields = cast(
            List[BillField], sorted(f for f in unclear if f not in extraction.missing_fields)
        )
        return extraction

    # --- Saved bills ---------------------------------------------------------------

    @staticmethod
    def _to_response(bill: BillInDB, previous: Optional[BillInDB]) -> BillResponse:
        comparison = None
        if previous:
            comparison = BillComparison(
                previous_month=previous.billing_month,
                kwh_change=round(bill.kwh - previous.kwh, 2),
                kwh_change_percent=_change_percent(bill.kwh, previous.kwh),
                amount_change_php=round(bill.amount_due_php - previous.amount_due_php, 2),
                amount_change_percent=_change_percent(bill.amount_due_php, previous.amount_due_php),
            )
        return BillResponse(
            **bill.model_dump(exclude={"user_id", "billing_period_start", "billing_period_end", "due_date"}),
            billing_period_start=date.fromisoformat(bill.billing_period_start),
            billing_period_end=date.fromisoformat(bill.billing_period_end),
            due_date=date.fromisoformat(bill.due_date),
            effective_rate_php_kwh=round(bill.amount_due_php / bill.kwh, 2) if bill.kwh else None,
            comparison=comparison,
        )

    def list_bills(self, user: User) -> List[BillResponse]:
        """The household's bills, newest first, each compared with the bill before it"""
        bills = self.bill_repo.list_for_user(user.id)
        return [
            self._to_response(bill, bills[i + 1] if i + 1 < len(bills) else None)
            for i, bill in enumerate(bills)
        ]

    def save_bill(self, user: User, data: BillCreate) -> BillResponse:
        """Save a reviewed bill and update the household's monthly history for that month"""
        billing_month = data.billing_period_end.strftime("%Y-%m")
        existing = self.bill_repo.get_by_month(user.id, billing_month)
        if existing and not data.replace_existing:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={
                    "message": f"You already saved a bill for {data.billing_period_end:%B %Y}.",
                    "existing_bill_id": existing.id,
                },
            )

        now = datetime.now(timezone.utc)
        fields: Dict[str, Any] = {
            "provider": data.provider,
            "billing_period_start": data.billing_period_start.isoformat(),
            "billing_period_end": data.billing_period_end.isoformat(),
            "billing_month": billing_month,
            "kwh": data.kwh,
            "amount_due_php": data.amount_due_php,
            "due_date": data.due_date.isoformat(),
            "source": data.source,
            "edited_fields": list(data.edited_fields),
            "updated_at": now,
        }
        if existing:
            self.bill_repo.replace(existing.id, fields)
            bill = BillInDB(**{**existing.model_dump(), **fields})
        else:
            bill = BillInDB(id=str(uuid.uuid4()), user_id=user.id, created_at=now, **fields)
            try:
                self.bill_repo.create(bill)
            except DuplicateKeyError as exc:
                # Another request may have saved this month after our initial lookup.
                concurrent = self.bill_repo.get_by_month(user.id, billing_month)
                if concurrent is None:
                    raise
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail={
                        "message": f"You already saved a bill for {data.billing_period_end:%B %Y}.",
                        "existing_bill_id": concurrent.id,
                    },
                ) from exc

        # The dashboard's monthly trend reads monthly_energy, so the bill becomes that month's record
        self.energy_repo.upsert_trend(
            user_id=user.id,
            month=billing_month,
            kwh=data.kwh,
            cost_php=data.amount_due_php,
            rate_php_kwh=round(data.amount_due_php / data.kwh, 4),
        )
        logger.info("User %s saved %s bill for %s", user.id, data.source.value, billing_month)

        previous = next((b for b in self.bill_repo.list_for_user(user.id) if b.billing_month < billing_month), None)
        return self._to_response(bill, previous)

    def delete_bill(self, user: User, bill_id: str) -> None:
        """Delete one of the household's bills (the monthly history is kept)"""
        if not self.bill_repo.delete_for_user(bill_id, user.id):
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Bill not found")
