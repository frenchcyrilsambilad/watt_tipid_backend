"""
Tests for admin content management and published content endpoints
"""

# pylint: disable=wrong-import-position

from datetime import datetime, timezone, timedelta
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
from app.dependencies.repositories import get_content_item_repository
from app.schemas.auth import User
from app.database.models import (
    AnnouncementTone,
    ContentItemInDB,
    ContentType,
    UserRole,
)
from app.repositories.content_item import ContentItemRepository

mock_content_repo = MagicMock()

ADMIN_ID = "admin-uuid"
ITEM_ID = "item-uuid"
NOW = datetime.now(timezone.utc)

admin_user = User(
    id=ADMIN_ID,
    email="admin@watttipid.ph",
    first_name="Ana",
    last_name="Reyes",
    is_active=True,
    role=UserRole.ADMIN,
    barangay_city="Cebu City",
    created_at=NOW,
)
household_user = admin_user.model_copy(
    update={"id": "household-uuid", "role": UserRole.USER}
)

current_user_holder = {"user": admin_user}


async def mock_get_current_user():
    """Return whichever user the test has signed in"""
    return current_user_holder["user"]


def make_item(**overrides) -> ContentItemInDB:
    """Build a published tip with optional field overrides"""
    fields = {
        "id": ITEM_ID,
        "type": ContentType.TIP,
        "title": "Clean your aircon filter",
        "body": "A clogged filter makes the compressor work harder.",
        "category": "Cooling",
        "is_published": True,
        "created_by": ADMIN_ID,
        "updated_by": ADMIN_ID,
    }
    fields.update(overrides)
    return ContentItemInDB(**fields)


@pytest.fixture(autouse=True)
def setup_overrides():
    """Set overrides and reset mock calls before each test execution"""
    app.dependency_overrides[get_content_item_repository] = lambda: mock_content_repo
    app.dependency_overrides[get_current_user] = mock_get_current_user
    current_user_holder["user"] = admin_user
    mock_content_repo.reset_mock(return_value=True, side_effect=True)
    yield
    app.dependency_overrides.clear()
    pymongo.MongoClient = _original_mongo_client


client = TestClient(app)


def test_announcement_schedule_accepts_mixed_timestamp_offsets_without_crashing():
    from app.schemas.content import ContentItemCreate, ContentItemUpdate
    item = ContentItemCreate(type="announcement", title="Test", body="Test schedule",
                             starts_at="2026-10-21T00:00:00Z", ends_at="2026-10-22T00:00:00")
    assert item.starts_at.tzinfo is not None
    assert item.ends_at > item.starts_at
    updated = ContentItemUpdate(starts_at="2026-10-21T00:00:00")
    assert updated.starts_at.tzinfo is not None


# --- Access -----------------------------------------------------------------


def test_household_user_cannot_manage_content():
    """Household accounts get 403 on every admin content route"""
    current_user_holder["user"] = household_user

    assert client.get("/admin/content").status_code == 403
    assert client.post("/admin/content", json={}).status_code == 403
    assert client.put(f"/admin/content/{ITEM_ID}", json={}).status_code == 403
    assert client.delete(f"/admin/content/{ITEM_ID}").status_code == 403
    mock_content_repo.create.assert_not_called()
    mock_content_repo.delete.assert_not_called()


def test_published_content_is_public():
    """Visitors can read published FAQs without signing in"""
    app.dependency_overrides.pop(get_current_user)
    mock_content_repo.list_published.return_value = [
        make_item(type=ContentType.FAQ, title="Is WattTipid free?", body="Yes.")
    ]

    response = client.get("/content/faq")

    assert response.status_code == 200
    item = response.json()[0]
    assert item["title"] == "Is WattTipid free?"
    assert "is_published" not in item
    assert "created_by" not in item
    assert mock_content_repo.list_published.call_args.args[0] == ContentType.FAQ


def test_unknown_content_type_is_rejected():
    """Only tip, faq and announcement exist"""
    assert client.get("/content/recipes").status_code == 422


# --- Create -----------------------------------------------------------------


def test_create_tip_defaults_to_draft_and_drops_announcement_fields():
    """New tips are unpublished drafts; tone and dates are ignored for tips"""
    response = client.post(
        "/admin/content",
        json={
            "type": "tip",
            "title": "  Unplug idle chargers ",
            "body": "Chargers draw power even when nothing is connected.",
            "category": "Electronics",
            "tone": "warning",
            "starts_at": NOW.isoformat(),
        },
    )

    assert response.status_code == 201
    data = response.json()
    assert data["title"] == "Unplug idle chargers"
    assert data["is_published"] is False
    assert data["tone"] is None
    assert data["starts_at"] is None
    created = mock_content_repo.create.call_args.args[0]
    assert created.created_by == ADMIN_ID
    assert created.category == "Electronics"


def test_create_announcement_defaults_to_info_tone():
    """Announcements get the info style unless another is chosen"""
    response = client.post(
        "/admin/content",
        json={
            "type": "announcement",
            "title": "Scheduled maintenance",
            "body": "WattTipid will be offline Sunday 2-4 AM.",
            "category": "Ignored",
        },
    )

    assert response.status_code == 201
    assert response.json()["tone"] == "info"
    assert response.json()["category"] is None


