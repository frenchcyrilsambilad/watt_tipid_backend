"""
Tests for household feedback and inquiries and the admin support queue
"""

# pylint: disable=wrong-import-position

from datetime import datetime, timezone
from unittest.mock import MagicMock, AsyncMock
from fastapi.testclient import TestClient

# Mock redis_client and MongoClient before application imports to avoid network connections in CI
import pytest
import pymongo
import app.database.redis

_original_mongo_client = pymongo.MongoClient
pymongo.MongoClient = MagicMock()

if not isinstance(app.database.redis.redis_client, AsyncMock):
    app.database.redis.redis_client = AsyncMock()
app.database.redis.redis_client.incr.return_value = 1
app.database.redis.redis_client.expire.return_value = True

from app.main import app
from app.dependencies.auth import get_current_user
from app.dependencies.repositories import (
    get_support_ticket_repository,
    get_audit_log_repository,
    get_user_repository,
)
from app.schemas.auth import User
from app.database.models import (
    AuditCategory,
    SupportTicketInDB,
    TicketEvent,
    TicketKind,
    TicketReply,
    TicketStatus,
    TicketTopic,
    UserInDB,
    UserRole,
)
from app.repositories.support_ticket import SupportTicketRepository

mock_ticket_repo = MagicMock()
mock_audit_repo = MagicMock()
mock_user_repo = MagicMock()

NOW = datetime.now(timezone.utc)
admin_user = User(
    id="admin-uuid",
    email="ana@watttipid.ph",
    first_name="Ana",
    last_name="Reyes",
    is_active=True,
    role=UserRole.ADMIN,
    barangay_city="Cebu City",
    created_at=NOW,
)
household_user = User(
    id="household-uuid",
    email="maria@watttipid.ph",
    first_name="Maria",
    last_name="Santos",
    is_active=True,
    barangay_city="Cebu City",
    created_at=NOW,
)
current_user_holder = {"user": household_user}


async def mock_get_current_user():
    """Return whichever user the test has signed in"""
    return current_user_holder["user"]


def make_ticket(**overrides) -> SupportTicketInDB:
    """Build Maria's open inquiry"""
    fields = {
        "id": "ticket-1",
        "user_id": household_user.id,
        "user_email": household_user.email,
        "user_name": "Maria Santos",
        "kind": TicketKind.INQUIRY,
        "topic": TicketTopic.ESTIMATES,
        "subject": "Why is my estimate higher than my bill?",
        "message": "My VECO bill was ₱1,800 but WattTipid says ₱2,400.",
        "history": [
            TicketEvent(to_status=TicketStatus.OPEN, actor_id=household_user.id, actor_label=household_user.email)
        ],
    }
    fields.update(overrides)
    return SupportTicketInDB(**fields)


@pytest.fixture(autouse=True)
def setup_overrides():
    """Set overrides and reset mocks before each test"""
    app.dependency_overrides[get_support_ticket_repository] = lambda: mock_ticket_repo
    app.dependency_overrides[get_audit_log_repository] = lambda: mock_audit_repo
    app.dependency_overrides[get_user_repository] = lambda: mock_user_repo
    app.dependency_overrides[get_current_user] = mock_get_current_user
    current_user_holder["user"] = household_user
    for repo in (mock_ticket_repo, mock_audit_repo, mock_user_repo):
        repo.reset_mock(return_value=True, side_effect=True)
    mock_ticket_repo.count_created_since.return_value = 0
    mock_ticket_repo.build_filter.side_effect = SupportTicketRepository.build_filter
    yield
    app.dependency_overrides.clear()
    pymongo.MongoClient = _original_mongo_client


client = TestClient(app)


@pytest.mark.parametrize("value", [None, 123, True, [], {}])
def test_support_rejects_non_text_instead_of_crashing(value):
    assert client.post("/support/feedback", json={"topic": "ai", "rating": 3, "message": value}).status_code == 422
    assert client.post("/support/inquiries", json={"topic": "ai", "subject": value, "message": "A valid concern message"}).status_code == 422
    mock_ticket_repo.create.assert_not_called()


# --- Household: sending ---------------------------------------------------------


def test_submit_feedback_creates_open_ticket():
    """Feedback is stored for this household with a rating and an opening history entry"""
    response = client.post(
        "/support/feedback",
        json={"topic": "ai", "rating": 4, "message": "  WattBot's tips helped us cut our aircon use. "},
    )

    assert response.status_code == 201
    data = response.json()
    assert data["status"] == "open"
    assert data["subject"] == "4-star feedback about AI advisor and tips"
    assert data["message"] == "WattBot's tips helped us cut our aircon use."
    stored = mock_ticket_repo.create.call_args.args[0]
    assert stored.user_id == household_user.id
    assert stored.user_email == household_user.email
    assert stored.kind == TicketKind.FEEDBACK
    assert stored.history[0].to_status == TicketStatus.OPEN


