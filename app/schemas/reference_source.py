"""Source metadata shared by reference records and their API representations."""

from datetime import date
from urllib.parse import urlsplit
from pydantic import BaseModel, Field, field_validator


class ReferenceSource(BaseModel):
    """An admin's citation, not an automatic certification of its accuracy."""

    source_name: str = Field(default="", max_length=160)
    source_url: str = Field(default="", max_length=1000)
    source_checked_on: date | None = None
    assumptions: str = Field(default="", max_length=1000)

    @field_validator("source_name", "source_url", "assumptions")
    @classmethod
    def strip_text(cls, value: str) -> str:
        return value.strip()

    @field_validator("source_url")
    @classmethod
    def validate_source_url(cls, value: str) -> str:
        if value:
            parsed = urlsplit(value)
            if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username or parsed.password:
                raise ValueError("Use a public http(s) source URL without credentials")
        return value

    @field_validator("source_checked_on")
    @classmethod
    def checked_date_not_future(cls, value: date | None) -> date | None:
        from app.utils.ph_time import today_in_ph
        if value and value > today_in_ph():
            raise ValueError("The source review date cannot be in the future")
        return value

    def mongo_source(self) -> dict:
        """MongoDB BSON stores the date as ISO text, not datetime.date."""
        data = self.model_dump(include={"source_name", "source_url", "source_checked_on", "assumptions"}, exclude_unset=True)
        if data.get("source_checked_on"):
            data["source_checked_on"] = data["source_checked_on"].isoformat()
        return data
