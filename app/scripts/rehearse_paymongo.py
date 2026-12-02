"""Verify a PayMongo sandbox payment through the deployed backend API."""

import argparse
from datetime import datetime
from getpass import getpass
import os
from time import monotonic, sleep
from typing import Any
from urllib.parse import urlsplit
from uuid import uuid4

import httpx

from app.utils.ph_time import today_in_ph


AMOUNT = 19_900
CHECKOUT = "/subscriptions/checkout"
SUBSCRIPTION = "/subscriptions/me"
REPORT = "/admin/reports/subscribers"


class RehearsalError(Exception):
    pass


def require(condition: bool, message: str) -> None:
    if not condition:
        raise RehearsalError(message)


def api(client: httpx.Client, method: str, path: str, **kwargs: Any) -> Any:
    response = client.request(method, path, **kwargs)
    if not response.is_success:
        raise RehearsalError(f"{method} {path} returned HTTP {response.status_code}.")
    return response.json()


def login(client: httpx.Client, account: str) -> dict[str, Any]:
    email = input(f"{account} test email: ").strip()
    password = getpass(f"{account} test password: ")
    return dict(api(client, "POST", "/auth/login", json={"email": email, "password": password}))


def start_checkout(household: httpx.Client) -> dict[str, Any]:
    state = api(household, "GET", SUBSCRIPTION)
    require(state["payment_mode"] == "test", "Use a backend configured for PayMongo test mode.")
    require(state["current_plan"]["code"] == "free", "Use a test household whose current plan is Free.")
    require(api(household, "GET", CHECKOUT) is None, "Use a household without an existing checkout.")
    plans: list[dict[str, Any]] = api(household, "GET", "/subscriptions/plans")
    premium = next((item for item in plans if item["code"] == "premium"), {})
    require(premium.get("monthly_price_centavos") == AMOUNT, "Expected Premium to cost PHP 199.")
    order = api(household, "POST", CHECKOUT, json={
        "plan_code": "premium",
        "expected_plan_version": premium["version"],
        "request_id": str(uuid4()),
    })
    require(order["mode"] == "test" and order["status"] == "pending"
            and order["amount_centavos"] == AMOUNT and order["currency"] == "PHP",
            "Expected a pending test checkout for PHP 199.")
    url = urlsplit(order.get("checkout_url") or "")
    require(url.scheme == "https" and url.netloc == "checkout.paymongo.com",
            "Expected a checkout link on checkout.paymongo.com.")
    pending = api(household, "GET", SUBSCRIPTION)
    require(pending["current_plan"]["code"] == "free", "The plan changed before the payment was confirmed.")
    return dict(order)


def wait_for_payment(household: httpx.Client, order_id: str) -> dict[str, Any]:
    deadline = monotonic() + 90
    while monotonic() < deadline:
        order = api(household, "GET", f"{CHECKOUT}/{order_id}")
        if order["status"] == "succeeded":
            return dict(order)
        require(order["status"] == "pending", f"Checkout ended with status {order['status']}.")
        sleep(3)
    raise RehearsalError(f"Checkout {order_id} is still pending. Check PayMongo's webhook delivery.")


def reports(admin: httpx.Client, start: str) -> tuple[dict[str, Any], dict[str, Any]]:
    filters = {"from_date": start, "to_date": today_in_ph().isoformat(), "plan": "premium"}
    return (
        api(admin, "GET", REPORT, params={**filters, "mode": "test"}),
        api(admin, "GET", REPORT, params={**filters, "mode": "live"}),
    )


