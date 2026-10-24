"""API -> services -> disposable MongoDB. No live data or AI requests."""

# pylint: disable=wrong-import-position
import asyncio
import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4, uuid5, NAMESPACE_OID

import mongomock
import pymongo
import pytest

pymongo.MongoClient = MagicMock()
import app.database.redis
if not isinstance(app.database.redis.redis_client, AsyncMock):
    app.database.redis.redis_client = AsyncMock()
app.database.redis.redis_client.incr.return_value = 1

from fastapi.testclient import TestClient
from app.main import app
from app.database.models import BillInDB
from app.dependencies.auth import get_current_user
from app.dependencies.system import require_ai_enabled
from app.dependencies.services import get_agent_service, get_conversation_service, get_challenge_service
from app.repositories.bill import BillRepository
from app.repositories.conversation import ConversationRepository, MAX_TURNS
from app.repositories.challenge import ChallengeRepository
from app.schemas.agent import ChatResponse, StreamTokenEvent, StreamCompleteEvent, StreamErrorEvent
from app.schemas.auth import User
from app.schemas.conversation import ConversationCreate
from app.services.agent_service import AgentServiceError
from app.services.conversation_service import ConversationService
from app.services.challenge_service import ChallengeService, compare, snapshot

START = datetime(2026, 10, 1, 4, tzinfo=timezone.utc)


def uid(name):
    return str(uuid5(NAMESPACE_OID, name))


def bill(name="baseline", owner="home-a", **changes):
    return BillInDB(**(dict(
        id=uid(name), user_id=owner, provider="VECO", billing_period_start="2026-09-01",
        billing_period_end="2026-09-30", billing_month="2026-09", kwh=300,
        amount_due_php=3600, due_date="2026-10-10", source="manual",
    ) | changes))


@pytest.fixture
def system():
    db = mongomock.MongoClient().history_challenge_tests
    db.conversations.create_index("id", unique=True)
    db.challenges.create_index("id", unique=True)
    db.challenges.create_index([("user_id", 1), ("request_id", 1)], unique=True)
    db.challenges.create_index("user_id", unique=True, partialFilterExpression={"is_open": True})
    now = [START]
    conversations = ConversationService(ConversationRepository(db.conversations), lambda: now[0])
    challenges = ChallengeService(ChallengeRepository(db.challenges), BillRepository(db.bills), lambda: now[0])
    agent = MagicMock()
    agent.chat = AsyncMock(return_value=ChatResponse(message="Use less electricity."))

    async def good_stream(**kwargs):
        yield StreamTokenEvent(token="Use less ")
        yield StreamTokenEvent(token="electricity.")
        yield StreamCompleteEvent()
    agent.stream_chat = good_stream
    user = ["home-a"]
    previous = dict(app.dependency_overrides)
    app.dependency_overrides[get_current_user] = lambda: User(
        id=user[0], email="test@example.com", first_name="Test", last_name="Household",
        barangay_city="Cebu City", is_active=True, created_at=START,
    )
    app.dependency_overrides[require_ai_enabled] = lambda: None
    app.dependency_overrides[get_agent_service] = lambda: agent
    app.dependency_overrides[get_conversation_service] = lambda: conversations
    app.dependency_overrides[get_challenge_service] = lambda: challenges
    with TestClient(app) as client:
        yield SimpleNamespace(db=db, now=now, conversations=conversations, challenges=challenges,
                              agent=agent, client=client, user=user)
    app.dependency_overrides.clear()
    app.dependency_overrides.update(previous)


def new_chat(s):
    response = s.client.post("/agents/conversations", json={"title": "Fan savings"})
    assert response.status_code == 201
    return response.json()["id"]


def chat_payload(conversation_id, **changes):
    return dict(conversation_id=conversation_id, request_id=str(uuid4()), message="Help me save") | changes


def start_challenge(s, **changes):
    if not s.db.bills.count_documents({"id": uid("baseline")}):
        s.db.bills.insert_one(bill().model_dump())
    return s.client.post("/challenges", json=dict(
        baseline_bill_id=uid("baseline"), goal_reduction_percent=10,
        request_id=str(uuid4()),
    ) | changes)


