"""Create synthetic accounts/bills in an explicitly named local development DB.

Never reads a connection string from .env, never clears a collection, and never
changes existing demo accounts on a rerun. No email or AI requests are made.
"""

import argparse
import calendar
from datetime import date, datetime, timedelta, timezone
from getpass import getpass
import re
from typing import Any
from urllib.parse import urlsplit
from uuid import NAMESPACE_URL, uuid5

from pymongo import MongoClient


def validate_target(url: str, database: str) -> None:
    parsed = urlsplit(url)
    if parsed.scheme != "mongodb" or parsed.hostname not in {"localhost", "127.0.0.1", "::1"}:
        raise ValueError("Demo seeding only accepts a local loopback MongoDB URL")
    if not re.fullmatch(r"watttipid_dev_[A-Za-z0-9_-]+", database):
        raise ValueError("The database name must start with watttipid_dev_")


def demo_id(name: str) -> str:
    return str(uuid5(NAMESPACE_URL, "watttipid-local-demo/" + name))


def seed_demo(database: Any, password: str, now: datetime | None = None) -> dict[str, int]:
    if not re.fullmatch(r"watttipid_dev_[A-Za-z0-9_-]+", database.name):
        raise ValueError("Refusing to seed a non-development database")
    if not 12 <= len(password.encode("utf-8")) <= 72:
        raise ValueError("Choose a local demo password of 12 to 72 UTF-8 bytes")
    from app.core.security import hash_password
    from app.database.models import ApplianceInDB, BillInDB, BillSource, UserInDB, UserRole, UserSettings
    from app.schemas.household import HouseholdProfile

    now = now or datetime.now(timezone.utc)
    hashed = hash_password(password)
    database.users.create_index("email", unique=True)
    database.bills.create_index([("user_id", 1), ("billing_month", 1)], unique=True)
    database.monthly_energy.create_index([("user_id", 1), ("month", 1)], unique=True)
    added = dict(users=0, appliances=0, bills=0, monthly_energy=0)

    def insert(collection: str, doc: dict[str, Any]) -> None:
        result = database[collection].update_one({"id": doc["id"]}, {"$setOnInsert": doc}, upsert=True)
        added[collection] += int(result.upserted_id is not None)

    month_end = date(now.year, now.month, 1) - timedelta(days=1)
    second_end = date(month_end.year, month_end.month, 1) - timedelta(days=1)
    months = [second_end, month_end]
    for who, email in (("household-a", "demo.household.a@example.com"),
                       ("household-b", "demo.household.b@example.com"),
                       ("admin", "demo.admin@example.com")):
        user_id = demo_id(who)
        user = UserInDB(id=user_id, email=email, password=hashed, first_name="Demo",
            last_name=who.title(), role=UserRole.ADMIN if who == "admin" else UserRole.USER,
            is_active=True, email_verified_at=now, barangay_city="Demo Barangay, Cebu City",
            settings=UserSettings(electricity_rate_php_kwh=12.5), created_at=now,
            household_profile=None if who == "admin" else HouseholdProfile(
                barangay="Demo Barangay", city="Cebu City", home_type="house", member_count=4,
                electricity_provider_id="visayan_electric", updated_at=now))
        insert("users", user.model_dump())
        if who == "admin":
            continue
        appliances = [("Fan", "Cooling", 60, 8, 2), ("LED lights", "Lighting", 10, 6, 5),
                      ("Television", "Entertainment", 80, 4, 1),
                      ("Refrigerator", "Kitchen", 100, 12, 1),
                      ("Desktop", "Devices", 200, 5, 1)]
        for i, (name, category, watts, hours, quantity) in enumerate(appliances):
            item = ApplianceInDB(id=demo_id(f"{who}/appliance/{i}"), user_id=user_id,
                name=name, category=category, wattage_watts=watts, daily_usage_hours=hours,
                quantity=quantity, created_at=now, updated_at=now)
            insert("appliances", item.model_dump())
        for i, month in enumerate(months):
            start = date(month.year, month.month, 1)
            end = date(month.year, month.month, min(27, calendar.monthrange(month.year, month.month)[1]))
            days = (end - start).days
            kwh = ([260, 230] if who == "household-a" else [400, 460])[i]
            bill = BillInDB(id=demo_id(f"{who}/bill/{start:%Y-%m}"), user_id=user_id,
                provider="Visayan Electric (VECO)", billing_period_start=start.isoformat(),
                billing_period_end=end.isoformat(), billing_days=days, billing_month=f"{start:%Y-%m}",
                kwh=kwh, amount_due_php=kwh*13.5, due_date=(end+timedelta(days=12)).isoformat(),
                source=BillSource.MANUAL, created_at=now, updated_at=now)
            insert("bills", bill.model_dump())
            insert("monthly_energy", dict(id=demo_id(f"{who}/month/{start:%Y-%m}"),
                user_id=user_id, month=f"{start:%Y-%m}", kwh=kwh, cost_php=kwh*13.5,
                rate_php_kwh=13.5, source_bill_id=bill.id, source_bill_updated_at=now, created_at=now))
    return added


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mongodb-url", default="mongodb://127.0.0.1:27017")
    parser.add_argument("--database", required=True)
    args = parser.parse_args()
    try:
        validate_target(args.mongodb_url, args.database)
        password = getpass("Choose a password for the LOCAL demo accounts (not your Gmail password): ")
        if password != getpass("Repeat the local demo password: "):
            raise ValueError("The passwords do not match")
        client: MongoClient = MongoClient(args.mongodb_url, serverSelectionTimeoutMS=3000)
        with client:
            result = seed_demo(client[args.database], password)
    except ValueError as exc:
        parser.error(str(exc))
    print("Created synthetic local records:", result)
    print("Accounts: demo.household.a@example.com, demo.household.b@example.com, demo.admin@example.com")
    print("Reruns keep existing passwords and edits; no emails were sent.")


if __name__ == "__main__":
    main()