def verify_report(
    before: dict[str, Any], after: dict[str, Any], order: dict[str, Any], household_id: str,
) -> str:
    require(after["subscriber_count"] == before["subscriber_count"] + 1,
            "Expected one additional Premium subscriber in the test report.")
    require(after["counts_by_plan"]["premium"] == before["counts_by_plan"]["premium"] + 1,
            "Expected the Premium count to increase by one.")
    require(after["test_volume_centavos"] == before["test_volume_centavos"] + AMOUNT
            and after["revenue_centavos"] == 0,
            "Expected the test total to increase by PHP 199 with zero revenue in the test report.")
    matches = [(row, payment) for row in after["rows"] if row["user_id"] == household_id
               for payment in row["payments"] if payment["checkout_id"] == order["id"]]
    require(len(matches) == 1, "Expected exactly one payment for this checkout in the test report.")
    row, payment = matches[0]
    require(row["status"] == "active" and row["plan_code"] == "premium" and row["months_paid"] == 1
            and row["amount_paid_centavos"] == AMOUNT and payment["amount_centavos"] == AMOUNT
            and datetime.fromisoformat(payment["paid_at"]) == datetime.fromisoformat(order["paid_at"]),
            "The subscriber row does not match the confirmed Premium checkout.")
    return str(payment["provider_payment_id"])


def verify_access(household: httpx.Client, order: dict[str, Any]) -> None:
    state = api(household, "GET", SUBSCRIPTION)
    require(order["mode"] == "test" and order["amount_centavos"] == AMOUNT
            and order["period_end"] is not None and state["payment_mode"] == "test"
            and state["current_plan"]["code"] == "premium" and state["status"] == "active"
            and state["period_end"] == order["period_end"],
            "The subscription does not match the confirmed test checkout.")


def rehearse(household: httpx.Client, admin: httpx.Client) -> None:
    require(api(household, "GET", "/health")["status"] == "healthy", "The backend health check failed.")
    user = login(household, "Household")
    login(admin, "Admin")
    start_date = today_in_ph().isoformat()
    before, live_before = reports(admin, start_date)
    require(all(row["user_id"] != user["id"] for row in before["rows"]),
            "Choose a household without a Premium test payment in today's report.")
    pending = start_checkout(household)
    print(f"Checkout {pending['id']}. Open this PayMongo test link:\n{pending['checkout_url']}")
    input("Complete the checkout with PayMongo's published test card, then press Enter here. ")
    order = wait_for_payment(household, pending["id"])
    verify_access(household, order)
    after, live_after = reports(admin, start_date)
    payment_id = verify_report(before, after, order, user["id"])
    require(live_after["revenue_centavos"] == live_before["revenue_centavos"],
            "Live revenue changed during the rehearsal.")
    print(f"Verified Premium access and a single PHP 199 test payment ({payment_id}).")
    replayed = input("Resend in PayMongo Test and wait for HTTP 200, then press Enter or type skip. ").strip().lower()
    if replayed != "skip":
        replay, _ = reports(admin, start_date)
        require(verify_report(before, replay, order, user["id"]) == payment_id,
                "The reported payment reference changed after the resend.")
        verify_access(household, order)
        print("Verified the same payment and access expiry after the resend.")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("backend", help="HTTPS origin of the test backend")
    parser.add_argument("--vercel-auth", action="store_true", help="Use the backend project's local Vercel OIDC token")
    args = parser.parse_args()
    url = urlsplit(args.backend)
    if (url.scheme != "https" or not url.hostname or url.username or url.password
            or url.path not in ("", "/") or url.query or url.fragment):
        parser.error("Provide the HTTPS origin of the test backend.")
    headers = {}
    if args.vercel_auth:
        token = os.getenv("VERCEL_OIDC_TOKEN")
        if not token or not url.hostname.endswith(".vercel.app"):
            parser.error("--vercel-auth requires VERCEL_OIDC_TOKEN and a Vercel deployment URL.")
        headers["x-vercel-trusted-oidc-idp-token"] = token
    try:
        with httpx.Client(base_url=args.backend, headers=headers, timeout=15) as household, \
             httpx.Client(base_url=args.backend, headers=headers, timeout=15) as admin:
            rehearse(household, admin)
    except (RehearsalError, httpx.RequestError, ValueError, KeyError, TypeError) as exc:
        message = str(exc) if isinstance(exc, RehearsalError) else "The backend returned an invalid or unavailable response."
        parser.exit(1, f"Rehearsal stopped. {message}\n")


if __name__ == "__main__":
    main()
