"""Thirty server-timed days, with bill-normalized results rather than estimates."""

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from math import ceil
from typing import Any, Callable, Literal
from uuid import uuid4
from fastapi import HTTPException
from pymongo.errors import DuplicateKeyError

from app.database.models import BillInDB
from app.repositories.bill import BillRepository
from app.repositories.challenge import ChallengeRepository
from app.schemas.challenge import ChallengeStart, ChallengeComplete, ChallengeResponse
from app.utils.bill_period import bill_period_days

# Philippines billing dates use UTC+08:00 (no daylight-saving dependency).
PH = timezone(timedelta(hours=8))


def utc(value: datetime) -> datetime:
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def snapshot(bill: BillInDB) -> dict[str, Any]:
    """Freeze bill facts; later edits and deletes cannot rewrite past results."""
    try:
        days = bill_period_days(bill.billing_period_start, bill.billing_period_end, bill.billing_days)
    except ValueError as exc:
        raise HTTPException(422, "Bill has invalid billing dates or printed day count") from exc
    if not 1 <= days <= 63 or bill.kwh <= 0 or bill.amount_due_php < 0:
        raise HTTPException(422, "Bill has invalid usage, amount or billing dates")
    kwh, amount = Decimal(str(bill.kwh)), Decimal(str(bill.amount_due_php))
    if not kwh.is_finite() or not amount.is_finite():
        raise HTTPException(422, "Bill values must be finite")
    return dict(id=bill.id, provider=bill.provider, period_start=bill.billing_period_start,
                period_end=bill.billing_period_end, days=days,
                day_count_source="printed" if bill.billing_days is not None else "date_range_inclusive", kwh=bill.kwh,
                amount_due_php=bill.amount_due_php, kwh_per_day=float(kwh / days),
                effective_rate_php_kwh=float(amount / kwh))


def compare(before: dict[str, Any], after: dict[str, Any], goal: float) -> dict[str, Any]:
    """Signed savings preserve increases. Normalize goal evaluation by days."""
    bk, ak = Decimal(str(before["kwh"])), Decimal(str(after["kwh"]))
    ba, aa = Decimal(str(before["amount_due_php"])), Decimal(str(after["amount_due_php"]))
    bd, ad = Decimal(before["days"]), Decimal(after["days"])
    daily_saved = bk / bd - ak / ad
    reduction = daily_saved / (bk / bd) * 100
    # Decompose the raw bill difference exactly, using the original effective
    # rate (including charges), never the rounded display value.
    usage_effect = (bk - ak) * (ba / bk)
    money_saved = ba - aa
    return dict(
        kwh_saved=round(float(bk - ak), 4), amount_saved_php=round(float(money_saved), 2),
        daily_kwh_saved=round(float(daily_saved), 6),
        daily_reduction_percent=round(float(reduction), 4),
        normalized_30_day_kwh_saved=round(float(daily_saved * 30), 4),
        normalized_30_day_amount_saved_php=round(float((ba / bd - aa / ad) * 30), 2),
        usage_effect_php=round(float(usage_effect), 2),
        rate_and_other_charges_effect_php=round(float(money_saved - usage_effect), 2),
        goal_achieved=reduction >= Decimal(str(goal)),
        explanation=(
            f"Compared {before['days']}-day and {after['days']}-day bills. "
            "The goal uses average kWh per day. Positive savings mean a reduction; negative savings mean an increase. "
            "The 30-day figures normalize both billing periods and are not a measured challenge-only bill. "
            "Peso differences also reflect billing-period length and effective prices, including other charges; "
            "they cannot prove the challenge alone caused the change."
        ),
    )


