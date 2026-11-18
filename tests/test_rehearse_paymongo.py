"""Exercise the backend rehearsal with test responses and no external payments."""

from copy import deepcopy
import json

import httpx
import pytest

from app.scripts import rehearse_paymongo as rehearsal


@pytest.mark.parametrize("mode", ["live", "demo"])
def test_rehearsal_cannot_create_checkout_outside_test_mode(mode):
    def handle(request):
        assert request.method == "GET" and request.url.path == rehearsal.SUBSCRIPTION
        return httpx.Response(200, json={"payment_mode": mode})

    with httpx.Client(base_url="https://backend.example.com", transport=httpx.MockTransport(handle)) as client:
        with pytest.raises(rehearsal.RehearsalError, match="configured for PayMongo test mode"):
            rehearsal.start_checkout(client)


def test_rehearsal_matches_one_test_payment_and_checks_resend(monkeypatch, capsys):
    origin = "https://backend.example.com"
    checkout_id = "WT-" + "a" * 32
    paid_at = "2026-11-19T10:00:00Z"
    end = "2026-12-19T10:00:00Z"
    awaiting_payment = True
    checkout_created = False

    def answer(prompt):
        nonlocal awaiting_payment
        if "test email" in prompt:
            return "account@example.com"
        awaiting_payment = False
        return ""

    monkeypatch.setattr("builtins.input", answer)
    monkeypatch.setattr(rehearsal, "getpass", lambda _: "fixture-password")

    def handle_household(request):
        nonlocal checkout_created
        path = request.url.path
        if path == "/health":
            return httpx.Response(200, json={"status": "healthy"})
        if path == "/auth/login":
            return httpx.Response(200, json={"id": "test-household"})
        if path == rehearsal.SUBSCRIPTION:
            return httpx.Response(200, json={
                "payment_mode": "test", "current_plan": {"code": "free" if awaiting_payment else "premium"},
                "status": "free" if awaiting_payment else "active", "period_end": None if awaiting_payment else end,
            })
        if path == "/subscriptions/plans":
            return httpx.Response(200, json=[{"code": "premium", "monthly_price_centavos": 19_900, "version": 1}])
        order = {"id": checkout_id, "mode": "test", "amount_centavos": 19_900, "currency": "PHP"}
        if path == rehearsal.CHECKOUT and request.method == "GET":
            return httpx.Response(200, content="null")
        if path == rehearsal.CHECKOUT and request.method == "POST":
            payload = json.loads(request.content)
            assert payload["plan_code"] == "premium" and payload["expected_plan_version"] == 1
            assert not checkout_created
            checkout_created = True
            return httpx.Response(200, json={
                **order, "status": "pending", "checkout_url": "https://checkout.paymongo.com/cs_fixture",
            })
        assert path == f"{rehearsal.CHECKOUT}/{checkout_id}" and not awaiting_payment
        return httpx.Response(200, json={**order, "status": "succeeded", "paid_at": paid_at, "period_end": end})

    empty = {"subscriber_count": 0, "counts_by_plan": {"premium": 0}, "test_volume_centavos": 0,
             "revenue_centavos": 0, "rows": []}
    completed = {
        **empty, "subscriber_count": 1, "counts_by_plan": {"premium": 1}, "test_volume_centavos": 19_900,
        "rows": [{
            "user_id": "test-household", "plan_code": "premium", "status": "active", "months_paid": 1,
            "amount_paid_centavos": 19_900, "payments": [{
                "checkout_id": checkout_id, "provider_payment_id": "pay_fixture", "amount_centavos": 19_900,
                "paid_at": paid_at,
            }],
        }],
    }

    def handle_admin(request):
        if request.url.path == "/auth/login":
            return httpx.Response(200, json={"id": "test-admin"})
        assert request.url.path == rehearsal.REPORT and request.url.params["plan"] == "premium"
        mode = request.url.params["mode"]
        return httpx.Response(200, json=empty if awaiting_payment or mode == "live" else completed)

    with httpx.Client(base_url=origin, transport=httpx.MockTransport(handle_household)) as household, \
         httpx.Client(base_url=origin, transport=httpx.MockTransport(handle_admin)) as admin:
        rehearsal.rehearse(household, admin)

    assert checkout_created
    assert "Verified the same payment and access expiry after the resend." in capsys.readouterr().out
    duplicate = deepcopy(completed)
    duplicate["rows"][0]["payments"] *= 2
    with pytest.raises(rehearsal.RehearsalError, match="exactly one payment"):
        rehearsal.verify_report(empty, duplicate, {"id": checkout_id, "paid_at": paid_at}, "test-household")
