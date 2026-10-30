"""Authenticated demo subscriptions; every mutation explicitly acknowledges no real charge."""

from typing import Annotated
from fastapi import APIRouter, Depends, Query
from app.dependencies.auth import get_current_user, get_current_admin
from app.dependencies.repositories import get_subscription_repository, get_user_repository
from app.repositories.subscription import SubscriptionRepository
from app.repositories.user import UserRepository
from app.schemas.auth import User
from app.schemas.subscription import DemoAction, DemoActivation, DemoHistory, DemoPlan, DemoReceipt, PlanCreate, PlanUpdate, SubscriptionState
from app.services.subscription_service import SubscriptionService

router = APIRouter(prefix="/subscriptions", tags=["Demo subscriptions"])
admin_router = APIRouter(prefix="/admin/subscriptions", tags=["Admin/Demo subscriptions"])


def get_subscription_service(
    repo: Annotated[SubscriptionRepository, Depends(get_subscription_repository)],
    users: Annotated[UserRepository, Depends(get_user_repository)],
) -> SubscriptionService:
    return SubscriptionService(repo, users)


Service = Annotated[SubscriptionService, Depends(get_subscription_service)]
Member = Annotated[User, Depends(get_current_user)]
Admin = Annotated[User, Depends(get_current_admin)]


@router.get("/plans", response_model=list[DemoPlan])
def list_plans(_user: Member, service: Service):
    return service.plans()


@router.get("/me", response_model=SubscriptionState)
def my_subscription(user: Member, service: Service):
    return service.state(user.id)


@router.get("/history", response_model=DemoHistory)
def my_history(user: Member, service: Service,
               offset: Annotated[int, Query(ge=0)] = 0, limit: Annotated[int, Query(ge=1, le=100)] = 20):
    return service.history(user.id, offset, limit)


@router.post("/demo/activate", response_model=DemoReceipt)
def activate_demo(data: DemoActivation, user: Member, service: Service):
    return service.activate(user, user.id, data)


@router.post("/demo/cancel", response_model=DemoReceipt)
def cancel_demo(data: DemoAction, user: Member, service: Service):
    return service.cancel(user, user.id, data)


@admin_router.get("/plans", response_model=list[DemoPlan])
def admin_plans(_admin: Admin, service: Service):
    return service.plans(admin=True)


@admin_router.post("/plans", response_model=DemoPlan, status_code=201)
def create_plan(data: PlanCreate, admin: Admin, service: Service):
    return service.create_plan(admin, data)


@admin_router.put("/plans/{code}", response_model=DemoPlan)
def update_plan(code: str, data: PlanUpdate, admin: Admin, service: Service):
    return service.update_plan(admin, code, data)


@admin_router.get("/households/{user_id}", response_model=SubscriptionState)
def household_subscription(user_id: str, _admin: Admin, service: Service):
    return service.state(user_id)


@admin_router.get("/households/{user_id}/history", response_model=DemoHistory)
def household_history(user_id: str, _admin: Admin, service: Service,
                      offset: Annotated[int, Query(ge=0)] = 0, limit: Annotated[int, Query(ge=1, le=100)] = 20):
    return service.history(user_id, offset, limit)


@admin_router.post("/households/{user_id}/demo/activate", response_model=DemoReceipt)
def admin_activate(user_id: str, data: DemoActivation, admin: Admin, service: Service):
    return service.activate(admin, user_id, data)


@admin_router.post("/households/{user_id}/demo/cancel", response_model=DemoReceipt)
def admin_cancel(user_id: str, data: DemoAction, admin: Admin, service: Service):
    return service.cancel(admin, user_id, data)