class ChallengeService:
    def __init__(self, repo: ChallengeRepository, bills: BillRepository,
                 clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc)):
        self.repo, self.bills, self.clock = repo, bills, clock

    def _get(self, user_id: str, challenge_id: str) -> dict[str, Any]:
        doc = self.repo.get(user_id, challenge_id)
        if not doc:
            raise HTTPException(404, "Challenge not found")
        return doc

    def _bill(self, user_id: str, bill_id: str) -> BillInDB:
        bill = self.bills.get_for_user(bill_id, user_id)
        if not bill:
            raise HTTPException(404, "Bill not found")
        if date.fromisoformat(bill.billing_period_end) > self.clock().astimezone(PH).date():
            raise HTTPException(422, "Choose a bill with a billing period that has already ended")
        return bill

    def _response(self, doc: dict[str, Any]) -> ChallengeResponse:
        start, end = utc(doc["started_at"]), utc(doc["ends_at"])
        finished = utc(doc["finished_at"]) if doc.get("finished_at") else None
        current = min(finished or self.clock(), end)
        elapsed = max(0, min(30, int((current - start).total_seconds() // 86400)))
        remaining = max(0, min(30, ceil((end - current).total_seconds() / 86400)))
        phase: Literal["in_progress", "awaiting_bill", "completed", "cancelled"]
        phase = ("awaiting_bill" if self.clock() >= end else "in_progress") if doc["status"] == "active" else doc["status"]
        return ChallengeResponse(**{**doc, "started_at": start, "ends_at": end, "finished_at": finished},
                                 phase=phase, days_elapsed=elapsed, days_remaining=remaining,
                                 target_daily_kwh=round(doc["baseline"]["kwh_per_day"] *
                                                       (1 - doc["goal_reduction_percent"] / 100), 6))

    def list(self, user_id: str, limit: int, offset: int) -> list[ChallengeResponse]:
        return [self._response(doc) for doc in self.repo.list_for_user(user_id, limit, offset)]

    def get(self, user_id: str, challenge_id: str) -> ChallengeResponse:
        return self._response(self._get(user_id, challenge_id))

    def _replay(self, doc: dict[str, Any], data: ChallengeStart) -> ChallengeResponse:
        if (doc["baseline"]["id"] != str(data.baseline_bill_id) or
                doc["goal_reduction_percent"] != data.goal_reduction_percent):
            raise HTTPException(409, "Request ID already used for different challenge details")
        return self._response(doc)

    def start(self, user_id: str, data: ChallengeStart) -> ChallengeResponse:
        if existing := self.repo.get_request(user_id, str(data.request_id)):
            return self._replay(existing, data)
        baseline = snapshot(self._bill(user_id, str(data.baseline_bill_id)))
        # Require the most recent eligible bill, not an arbitrarily old high
        # bill chosen after seeing the desired comparison.
        eligible = [b for b in self.bills.list_for_user(user_id)
                    if date.fromisoformat(b.billing_period_end) <= self.clock().astimezone(PH).date()]
        if eligible and max(eligible, key=lambda b: (b.billing_period_end, b.id)).id != baseline["id"]:
            raise HTTPException(422, "Start with your most recent saved bill")
        now = self.clock()
        doc = dict(id=str(uuid4()), user_id=user_id, request_id=str(data.request_id),
                   status="active", is_open=True, started_at=now, ends_at=now + timedelta(days=30),
                   finished_at=None, goal_reduction_percent=data.goal_reduction_percent,
                   baseline=baseline, follow_up=None, result=None)
        try:
            self.repo.create(doc)
        except DuplicateKeyError as exc:
            if existing := self.repo.get_request(user_id, str(data.request_id)):
                return self._replay(existing, data)
            raise HTTPException(409, "You already have an open challenge. Complete or cancel it first.") from exc
        return self._response(doc)

    def complete(self, user_id: str, challenge_id: str, data: ChallengeComplete) -> ChallengeResponse:
        doc = self._get(user_id, challenge_id)
        bill_id = str(data.follow_up_bill_id)
        if doc["status"] == "completed" and doc["follow_up"]["id"] == bill_id:
            return self._response(doc)
        if doc["status"] != "active":
            raise HTTPException(409, "This challenge is already closed")
        if self.clock() < utc(doc["ends_at"]):
            raise HTTPException(409, "The 30-day challenge has not ended yet")
        after = snapshot(self._bill(user_id, bill_id))
        before = doc["baseline"]
        if after["id"] == before["id"] or after["period_start"] <= before["period_end"]:
            raise HTTPException(422, "Choose a later bill that does not overlap the baseline period")
        challenge_end = utc(doc["ends_at"]).astimezone(PH).date()
        if not date.fromisoformat(after["period_start"]) <= challenge_end <= date.fromisoformat(after["period_end"]):
            raise HTTPException(422, "The follow-up bill must cover the end of the challenge")
        if after["provider"].strip().casefold() != before["provider"].strip().casefold():
            raise HTTPException(422, "Both bills must use the same electricity provider")
        result = compare(before, after, doc["goal_reduction_percent"])
        closed = self.repo.close(user_id, challenge_id, dict(
            status="completed", finished_at=self.clock(), follow_up=after, result=result,
        ))
        if not closed:
            latest = self._get(user_id, challenge_id)
            if latest["status"] == "completed" and latest["follow_up"]["id"] == bill_id:
                return self._response(latest)
            raise HTTPException(409, "Challenge changed. Reload before trying again.")
        return self._response(closed)

    def cancel(self, user_id: str, challenge_id: str) -> ChallengeResponse:
        doc = self._get(user_id, challenge_id)
        if doc["status"] == "cancelled":
            return self._response(doc)
        if doc["status"] != "active":
            raise HTTPException(409, "A completed challenge cannot be cancelled")
        closed = self.repo.close(user_id, challenge_id, dict(status="cancelled", finished_at=self.clock()))
        if not closed:
            raise HTTPException(409, "Challenge changed. Reload before trying again.")
        return self._response(closed)
