"""Household checkout, PayMongo callback, and admin subscriber report."""

from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Path, Query, Request
from starlette.concurrency import run_in_threadpool

from app.database.mongodb import subscription_checkouts_collection
from app.dependencies.auth import get_current_admin, get_current_user
from app.dependencies.repositories import get_subscription_repository, get_user_repository
from app.repositories.checkout import CheckoutRepository
from app.repositories.subscription import SubscriptionRepository
from app.repositories.user import UserRepository
from app.schemas.auth import User
from app.schemas.checkout import (
    CheckoutRequest, CheckoutResponse, CurrentPlan, SimulatedPaymentRequest, SubscriberReport, SubscriptionOverview,
)
from app.services.subscription_overview import current_plans, subscription_overview
from app.schemas.subscription import PaidPlanCode, PaymentMode
from app.services.checkout_service import CheckoutService
from app.services.subscriber_report import subscriber_report
from app.services.subscription_service import payment_mode

router = APIRouter(tags=["Checkout"])
OrderId = Annotated[str, Path(pattern=r"^WT-[a-f0-9]{32}$")]
Household = Annotated[User, Depends(get_current_user)]


def get_checkout_repository(
    subscriptions: Annotated[SubscriptionRepository, Depends(get_subscription_repository)],
) -> CheckoutRepository:
    return CheckoutRepository(subscription_checkouts_collection, subscriptions)


def get_checkout_service(repo: Annotated[CheckoutRepository, Depends(get_checkout_repository)]) -> CheckoutService:
    return CheckoutService(repo)


Service = Annotated[CheckoutService, Depends(get_checkout_service)]


@router.post("/subscriptions/checkout", response_model=CheckoutResponse)
def create_checkout(payload: CheckoutRequest, actor: Household, service: Service) -> CheckoutResponse:
    return service.create(actor, payload)


@router.get("/subscriptions/checkout", response_model=CheckoutResponse | None)
def get_open_checkout(actor: Household, service: Service) -> CheckoutResponse | None:
    return service.open_checkout(actor)


@router.get("/subscriptions/checkout/{order_id}", response_model=CheckoutResponse)
def get_checkout(order_id: OrderId, actor: Household, service: Service) -> CheckoutResponse:
    return service.get(actor, order_id)


@router.post("/subscriptions/checkout/{order_id}/cancel", response_model=CheckoutResponse)
def cancel_checkout(order_id: OrderId, actor: Household, service: Service) -> CheckoutResponse:
    return service.cancel(actor, order_id)


@router.post("/subscriptions/checkout/{order_id}/simulate-payment", response_model=CheckoutResponse)
def simulate_payment(
    order_id: OrderId, payload: SimulatedPaymentRequest, actor: Household, service: Service,
) -> CheckoutResponse:
    """Test mode with PAYMONGO_SIMULATOR only: pay on WattTipid's simulated hosted checkout."""
    return service.simulate_payment(actor, order_id, payload.card_number, payload.method, payload.outcome)


@router.post("/admin/payments/{order_id}/resend-simulated-webhook")
def resend_simulated_webhook(
    order_id: OrderId, _admin: Annotated[User, Depends(get_current_admin)], service: Service,
) -> dict[str, bool]:
    """Redeliver a simulated payment event; confirmed payments are fulfilled only once."""
    service.resend_simulated_webhook(order_id)
    return {"received": True}


@router.post("/webhooks/paymongo")
async def paymongo_webhook(
    request: Request, service: Service, signature: Annotated[str, Header(alias="Paymongo-Signature")] = "",
) -> dict[str, bool]:
    if not signature:
        raise HTTPException(400, "PayMongo signature is required")
    raw = bytearray()
    async for chunk in request.stream():
        raw.extend(chunk)
        if len(raw) > 256_000:
            raise HTTPException(413, "PayMongo webhook is too large")
    await run_in_threadpool(service.webhook, bytes(raw), signature)
    return {"received": True}


@router.get("/admin/subscriptions/overview", response_model=SubscriptionOverview)
def get_subscription_overview(
    _admin: Annotated[User, Depends(get_current_admin)],
    repo: Annotated[CheckoutRepository, Depends(get_checkout_repository)],
    users: Annotated[UserRepository, Depends(get_user_repository)],
    mode: PaymentMode | None = None,
) -> SubscriptionOverview:
    """Households on each plan right now, and confirmed payments this month and in total."""
    return subscription_overview(repo, users, mode or payment_mode() or "test")


@router.get("/admin/subscriptions/current", response_model=list[CurrentPlan])
def get_current_plans(
    _admin: Annotated[User, Depends(get_current_admin)],
    repo: Annotated[CheckoutRepository, Depends(get_checkout_repository)],
    user_ids: Annotated[str, Query(min_length=1, max_length=4000)],
    mode: PaymentMode | None = None,
) -> list[CurrentPlan]:
    """The plan each listed account is on now, with days left on paid access."""
    ids = list(dict.fromkeys(item.strip() for item in user_ids.split(",") if item.strip()))
    if not ids or len(ids) > 100:
        raise HTTPException(422, "List between 1 and 100 user IDs")
    return current_plans(repo, mode or payment_mode() or "test", ids)


@router.get("/admin/reports/subscribers", response_model=SubscriberReport)
def generate_subscriber_report(
    _admin: Annotated[User, Depends(get_current_admin)],
    repo: Annotated[CheckoutRepository, Depends(get_checkout_repository)],
    users: Annotated[UserRepository, Depends(get_user_repository)],
    from_date: date | None = None, to_date: date | None = None,
    plan: PaidPlanCode | None = None, mode: PaymentMode | None = None,
) -> SubscriberReport:
    return subscriber_report(repo, users, mode or payment_mode() or "test", from_date, to_date, plan)
