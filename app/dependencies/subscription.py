"""Plan checks for routes that start an activity or run a paid calculation."""

from datetime import datetime, timezone
from typing import Annotated
from fastapi import Depends, HTTPException
from app.core import config
from app.database.models import UserRole
from app.dependencies.auth import get_current_user
from app.dependencies.repositories import get_subscription_repository
from app.repositories.subscription import SubscriptionRepository
from app.schemas.auth import User
from app.schemas.subscription import FeatureKey
from app.services.subscription_service import effective_plan


def _require_plan_feature(feature: FeatureKey, message: str):
    def check(
        user: Annotated[User, Depends(get_current_user)],
        repo: Annotated[SubscriptionRepository, Depends(get_subscription_repository)],
    ) -> None:
        if not config.DEMO_PLAN_LIMITS_ENABLED or user.role == UserRole.ADMIN:
            return
        plan = effective_plan(repo.get_account_state(user.id), datetime.now(timezone.utc))
        if feature not in plan.included_features:
            raise HTTPException(403, message)
    return check


require_ai_advisor = _require_plan_feature("saved_chats", "AI Advisor requires Standard or Premium. You can still read your saved chats.")
require_replacement = _require_plan_feature("replacement_comparison", "Appliance replacement comparisons require Premium.")
require_new_challenge = _require_plan_feature("challenge", "Starting a 30-Day Savings Challenge requires Premium.")
require_savings_report = _require_plan_feature("savings_reports", "The Savings Report requires Standard or Premium.")
require_printable_guide = _require_plan_feature("printable_guide", "The printable Savings Guide requires Standard or Premium.")
