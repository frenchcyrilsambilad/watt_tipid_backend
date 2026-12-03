"""Admin subscription overview and each account's current plan."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import mongomock

from app.services.subscription_overview import current_plans, subscription_overview

NOW = datetime(2026, 12, 3, 2, 30, tzinfo=timezone.utc)  # Dec 3, 10:30 AM in the Philippines


class FakeUsers:
    def __init__(self, households):
        self.households = households

    @staticmethod
    def build_admin_filter(search=None, role=None, is_active=None):
        return {"role": role}

    def count_users(self, query):
        assert query == {"role": "user"}
        return self.households


def entitlement(code, start, end, status="active"):
    return {"subscription_id": "WT-x", "status": status, "plan": {"code": code, "name": code.title()},
            "period_start": start, "period_end": end}


def make_repo():
    db = mongomock.MongoClient().db
    db.accounts.insert_many([
        {"user_id": "premium", "paid": {"test": entitlement("premium", NOW - timedelta(days=1), NOW + timedelta(days=30))}},
        {"user_id": "standard-ending", "paid": {"test": entitlement("standard", NOW - timedelta(days=25), NOW + timedelta(hours=30))}},
        {"user_id": "expired", "paid": {"test": entitlement("premium", NOW - timedelta(days=40), NOW - timedelta(days=9))}},
        {"user_id": "live-only", "paid": {"live": entitlement("standard", NOW - timedelta(days=1), NOW + timedelta(days=29))}},
        {"user_id": "free"},
    ])
    db.orders.insert_many([
        {"_id": "a", "mode": "test", "status": "succeeded", "amount_centavos": 19900, "paid_at": NOW - timedelta(days=1)},
        {"_id": "b", "mode": "test", "status": "succeeded", "amount_centavos": 9900, "paid_at": NOW - timedelta(days=25)},
        {"_id": "c", "mode": "test", "status": "succeeded", "amount_centavos": 19900, "paid_at": NOW - timedelta(days=40)},
        {"_id": "d", "mode": "test", "status": "pending", "amount_centavos": 19900},
        {"_id": "e", "mode": "live", "status": "succeeded", "amount_centavos": 9900, "paid_at": NOW - timedelta(days=1)},
    ])
    return SimpleNamespace(orders=db.orders, subscriptions=SimpleNamespace(accounts=db.accounts))


def test_overview_counts_current_plans_and_keeps_test_money_out_of_revenue():
    overview = subscription_overview(make_repo(), FakeUsers(households=10), "test", NOW)
    assert overview.by_plan == {"free": 8, "standard": 1, "premium": 1}
    assert overview.paying_subscribers == 2 and overview.expiring_within_7_days == 1
    assert overview.month_start.isoformat() == "2026-12-01"
    assert (overview.this_month.payments, overview.this_month.amount_centavos) == (1, 19900)
    assert (overview.all_time.payments, overview.all_time.amount_centavos) == (3, 49700)
    assert overview.this_month.revenue_centavos == overview.all_time.revenue_centavos == 0

    live = subscription_overview(make_repo(), FakeUsers(households=10), "live", NOW)
    assert live.by_plan == {"free": 9, "standard": 1, "premium": 0}
    assert live.all_time.revenue_centavos == live.all_time.amount_centavos == 9900


def test_current_plans_lists_free_for_accounts_without_active_paid_access():
    plans = {p.user_id: p for p in current_plans(make_repo(), "test", ["premium", "standard-ending", "expired", "free"], NOW)}
    assert (plans["premium"].plan_code, plans["premium"].days_remaining) == ("premium", 30)
    assert (plans["standard-ending"].plan_code, plans["standard-ending"].days_remaining) == ("standard", 2)
    assert plans["expired"].plan_code == plans["free"].plan_code == "free"
    assert plans["free"].period_end is None and plans["free"].days_remaining == 0