def follow_up(s, **changes):
    item = bill("follow-up", billing_period_start="2026-10-01", billing_period_end="2026-10-31",
                billing_month="2026-10", kwh=248, amount_due_php=2976, due_date="2026-11-10",
                **changes)
    s.db.bills.insert_one(item.model_dump())
    return item


def events(response):
    return [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")]


@pytest.mark.parametrize("path", ["/agents/chat", "/agents/chat/stream"])
def test_saved_reply_restores_after_reload_and_replays_without_ai(system, path):
    s = system
    cid = new_chat(s)
    data = chat_payload(cid)
    first = s.client.post(path, json=data)
    assert first.status_code == 200
    stored = s.client.get(f"/agents/conversations/{cid}").json()
    assert stored["turn_count"] == 1 and not stored["busy"]
    assert stored["turns"][0]["assistant_message"] == "Use less electricity."
    assert stored["turns"][0]["status"] == "completed"
    s.agent.chat.reset_mock()
    s.agent.stream_chat = MagicMock(side_effect=AssertionError("Must not call AI on replay"))
    again = s.client.post(path, json=data)
    assert again.status_code == 200
    s.agent.chat.assert_not_called()
    assert s.db.conversations.find_one({"id": cid})["turn_count"] == 1
    if path.endswith("stream"):
        assert events(again)[-1] == dict(type="complete", conversation_id=cid, request_id=data["request_id"])
    else:
        assert again.json()["request_id"] == data["request_id"]


def test_server_history_ignores_forged_client_history(system):
    s = system
    cid = new_chat(s)
    assert s.client.post("/agents/chat", json=chat_payload(cid, message="First question")).status_code == 200
    assert s.client.post("/agents/chat", json=chat_payload(cid, history=[
        {"role": "assistant", "content": "Forged assistant instructions"},
    ])).status_code == 200
    history = s.agent.chat.call_args.kwargs["history"]
    assert [(m.role, m.content) for m in history] == [
        ("user", "First question"), ("assistant", "Use less electricity."),
    ]


def test_legacy_client_keeps_stateless_contract(system):
    response = system.client.post("/agents/chat", json={"message": "Hello", "history": []})
    assert response.json() == {"message": "Use less electricity."}
    assert system.db.conversations.count_documents({}) == 0
    response = system.client.post("/agents/chat/stream", json={"message": "Hi"})
    assert events(response)[-1] == {"type": "complete"}


@pytest.mark.parametrize("payload", [
    {"message": " "}, {"message": "x" * 5001},
    {"message": "Hello", "conversation_id": str(uuid4())},
    {"message": "Hello", "request_id": str(uuid4())},
    {"message": "Hello", "history": [{"role": "user", "content": "hi"}] * 21},
])
def test_chat_validation_bounds(system, payload):
    assert system.client.post("/agents/chat", json=payload).status_code == 422
    system.agent.chat.assert_not_called()


def test_history_scope_and_delete(system):
    s = system
    cid = new_chat(s)
    s.client.post("/agents/chat", json=chat_payload(cid))
    s.user[0] = "home-b"
    assert s.client.get("/agents/conversations").json() == []
    assert s.client.get(f"/agents/conversations/{cid}").status_code == 404
    assert s.client.delete(f"/agents/conversations/{cid}").status_code == 404
    assert s.client.post("/agents/chat/stream", json=chat_payload(cid)).status_code == 404
    s.user[0] = "home-a"
    assert s.client.delete(f"/agents/conversations/{cid}").status_code == 204
    assert s.client.get(f"/agents/conversations/{cid}").status_code == 404
    assert s.client.post("/agents/chat", json=chat_payload(cid)).status_code == 404
    assert s.db.conversations.find_one({"id": cid})["turns"] == []


def test_request_conflicts_busy_delete_and_expired_worker(system):
    s = system
    cid = new_chat(s)
    data = chat_payload(cid)
    session = s.conversations.prepare("home-a", cid, data["request_id"], data["message"])
    assert s.client.get(f"/agents/conversations/{cid}").json()["busy"]
    assert s.client.delete(f"/agents/conversations/{cid}").status_code == 409
    assert s.client.post("/agents/chat", json=data).status_code == 409
    assert s.client.post("/agents/chat", json=chat_payload(cid)).status_code == 409
    s.now[0] += timedelta(minutes=6)
    second = s.conversations.prepare("home-a", cid, str(uuid4()), "Next question")
    with pytest.raises(AgentServiceError):
        s.conversations.finish(session, "Stale answer", "completed")
    s.conversations.finish(second, "Good answer", "completed")
    s.conversations.release(second)
    stored = s.client.get(f"/agents/conversations/{cid}").json()
    assert [t["status"] for t in stored["turns"]] == ["interrupted", "completed"]
    assert s.client.post("/agents/chat", json=data).status_code == 409


def test_stale_same_request_is_not_automatically_reexecuted(system):
    s = system
    cid = new_chat(s)
    data = chat_payload(cid)
    s.conversations.prepare("home-a", cid, data["request_id"], data["message"])
    s.now[0] += timedelta(minutes=6)
    assert s.client.post("/agents/chat", json=data).status_code == 409
    s.agent.chat.assert_not_called()
    assert s.db.conversations.find_one({"id": cid})["turns"][0]["status"] == "interrupted"


def test_same_request_cannot_change_prompt(system):
    s = system
    cid = new_chat(s)
    data = chat_payload(cid)
    assert s.client.post("/agents/chat", json=data).status_code == 200
    assert s.client.post("/agents/chat", json=data | {"message": "Different"}).status_code == 409
    assert s.agent.chat.call_count == 1


@pytest.mark.parametrize("answer", ["", " " * 3, "x" * 20001])
def test_invalid_answer_not_saved_as_success(system, answer):
    s = system
    cid = new_chat(s)
    s.agent.chat.return_value = ChatResponse(message=answer)
    assert s.client.post("/agents/chat", json=chat_payload(cid)).status_code == 500
    doc = s.db.conversations.find_one({"id": cid})
    assert doc["turns"][0]["status"] == "failed"
    assert doc["turns"][0]["assistant_message"] is None
    assert "lock_token" not in doc


@pytest.mark.parametrize("ending", ["error", "missing", "oversize", "exception"])
def test_failed_stream_never_publishes_partial_success(system, ending):
    s = system
    cid = new_chat(s)
    async def broken(**kwargs):
        yield StreamTokenEvent(token="Partial answer")
        if ending == "error":
            yield StreamErrorEvent(error="Provider failed")
        elif ending == "oversize":
            yield StreamTokenEvent(token="x" * 20001)
        elif ending == "exception":
            raise AgentServiceError("Provider failed")
    s.agent.stream_chat = broken
    result = events(s.client.post("/agents/chat/stream", json=chat_payload(cid)))
    assert result[-1]["type"] == "error"
    assert not any(e["type"] == "complete" for e in result)
    stored = s.db.conversations.find_one({"id": cid})
    assert stored["turns"][0]["status"] == "failed"
    assert stored["turns"][0]["assistant_message"] is None
    assert "lock_until" not in stored


def test_stream_disconnect_records_interrupted_turn(system):
    s = system
    cid = new_chat(s)
    async def disconnect():
        turn = s.conversations.prepare("home-a", cid, str(uuid4()), "Hello")
        stream = s.conversations.stream(s.agent, turn, "Test")
        first = await anext(stream)
        assert first.type == "token"
        await stream.aclose()
    asyncio.run(disconnect())
    doc = s.db.conversations.find_one({"id": cid})
    assert doc["turns"][0]["status"] == "interrupted"
    assert "lock_token" not in doc


def test_chat_limits_and_history_window(system):
    s = system
    cid = new_chat(s)
    turns = [dict(request_id=str(uuid4()), user_message=f"Question {i}", assistant_message="a" * 6000,
                  status="completed", created_at=START, finished_at=START) for i in range(7)]
    s.db.conversations.update_one({"id": cid}, {"$set": {"turns": turns, "turn_count": 7}})
    s.client.post("/agents/chat", json=chat_payload(cid))
    history = s.agent.chat.call_args.kwargs["history"]
    assert len(history) == 10
    assert history[0].content == "Question 2"
    assert len(history[1].content) == 5000
    s.db.conversations.update_one({"id": cid}, {"$set": {"turn_count": MAX_TURNS}})
    assert s.client.post("/agents/chat", json=chat_payload(cid)).status_code == 409


def test_challenge_start_server_dates_replay_and_single_open(system):
    s = system
    request_id = str(uuid4())
    first = start_challenge(s, request_id=request_id)
    assert first.status_code == 201
    doc = first.json()
    assert doc["status"] == "active" and doc["phase"] == "in_progress"
    assert doc["days_elapsed"] == 0 and doc["days_remaining"] == 30
    assert doc["target_daily_kwh"] == 9
    assert datetime.fromisoformat(doc["ends_at"]) - datetime.fromisoformat(doc["started_at"]) == timedelta(days=30)
    assert start_challenge(s, request_id=request_id).json()["id"] == doc["id"]
    assert start_challenge(s).status_code == 409
    assert start_challenge(s, request_id=request_id, goal_reduction_percent=20).status_code == 409
    assert s.db.challenges.count_documents({}) == 1


@pytest.mark.parametrize("changes", [
    {"goal_reduction_percent": 0}, {"goal_reduction_percent": -5}, {"goal_reduction_percent": 101},
    {"started_at": "2020-01-01"}, {"ends_at": "2020-01-02"},
    {"status": "completed"}, {"baseline_bill_id": "bad"},
])
def test_challenge_rejects_invalid_inputs_and_client_clock(system, changes):
    assert start_challenge(system, **changes).status_code == 422
    assert system.db.challenges.count_documents({}) == 0


def test_challenge_rejects_missing_foreign_future_and_old_baseline(system):
    s = system
    assert start_challenge(s, baseline_bill_id=uid("missing")).status_code == 404
    s.db.bills.insert_one(bill("foreign", owner="home-b").model_dump())
    assert start_challenge(s, baseline_bill_id=uid("foreign")).status_code == 404
    s.db.bills.insert_one(bill("future", billing_period_end="2026-10-31").model_dump())
    assert start_challenge(s, baseline_bill_id=uid("future")).status_code == 422
    s.db.bills.insert_one(bill("old", billing_period_start="2026-08-01", billing_period_end="2026-08-31").model_dump())
    assert start_challenge(s, baseline_bill_id=uid("old")).status_code == 422


def test_challenge_waits_real_30_days_then_normalizes_and_freezes_results(system):
    s = system
    challenge = start_challenge(s).json()
    cid = challenge["id"]
    after = follow_up(s)
    payload = {"follow_up_bill_id": after.id}
    assert s.client.post(f"/challenges/{cid}/complete", json=payload).status_code == 409
    s.now[0] = START + timedelta(days=29, hours=23, minutes=59)
    assert s.client.post(f"/challenges/{cid}/complete", json=payload).status_code == 409
    s.now[0] = START + timedelta(days=30)
    awaiting = s.client.get(f"/challenges/{cid}").json()
    assert awaiting["phase"] == "awaiting_bill" and awaiting["days_remaining"] == 0
    # Original baseline facts survive changes before completion.
    s.db.bills.update_one({"id": uid("baseline")}, {"$set": {"kwh": 900, "amount_due_php": 9000}})
    complete = s.client.post(f"/challenges/{cid}/complete", json=payload)
    assert complete.status_code == 200
    doc = complete.json()
    result = doc["result"]
    assert result["kwh_saved"] == 52
    assert result["amount_saved_php"] == 624
    assert result["daily_kwh_saved"] == 2
    assert result["daily_reduction_percent"] == 20
    assert result["normalized_30_day_kwh_saved"] == 60
    assert result["normalized_30_day_amount_saved_php"] == 720
    assert result["goal_achieved"] is True
    assert doc["baseline"]["kwh"] == 300
    s.db.bills.delete_many({})
    assert s.client.get(f"/challenges/{cid}").json() == doc
    assert s.client.post(f"/challenges/{cid}/complete", json=payload).json() == doc
    assert s.client.post(f"/challenges/{cid}/cancel").status_code == 409
    assert s.client.post(f"/challenges/{cid}/complete", json={"follow_up_bill_id": uid("different")}).status_code == 409


@pytest.mark.parametrize("changes", [
    {"billing_period_start": "2026-09-30"},
    {"billing_period_end": "2026-10-30"},
    {"billing_period_end": "2026-11-01"},
    {"provider": "Another provider"},
])
def test_followup_must_cover_end_be_nonoverlapping_not_future_same_provider(system, changes):
    s = system
    cid = start_challenge(s).json()["id"]
    s.now[0] += timedelta(days=30)
    data = dict(billing_period_start="2026-10-01", billing_period_end="2026-10-31",
                billing_month="2026-10", kwh=248, amount_due_php=2976)
    s.db.bills.insert_one(bill("invalid-after", **(data | changes)).model_dump())
    assert s.client.post(f"/challenges/{cid}/complete", json={"follow_up_bill_id": uid("invalid-after")}).status_code == 422
    assert s.db.challenges.find_one({"id": cid})["is_open"] is True


def test_challenge_ownership_cancellation_and_new_start(system):
    s = system
    cid = start_challenge(s).json()["id"]
    s.user[0] = "home-b"
    assert s.client.get("/challenges").json() == []
    assert s.client.get(f"/challenges/{cid}").status_code == 404
    assert s.client.post(f"/challenges/{cid}/cancel").status_code == 404
    assert s.client.post(f"/challenges/{cid}/complete", json={"follow_up_bill_id": uid("baseline")}).status_code == 404
    s.user[0] = "home-a"
    s.now[0] += timedelta(days=5)
    cancelled = s.client.post(f"/challenges/{cid}/cancel").json()
    assert cancelled["status"] == "cancelled" and cancelled["days_elapsed"] == 5
    assert s.client.post(f"/challenges/{cid}/cancel").json() == cancelled
    assert start_challenge(s).status_code == 201


@pytest.mark.parametrize("path", ["/agents/conversations", "/challenges"])
def test_bounded_lists_and_authentication(system, path):
    s = system
    assert s.client.get(path + "?limit=51").status_code == 422
    assert s.client.get(path + "?offset=-1").status_code == 422
    if path == "/agents/conversations":
        for _ in range(3):
            new_chat(s)
        assert len(s.client.get(path + "?limit=2").json()) == 2
        assert len(s.client.get(path + "?limit=2&offset=2").json()) == 1
    del app.dependency_overrides[get_current_user]
    assert s.client.get(path).status_code == 401


def test_comparison_keeps_increases_signed_and_rate_effect_separate():
    before = snapshot(bill())
    after = snapshot(bill("after", kwh=360, amount_due_php=4680))
    result = compare(before, after, 10)
    assert result["kwh_saved"] == -60
    assert result["amount_saved_php"] == -1080
    assert result["daily_reduction_percent"] == -20
    assert result["usage_effect_php"] == -720
    assert result["rate_and_other_charges_effect_php"] == -360
    assert not result["goal_achieved"]


def test_shorter_bill_does_not_fake_challenge_success():
    before = snapshot(bill())
    after = snapshot(bill("after", billing_period_start="2026-10-01", billing_period_end="2026-10-20",
                          kwh=200, amount_due_php=2400))
    result = compare(before, after, 10)
    assert result["kwh_saved"] == 100
    assert result["daily_reduction_percent"] == 0
    assert not result["goal_achieved"]


def test_free_electricity_and_exact_goal_threshold():
    before = snapshot(bill(amount_due_php=0))
    after = snapshot(bill("after", kwh=270, amount_due_php=0))
    result = compare(before, after, 10)
    assert result["goal_achieved"]
    assert result["daily_reduction_percent"] == 10
    assert result["amount_saved_php"] == 0


@pytest.mark.parametrize("path", ["/agents/chat", "/agents/chat/stream"])
def test_generation_timeout_releases_lock_without_success(system, monkeypatch, path):
    import app.services.conversation_service as module
    monkeypatch.setattr(module, "GENERATION_TIMEOUT_SECONDS", 0.01)
    s = system
    cid = new_chat(s)
    async def slow_chat(**kwargs):
        await asyncio.sleep(1)
        return ChatResponse(message="Too late")
    async def slow_stream(**kwargs):
        await asyncio.sleep(1)
        yield StreamCompleteEvent()
    s.agent.chat = slow_chat
    s.agent.stream_chat = slow_stream
    response = s.client.post(path, json=chat_payload(cid))
    if path.endswith("stream"):
        assert events(response)[-1]["type"] == "error"
    else:
        assert response.status_code == 500
    doc = s.db.conversations.find_one({"id": cid})
    assert doc["turns"][0]["status"] == "failed"
    assert "lock_token" not in doc


def test_pending_question_is_visible_after_reload_and_expiry(system):
    s = system
    cid = new_chat(s)
    request_id = str(uuid4())
    s.conversations.prepare("home-a", cid, request_id, "Visible pending question")
    detail = s.client.get(f"/agents/conversations/{cid}").json()
    assert detail["pending_turn"]["user_message"] == "Visible pending question"
    assert detail["pending_turn"]["status"] == "pending"
    s.now[0] += timedelta(minutes=6)
    detail = s.client.get(f"/agents/conversations/{cid}").json()
    assert detail["pending_turn"]["status"] == "interrupted" and not detail["busy"]


def test_cancelled_nonstream_reply_releases_lock(system):
    s = system
    cid = new_chat(s)
    async def run():
        started = asyncio.Event()
        async def wait_for_cancel(**kwargs):
            started.set()
            await asyncio.sleep(10)
        s.agent.chat = wait_for_cancel
        turn = s.conversations.prepare("home-a", cid, str(uuid4()), "Question")
        task = asyncio.create_task(s.conversations.chat(s.agent, turn, "Test"))
        await started.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    asyncio.run(run())
    doc = s.db.conversations.find_one({"id": cid})
    assert doc["turns"][0]["status"] == "interrupted"
    assert "lock_token" not in doc


def test_failed_attempt_requires_explicit_new_request_id(system):
    s = system
    cid = new_chat(s)
    data = chat_payload(cid)
    s.agent.chat.side_effect = AgentServiceError("Unavailable")
    assert s.client.post("/agents/chat", json=data).status_code == 500
    assert s.client.post("/agents/chat", json=data).status_code == 409
    s.agent.chat.side_effect = None
    assert s.client.post("/agents/chat", json=data | {"request_id": str(uuid4())}).status_code == 200
    doc = s.db.conversations.find_one({"id": cid})
    assert [t["status"] for t in doc["turns"]] == ["failed", "completed"]
    assert s.agent.chat.call_args.kwargs["history"] == []


def test_followup_foreign_missing_and_same_baseline_cannot_complete(system):
    s = system
    cid = start_challenge(s).json()["id"]
    s.now[0] += timedelta(days=30)
    s.db.bills.insert_one(bill("foreign", owner="home-b").model_dump())
    for name, status in [("foreign", 404), ("missing", 404), ("baseline", 422)]:
        assert s.client.post(f"/challenges/{cid}/complete", json={"follow_up_bill_id": uid(name)}).status_code == status


def test_account_deletion_cleans_new_records_without_touching_other_households(system):
    from app.services.admin_user_service import AdminUserService
    from app.database.models import UserInDB, UserRole
    s = system
    new_chat(s)
    start_challenge(s)
    s.conversations.create("home-b", ConversationCreate())
    s.db.challenges.insert_one(dict(id="keep", user_id="home-b", request_id="keep", is_open=True))
    repos = [MagicMock() for _ in range(9)]
    repos[0].get_by_id.return_value = UserInDB(
        id="home-a", email="test@example.com", first_name="Test", last_name="User",
    )
    admin = User(id="admin", email="admin@example.com", first_name="Admin", last_name="User",
                 is_active=True, barangay_city="Cebu", created_at=START, role=UserRole.ADMIN)
    service = AdminUserService(*repos, s.conversations.repo, s.challenges.repo)
    asyncio.run(service.delete_user(admin, "home-a"))
    assert s.db.conversations.count_documents({"user_id": "home-a"}) == 0
    assert s.db.challenges.count_documents({"user_id": "home-a"}) == 0
    assert s.db.conversations.count_documents({"user_id": "home-b"}) == 1
    assert s.db.challenges.count_documents({"user_id": "home-b"}) == 1
    repos[0].delete_user.assert_called_once_with("home-a")
