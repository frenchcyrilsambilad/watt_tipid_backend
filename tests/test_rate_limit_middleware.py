"""Rate-limit isolation for households that share a network."""

from collections import Counter
from datetime import datetime, timedelta, timezone

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from jose import jwt

from app.core.config import JWT_ALGORITHM, JWT_SECRET
from app.core.security import create_access_token
from app.middleware import rate_limit


class CounterStore:
    def __init__(self):
        self.counts: Counter[str] = Counter()
        self.expirations: dict[str, int] = {}

    async def incr(self, key: str) -> int:
        self.counts[key] += 1
        return self.counts[key]

    async def expire(self, key: str, seconds: int) -> None:
        self.expirations[key] = seconds


@pytest.fixture
def limited_api(monkeypatch):
    redis = CounterStore()
    monkeypatch.setattr(rate_limit, "redis_client", redis)
    monkeypatch.setattr(rate_limit.RateLimitMiddleware, "REQUEST_LIMIT", 2)
    app = FastAPI()
    app.add_middleware(rate_limit.RateLimitMiddleware)

    async def ok():
        return {"ok": True}

    app.add_api_route("/dashboard/summary", ok, methods=["GET"])
    app.add_api_route("/auth/me", ok, methods=["GET"])
    for path in ("/auth/login", "/auth/register", "/auth/refresh", "/contact"):
        app.add_api_route(path, ok, methods=["POST"])
    with TestClient(app, client=("10.0.0.42", 50000)) as client:
        yield client, redis


def cookie(user_id: str) -> dict[str, str]:
    return {"Cookie": f"access_token={create_access_token(user_id)}"}


def test_signed_in_households_have_separate_budgets_on_the_same_network(limited_api):
    client, redis = limited_api
    first = cookie("household-a")
    second = cookie("household-b")

    assert client.get("/auth/me", headers=first).status_code == 200
    assert client.get("/dashboard/summary", headers=first).status_code == 200
    assert client.get("/dashboard/summary", headers=first).status_code == 429
    assert client.get("/dashboard/summary", headers=second).status_code == 200
    assert client.get("/dashboard/summary").status_code == 200
    assert set(redis.expirations) == {
        "rate:request:account:household-a", "rate:request:account:household-b", "rate:ip:10.0.0.42",
    }
    assert set(redis.expirations.values()) == {60}


@pytest.mark.parametrize("path", ["/auth/login", "/auth/register", "/auth/refresh", "/contact"])
def test_public_entry_stays_ip_limited_even_with_signed_cookies(limited_api, path):
    client, redis = limited_api

    assert client.post(path, headers=cookie("household-a")).status_code == 200
    assert client.post(path, headers=cookie("household-b")).status_code == 200
    assert client.post(path, headers=cookie("household-c")).status_code == 429
    assert set(redis.counts) == {"rate:ip:10.0.0.42"}


def test_expired_and_forged_cookies_cannot_escape_the_ip_budget(limited_api):
    client, redis = limited_api
    now = datetime.now(timezone.utc)
    expired = jwt.encode({"sub": "expired", "exp": now - timedelta(hours=1)}, JWT_SECRET, algorithm=JWT_ALGORITHM)
    unbounded = jwt.encode({"sub": "unbounded"}, JWT_SECRET, algorithm=JWT_ALGORITHM)
    forged = jwt.encode({"sub": "forged", "exp": now + timedelta(hours=1)}, "incorrect-key", algorithm=JWT_ALGORITHM)

    for index, (token, status) in enumerate(((expired, 200), (unbounded, 200), (forged, 429))):
        response = client.get("/dashboard/summary", headers={
            "Cookie": f"access_token={token}", "X-Forwarded-For": f"192.0.2.{index + 1}",
        })
        assert response.status_code == status
    assert set(redis.counts) == {"rate:ip:10.0.0.42"}