@pytest.mark.parametrize(
    "payload",
    [
        {"topic": "ai", "rating": 0, "message": "Too low rating"},
        {"topic": "ai", "rating": 6, "message": "Too high rating"},
        {"topic": "ai", "rating": 3, "message": "Hi"},
        {"topic": "weather", "rating": 3, "message": "Unknown topic"},
    ],
)
def test_feedback_validation(payload):
    """Ratings are 1-5, messages need some substance, topics are fixed"""
    assert client.post("/support/feedback", json=payload).status_code == 422
    mock_ticket_repo.create.assert_not_called()


def test_submit_inquiry():
    """Inquiries keep the household's own subject"""
    response = client.post(
        "/support/inquiries",
        json={"topic": "estimates", "subject": "Estimate vs bill", "message": "My bill is lower than the estimate."},
    )

    assert response.status_code == 201
    assert response.json()["subject"] == "Estimate vs bill"
    assert response.json()["kind"] == "inquiry"


def test_inquiry_needs_subject_and_message():
    """Blank or very short inquiries are rejected"""
    response = client.post(
        "/support/inquiries", json={"topic": "other", "subject": "  ", "message": "short"}
    )

    assert response.status_code == 422


def test_too_many_messages_in_an_hour():
    """A household can't flood the team"""
    mock_ticket_repo.count_created_since.return_value = 5

    response = client.post(
        "/support/inquiries",
        json={"topic": "other", "subject": "Again", "message": "Sending another message."},
    )

    assert response.status_code == 429
    mock_ticket_repo.create.assert_not_called()


# --- Household: reading -----------------------------------------------------------


def test_household_lists_only_own_tickets():
    """The list is scoped to the signed-in household"""
    mock_ticket_repo.list_for_user.return_value = [make_ticket()]

    response = client.get("/support/tickets")

    assert response.status_code == 200
    assert response.json()[0]["id"] == "ticket-1"
    mock_ticket_repo.list_for_user.assert_called_once_with(household_user.id, 50)


def test_household_cannot_open_another_households_ticket():
    """Someone else's ticket looks like it doesn't exist"""
    mock_ticket_repo.get_for_user.return_value = None

    response = client.get("/support/tickets/someone-elses")

    assert response.status_code == 404
    mock_ticket_repo.get_for_user.assert_called_once_with("someone-elses", household_user.id)


def test_household_sees_reply_without_admin_details():
    """Replies show the admin's first name only, and opening marks them read"""
    mock_ticket_repo.get_for_user.return_value = make_ticket(
        replies=[TicketReply(id="r-1", author_id=admin_user.id, author_name="Ana", body="Your rate was outdated.")],
        has_unread_reply=True,
        status=TicketStatus.RESOLVED,
    )

    response = client.get("/support/tickets/ticket-1")

    assert response.status_code == 200
    reply = response.json()["replies"][0]
    assert reply == {"author_name": "Ana", "body": "Your rate was outdated.", "created_at": reply["created_at"]}
    assert response.json()["has_unread_reply"] is False
    assert "ana@watttipid.ph" not in response.text
    mock_ticket_repo.mark_read.assert_called_once_with("ticket-1", household_user.id)


# --- Admin --------------------------------------------------------------------------


def test_household_cannot_use_admin_support_routes():
    """The support queue is admin-only"""
    assert client.get("/admin/support/tickets").status_code == 403
    assert client.get("/admin/support/summary").status_code == 403
    assert client.post("/admin/support/tickets/ticket-1/replies", json={"body": "x"}).status_code == 403
    assert client.put("/admin/support/tickets/ticket-1/status", json={"status": "closed"}).status_code == 403
    mock_ticket_repo.add_reply.assert_not_called()


def test_admin_queue_filters_and_previews():
    """Filters become a query and long messages are shortened in the list"""
    current_user_holder["user"] = admin_user
    mock_ticket_repo.list_tickets.return_value = [make_ticket(message="x" * 300)]
    mock_ticket_repo.count.return_value = 1

    response = client.get("/admin/support/tickets?kind=inquiry&status=open&search=VECO&page=2&page_size=10")

    assert response.status_code == 200
    item = response.json()["items"][0]
    assert item["message_preview"].endswith("…")
    assert len(item["message_preview"]) <= 141
    query, skip, limit = mock_ticket_repo.list_tickets.call_args.args
    assert query["kind"] == "inquiry"
    assert query["status"] == "open"
    assert skip == 10 and limit == 10