def test_create_announcement_rejects_end_before_start():
    """An announcement can't end before it starts"""
    response = client.post(
        "/admin/content",
        json={
            "type": "announcement",
            "title": "Rate change",
            "body": "New Meralco rates apply this month.",
            "starts_at": NOW.isoformat(),
            "ends_at": (NOW - timedelta(hours=1)).isoformat(),
        },
    )

    assert response.status_code == 422
    mock_content_repo.create.assert_not_called()


def test_create_rejects_overlong_announcement_and_blank_title():
    """Per-type length limits and blank text are rejected"""
    too_long = client.post(
        "/admin/content",
        json={"type": "announcement", "title": "Hi", "body": "x" * 501},
    )
    blank = client.post(
        "/admin/content", json={"type": "faq", "title": "   ", "body": "Answer"}
    )

    assert too_long.status_code == 422
    assert blank.status_code == 422
    mock_content_repo.create.assert_not_called()


# --- Update -----------------------------------------------------------------


def test_publish_toggle_updates_only_that_item():
    """Publishing keeps the other fields and records who changed it"""
    mock_content_repo.get_by_id.side_effect = [
        make_item(is_published=False),
        make_item(is_published=True),
    ]

    response = client.put(f"/admin/content/{ITEM_ID}", json={"is_published": True})

    assert response.status_code == 200
    assert response.json()["is_published"] is True
    item_id, changes = mock_content_repo.update.call_args.args
    assert item_id == ITEM_ID
    assert changes["is_published"] is True
    assert changes["title"] == "Clean your aircon filter"
    assert changes["updated_by"] == ADMIN_ID


def test_update_rechecks_announcement_window():
    """Edits are validated against the item's existing values"""
    mock_content_repo.get_by_id.return_value = make_item(
        type=ContentType.ANNOUNCEMENT,
        category=None,
        tone=AnnouncementTone.INFO,
        starts_at=NOW,
    )

    response = client.put(
        f"/admin/content/{ITEM_ID}",
        json={"ends_at": (NOW - timedelta(days=1)).isoformat()},
    )

    assert response.status_code == 422
    assert response.json()["detail"] == "The end time must be after the start time"
    mock_content_repo.update.assert_not_called()


def test_update_can_clear_end_time():
    """Sending null removes an announcement's end time"""
    announcement = make_item(
        type=ContentType.ANNOUNCEMENT,
        category=None,
        tone=AnnouncementTone.WARNING,
        ends_at=NOW + timedelta(days=1),
    )
    mock_content_repo.get_by_id.side_effect = [
        announcement,
        announcement.model_copy(update={"ends_at": None}),
    ]

    response = client.put(f"/admin/content/{ITEM_ID}", json={"ends_at": None})

    assert response.status_code == 200
    assert mock_content_repo.update.call_args.args[1]["ends_at"] is None
    assert mock_content_repo.update.call_args.args[1]["tone"] == AnnouncementTone.WARNING


def test_update_missing_item_returns_404():
    """Editing unknown content returns 404"""
    mock_content_repo.get_by_id.return_value = None

    response = client.put("/admin/content/missing", json={"title": "New"})

    assert response.status_code == 404


# --- Delete and summary -----------------------------------------------------


def test_delete_content():
    """Admins can delete content"""
    mock_content_repo.get_by_id.return_value = make_item()

    response = client.delete(f"/admin/content/{ITEM_ID}")

    assert response.status_code == 200
    mock_content_repo.delete.assert_called_once_with(ITEM_ID)


def test_delete_missing_content_returns_404():
    """Deleting unknown content returns 404"""
    mock_content_repo.get_by_id.return_value = None

    assert client.delete("/admin/content/missing").status_code == 404
    mock_content_repo.delete.assert_not_called()


def test_summary_counts():
    """The dashboard sees totals and published counts per type"""
    mock_content_repo.count_by_type.return_value = {
        "tip": {"total": 4, "published": 3},
        "faq": {"total": 2, "published": 2},
        "announcement": {"total": 1, "published": 0},
    }

    response = client.get("/admin/content/summary")

    assert response.status_code == 200
    assert response.json()["tip"] == {"total": 4, "published": 3}


# --- Repository -------------------------------------------------------------


def test_published_announcements_respect_time_window():
    """Only announcements that have started and not ended are returned"""
    collection = MagicMock()
    collection.find.return_value.sort.return_value.limit.return_value = []
    repo = ContentItemRepository(collection)

    repo.list_published(ContentType.ANNOUNCEMENT, NOW, 50)

    query = collection.find.call_args.args[0]
    assert query["is_published"] is True
    assert {"starts_at": {"$lte": NOW}} in query["$and"][0]["$or"]
    assert {"ends_at": {"$gt": NOW}} in query["$and"][1]["$or"]


def test_published_tips_ignore_time_window():
    """Tips and FAQs have no schedule"""
    collection = MagicMock()
    collection.find.return_value.sort.return_value.limit.return_value = []
    repo = ContentItemRepository(collection)

    repo.list_published(ContentType.TIP, NOW, 50)

    assert "$and" not in collection.find.call_args.args[0]


def test_repository_marks_stored_times_as_utc():
    """Naive datetimes from MongoDB are returned as UTC"""
    collection = MagicMock()
    naive = datetime(2026, 10, 21, 8, 0, 0)
    collection.find_one.return_value = make_item(ends_at=naive).model_dump() | {
        "ends_at": naive,
        "created_at": naive,
    }
    repo = ContentItemRepository(collection)

    item = repo.get_by_id(ITEM_ID)

    assert item is not None
    assert item.ends_at == naive.replace(tzinfo=timezone.utc)
    assert item.created_at.tzinfo == timezone.utc
