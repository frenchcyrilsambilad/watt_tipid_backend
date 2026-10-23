"""
AI bill reader: turns a photo or PDF of an electricity bill into structured fields with Gemini.
"""

import logging
from datetime import date
from typing import List, Optional

from google import genai
from google.genai import types
from pydantic import BaseModel, Field

from app.core.config import GEMINI_API_KEY, GEMINI_MODEL

logger = logging.getLogger(__name__)

READ_TIMEOUT_MS = 90_000

EXTRACTION_PROMPT = (
    "You read Philippine electricity bills. If the image is not an electricity bill, "
    "set is_electricity_bill to false and leave every other field null. Otherwise extract: "
    "the distribution utility name (provider), the billing period start and end dates, "
    "total kWh used for the period, the total amount due in PHP (the amount the customer "
    "must pay, including any previous balance), and the payment due date. "
    "Use null for anything that is not clearly visible. List any field you are unsure "
    "about in unclear_fields using the field names. Never guess or invent values. "
    "Ignore names, addresses and account numbers."
)


class BillReading(BaseModel):
    """What the AI read from a bill. Every field may be missing."""

    is_electricity_bill: bool = False
    provider: Optional[str] = None
    billing_period_start: Optional[date] = None
    billing_period_end: Optional[date] = None
    kwh_used: Optional[float] = None
    amount_due_php: Optional[float] = None
    due_date: Optional[date] = None
    unclear_fields: List[str] = Field(default_factory=list)


class BillReaderUnavailable(Exception):
    """The AI service failed or timed out"""


class BillExtractor:
    """Reads bills with the configured Gemini model. The file is only held in memory."""

    def __init__(self, api_key: str = GEMINI_API_KEY, model: str = GEMINI_MODEL):
        self.api_key = api_key
        self.model = model

    async def read(self, content: bytes, mime_type: str) -> BillReading:
        """Send the file to Gemini and return the structured reading"""
        if not self.api_key or not self.model:
            raise BillReaderUnavailable("Gemini is not configured")
        try:
            async with genai.Client(
                api_key=self.api_key, http_options=types.HttpOptions(timeout=READ_TIMEOUT_MS)
            ).aio as client:
                response = await client.models.generate_content(
                    model=self.model,
                    contents=[types.Part.from_bytes(data=content, mime_type=mime_type), EXTRACTION_PROMPT],
                    config=types.GenerateContentConfig(
                        response_mime_type="application/json",
                        response_schema=BillReading,
                        temperature=0,
                    ),
                )
        except Exception as exc:  # pylint: disable=broad-except
            logger.warning("Bill reader request failed: %s", type(exc).__name__)
            raise BillReaderUnavailable(str(exc)) from exc

        parsed = response.parsed
        if isinstance(parsed, BillReading):
            return parsed
        try:
            return BillReading.model_validate_json(response.text or "{}")
        except ValueError as exc:
            raise BillReaderUnavailable("Unreadable response from the bill reader") from exc