def test_admin_reply_reaches_ticket_and_changes_status():
    """A reply is attached to that ticket, with the status change in its history"""
    current_user_holder["user"] = admin_user
    mock_ticket_repo.get_by_id.return_value = make_ticket()

    response = client.post(
        "/admin/support/tickets/ticket-1/replies",
        json={"body": "  Your rate was ₱12.50; VECO is now ₱12.35.  ", "status": "resolved"},
    )

    assert response.status_code == 201
    ticket_id, reply, new_status, event = mock_ticket_repo.add_reply.call_args.args
    assert ticket_id == "ticket-1"
    assert reply.body == "Your rate was ₱12.50; VECO is now ₱12.35."
    assert reply.author_name == "Ana"
    assert new_status == TicketStatus.RESOLVED
    assert (event.from_status, event.to_status) == (TicketStatus.OPEN, TicketStatus.RESOLVED)
    assert mock_audit_repo.record.call_args.args[1] == AuditCategory.SUPPORT


def test_admin_reply_without_status_change():
    """Replying alone doesn't touch the status or history"""
    current_user_holder["user"] = admin_user
    mock_ticket_repo.get_by_id.return_value = make_ticket()

    response = client.post("/admin/support/tickets/ticket-1/replies", json={"body": "Checking now."})

    assert response.status_code == 201
    _, _, new_status, event = mock_ticket_repo.add_reply.call_args.args
    assert new_status is None and event is None


def test_reply_to_missing_ticket_returns_404():
    """Unknown tickets return 404"""
    current_user_holder["user"] = admin_user
    mock_ticket_repo.get_by_id.return_value = None

    response = client.post("/admin/support/tickets/missing/replies", json={"body": "Hello"})

    assert response.status_code == 404
    mock_ticket_repo.add_reply.assert_not_called()


def test_status_change_is_kept_in_history():
    """Moving a ticket records who moved it from what to what"""
    current_user_holder["user"] = admin_user
    mock_ticket_repo.get_by_id.return_value = make_ticket(status=TicketStatus.IN_PROGRESS)

    response = client.put("/admin/support/tickets/ticket-1/status", json={"status": "closed"})

    assert response.status_code == 200
    ticket_id, new_status, event = mock_ticket_repo.set_status.call_args.args
    assert ticket_id == "ticket-1"
    assert new_status == TicketStatus.CLOSED
    assert event.from_status == TicketStatus.IN_PROGRESS
    assert event.actor_label == admin_user.email


def test_same_status_writes_nothing():
    """Choosing the current status is a no-op"""
    current_user_holder["user"] = admin_user
    mock_ticket_repo.get_by_id.return_value = make_ticket()

    response = client.put("/admin/support/tickets/ticket-1/status", json={"status": "open"})

    assert response.status_code == 200
    mock_ticket_repo.set_status.assert_not_called()
    mock_audit_repo.record.assert_not_called()


def test_summary():
    """Counts by status and kind, and the average rating"""
    current_user_holder["user"] = admin_user
    mock_ticket_repo.summary.return_value = {
        "by_status": {"open": 2, "in_progress": 1, "resolved": 3, "closed": 0},
        "by_kind": {"feedback": 4, "inquiry": 2},
        "average_rating": 4.25,
        "rated_feedback": 4,
    }

    response = client.get("/admin/support/summary")

    assert response.status_code == 200
    assert response.json()["average_rating"] == 4.25
    assert response.json()["by_status"]["open"] == 2


def test_deleting_an_account_removes_its_tickets():
    """Account deletion also removes the household's support history"""
    current_user_holder["user"] = admin_user
    mock_user_repo.get_by_id.return_value = UserInDB(
        id=household_user.id, email=household_user.email, first_name="Maria", last_name="Santos"
    )

    response = client.delete(f"/admin/users/{household_user.id}")

    assert response.status_code == 200
    mock_ticket_repo.delete_all_by_user.assert_called_once_with(household_user.id)


# --- Repository ---------------------------------------------------------------------


def test_queue_search_is_literal():
    """Search text is matched literally, not as a regular expression"""
    query = SupportTicketRepository.build_filter(None, None, "₱1,800 (VECO)")

    assert query["$or"][0]["subject"]["$regex"] == r"₱1,800\ \(VECO\)"


def test_repository_returns_utc_times():
    """Naive datetimes from MongoDB, including inside replies, come back as UTC"""
    naive = datetime(2026, 10, 21, 8, 0)
    doc = make_ticket().model_dump()
    doc.update({"created_at": naive, "updated_at": naive})
    doc["replies"] = [{"id": "r", "author_id": "a", "author_name": "Ana", "body": "Hi", "created_at": naive}]
    doc["history"] = [{"to_status": "open", "actor_id": "u", "actor_label": "m", "at": naive}]
    collection = MagicMock()
    collection.find_one.return_value = doc

    ticket = SupportTicketRepository(collection).get_by_id("ticket-1")

    assert ticket is not None
    assert ticket.created_at.tzinfo == timezone.utc
    assert ticket.replies[0].created_at.tzinfo == timezone.utc
    assert ticket.history[0].at.tzinfo == timezone.utc
