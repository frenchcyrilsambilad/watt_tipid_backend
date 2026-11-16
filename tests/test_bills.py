"""
Tests for AI bill reading, saved bills and month-to-month comparison
"""

# pylint: disable=wrong-import-position

from datetime import date, datetime, timezone
from unittest.mock import AsyncMock, MagicMock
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

redis_client = app.database.redis.redis_client

from app.main import app
from app.dependencies.auth import get_current_user
from app.dependencies.repositories import (
    get_bill_repository,
    get_monthly_energy_repository,
    get_user_repository,
    get_system_settings_repository,
)
from app.dependencies.services import get_bill_extractor
from app.schemas.auth import User
from app.schemas.household import HouseholdProfile
from app.database.models import BillInDB, BillSource, SystemSettingsInDB, UserInDB
from app.services.bill_extractor import BillReaderUnavailable, BillReading
from app.services.bill_service import MAX_UPLOAD_BYTES, sniff_file_type

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
PDF = b"%PDF-1.7\n" + b"\x00" * 64

mock_bill_repo = MagicMock()
mock_energy_repo = MagicMock()
mock_user_repo = MagicMock()
mock_settings_repo = MagicMock()
fake_extractor = MagicMock()
fake_extractor.read = AsyncMock()

NOW = datetime.now(timezone.utc)
household = User(
    id="household-uuid",
    email="maria@watttipid.ph",
    first_name="Maria",
    last_name="Santos",
    is_active=True,
    barangay_city="Cebu City",
    created_at=NOW,
)
SAMPLE_READING = BillReading(
    is_electricity_bill=True,
    provider="VISAYAN ELECTRIC COMPANY, INC. (VECO)",
    billing_period_start=date(2026, 9, 15),
    billing_period_end=date(2026, 10, 14),
    kwh_used=213,
    amount_due_php=2948.37,
    due_date=date(2026, 10, 26),
)


async def mock_get_current_user():
    """Signed in as Maria"""
    return household


def make_bill(month: str, kwh: float, amount: float, bill_id: str = "") -> BillInDB:
    """A saved bill whose period ends in the given month"""
    return BillInDB(
        id=bill_id or f"bill-{month}",
        user_id=household.id,
        provider="Visayan Electric (VECO)",
        billing_period_start=f"{month}-01",
        billing_period_end=f"{month}-28",
        billing_month=month,
        kwh=kwh,
        amount_due_php=amount,
        due_date=f"{month}-28",
        source=BillSource.SCANNED,
    )


@pytest.fixture(autouse=True)
def setup_overrides():
    """Set overrides and reset mocks before each test"""
    app.dependency_overrides[get_bill_repository] = lambda: mock_bill_repo
    app.dependency_overrides[get_monthly_energy_repository] = lambda: mock_energy_repo
    app.dependency_overrides[get_user_repository] = lambda: mock_user_repo
    app.dependency_overrides[get_system_settings_repository] = lambda: mock_settings_repo
    app.dependency_overrides[get_bill_extractor] = lambda: fake_extractor
    app.dependency_overrides[get_current_user] = mock_get_current_user
    for mock in (mock_bill_repo, mock_energy_repo, mock_user_repo, mock_settings_repo):
        mock.reset_mock(return_value=True, side_effect=True)
    fake_extractor.read.reset_mock(return_value=True, side_effect=True)
    fake_extractor.read.return_value = SAMPLE_READING
    mock_settings_repo.get.return_value = SystemSettingsInDB()
    mock_user_repo.get_by_id.return_value = None
    mock_bill_repo.get_by_month.return_value = None
    mock_bill_repo.get_for_user.return_value = None
    mock_bill_repo.list_for_user.return_value = []
    redis_client.get.side_effect = None
    redis_client.get.return_value = None
    redis_client.incr.reset_mock()
    redis_client.incr.return_value = 1
    yield
    app.dependency_overrides.clear()
    pymongo.MongoClient = _original_mongo_client


client = TestClient(app)


def upload(content: bytes, name: str = "bill.png", content_type: str = "image/png"):
    """POST a file to the bill reader"""
    return client.post("/bills/extract", files={"file": (name, content, content_type)})


# --- Reading a bill ---------------------------------------------------------------


def test_bill_routes_need_sign_in():
    """Bills are private to signed-in households"""
    app.dependency_overrides.pop(get_current_user)

    assert client.get("/bills").status_code == 401
    assert upload(PNG).status_code == 401
    fake_extractor.read.assert_not_called()


def test_extract_reads_all_fields():
    """A clear bill fills every field, with nothing missing or unclear"""
    response = upload(PNG)

    assert response.status_code == 200
    assert response.json() == {
        "provider": "VISAYAN ELECTRIC COMPANY, INC. (VECO)",
        "billing_period_start": "2026-09-15",
        "billing_period_end": "2026-10-14",
        "kwh": 213.0,
        "amount_due_php": 2948.37,
        "due_date": "2026-10-26",
        "missing_fields": [],
        "unclear_fields": [],
        "provider_from_profile": False,
        "billing_days": None,
        "review_warnings": [],
    }
    content, mime = fake_extractor.read.call_args.args
    assert content == PNG
    assert mime == "image/png"
    mock_bill_repo.create.assert_not_called()  # reading never saves


def test_extract_reports_missing_and_unclear_fields():
    """Fields the AI couldn't read must be entered; unsure ones are flagged"""
    fake_extractor.read.return_value = SAMPLE_READING.model_copy(
        update={"due_date": None, "kwh_used": 0, "unclear_fields": ["amount_due_php", "kwh_used", "bogus"]}
    )

    data = upload(PNG).json()

    assert data["missing_fields"] == ["kwh", "due_date"]
    assert data["unclear_fields"] == ["amount_due_php"]


def test_missing_provider_falls_back_to_household_profile():
    """The provider from My Household is used, and marked for checking"""
    fake_extractor.read.return_value = SAMPLE_READING.model_copy(update={"provider": None})
    mock_user_repo.get_by_id.return_value = UserInDB(
        id=household.id,
        email=household.email,
        first_name="Maria",
        last_name="Santos",
        household_profile=HouseholdProfile(
            barangay="Labangon",
            city="Cebu City",
            home_type="house",
            member_count=4,
            electricity_provider_id="visayan_electric",
            electricity_provider_other_name=None,
            updated_at=NOW,
        ),
    )

    data = upload(PNG).json()

    assert data["provider"] == "Visayan Electric (VECO)"
    assert data["provider_from_profile"] is True
    assert "provider" in data["unclear_fields"]


def test_not_a_bill_is_rejected():
    """A photo that isn't an electricity bill gets a clear message"""
    fake_extractor.read.return_value = BillReading(is_electricity_bill=False)

    response = upload(PNG)

    assert response.status_code == 422
    assert "doesn't look like an electricity bill" in response.json()["detail"]


def test_unreadable_bill_is_rejected():
    """A bill with no readable details asks for a better photo"""
    fake_extractor.read.return_value = BillReading(is_electricity_bill=True, provider="VECO")

    response = upload(PNG)

    assert response.status_code == 422
    assert "couldn't read the details" in response.json()["detail"]


def test_pdf_is_accepted():
    """PDF bills are read too"""
    assert upload(PDF, "bill.pdf", "application/pdf").status_code == 200
    assert fake_extractor.read.call_args.args[1] == "application/pdf"


@pytest.mark.parametrize(
    "content, expected",
    [
        (b"", 400),
        (b"just some text pretending to be an image", 415),
        (b"\x89PNG\r\n\x1a\n" + b"\x00" * MAX_UPLOAD_BYTES, 413),
    ],
    ids=["empty", "disguised", "oversized"],
)
def test_invalid_files_are_rejected_before_reading(content, expected):
    """Empty, disguised and oversized files never reach the AI"""
    assert upload(content).status_code == expected
    fake_extractor.read.assert_not_called()


def test_reader_outage_is_reported():
    """If the AI is down, the household is told to retry or type the details"""
    fake_extractor.read.side_effect = BillReaderUnavailable("timeout")

    response = upload(PNG)

    assert response.status_code == 503
    assert "enter the details yourself" in response.json()["detail"]


def test_scan_limit_per_hour():
    """At most 10 scans per household per hour"""
    redis_client.incr.return_value = 11

    response = upload(PNG)

    assert response.status_code == 429
    fake_extractor.read.assert_not_called()


def test_ai_switch_blocks_scanning():
    """When admins turn AI off, scanning is unavailable (typing a bill still works)"""
    mock_settings_repo.get.return_value = SystemSettingsInDB(ai_features_enabled=False)

    assert upload(PNG).status_code == 503
    fake_extractor.read.assert_not_called()


# --- Saving and listing bills -------------------------------------------------------

REVIEWED = {
    "provider": "  Visayan Electric (VECO) ",
    "billing_period_start": "2026-09-15",
    "billing_period_end": "2026-10-14",
    "kwh": 210,
    "amount_due_php": 2948.37,
    "due_date": "2026-10-26",
    "source": "scanned",
    "edited_fields": ["kwh"],
}


def test_save_bill_updates_monthly_history():
    """A saved bill is stored and becomes that month's dashboard record"""
    mock_bill_repo.list_for_user.return_value = [make_bill("2026-09", 200, 2600)]

    response = client.post("/bills", json=REVIEWED)

    assert response.status_code == 201
    data = response.json()
    assert data["billing_month"] == "2026-10"
    assert data["provider"] == "Visayan Electric (VECO)"
    assert data["edited_fields"] == ["kwh"]
    assert data["effective_rate_php_kwh"] == 14.04
    assert data["comparison"]["previous_month"] == "2026-09"
    assert data["comparison"]["kwh_change"] == 10
    assert data["comparison"]["kwh_change_percent"] == 5.0
    stored = mock_bill_repo.create.call_args.args[0]
    assert stored.user_id == household.id
    kwargs = mock_energy_repo.upsert_trend.call_args.kwargs
    assert (kwargs["user_id"], kwargs["month"], kwargs["kwh"], kwargs["cost_php"]) == (
        household.id, "2026-10", 210, 2948.37,
    )


def test_same_month_needs_confirmation_to_replace():
    """A second bill for the same month isn't silently overwritten"""
    mock_bill_repo.get_by_month.return_value = make_bill("2026-10", 199, 2700, "existing-bill")

    response = client.post("/bills", json=REVIEWED)

    assert response.status_code == 409
    assert response.json()["detail"]["existing_bill_id"] == "existing-bill"
    mock_bill_repo.create.assert_not_called()
    mock_energy_repo.upsert_trend.assert_not_called()


def test_replace_existing_month():
    """Confirmed replacements update the same bill instead of adding a duplicate"""
    mock_bill_repo.get_by_month.return_value = make_bill("2026-10", 199, 2700, "existing-bill")

    response = client.post("/bills", json={**REVIEWED, "replace_existing": True})

    assert response.status_code == 201
    assert response.json()["id"] == "existing-bill"
    assert mock_bill_repo.replace.call_args.args[0] == "existing-bill"
    mock_bill_repo.create.assert_not_called()


def test_concurrent_month_save_still_requires_confirmation():
    """A racing insert returns the same confirmation flow, without overwriting history."""
    from pymongo.errors import DuplicateKeyError

    existing = make_bill("2026-10", 199, 2700, "concurrent-bill")
    mock_bill_repo.get_by_month.side_effect = [None, existing]
    mock_bill_repo.create.side_effect = DuplicateKeyError("same household and month")

    response = client.post("/bills", json=REVIEWED)

    assert response.status_code == 409
    assert response.json()["detail"]["existing_bill_id"] == "concurrent-bill"
    mock_bill_repo.replace.assert_not_called()
    mock_energy_repo.upsert_trend.assert_not_called()


@pytest.mark.parametrize(
    "changes",
    [
        {"billing_period_end": "2026-09-01"},
        {"billing_period_start": "2026-07-01"},
        {"due_date": "2026-09-01"},
        {"kwh": 0},
        {"provider": "   "},
    ],
)
def test_save_validates_bill_details(changes):
    """Impossible periods, due dates, kWh or a blank provider are rejected"""
    response = client.post("/bills", json={**REVIEWED, **changes})

    assert response.status_code == 422
    mock_bill_repo.create.assert_not_called()


def test_manual_bills_record_no_edits():
    """Typed-in bills have nothing to mark as corrected"""
    response = client.post("/bills", json={**REVIEWED, "source": "manual"})

    assert response.status_code == 201
    assert response.json()["edited_fields"] == []


def test_list_compares_each_bill_with_the_one_before():
    """Bills come back newest first, each compared with the previous month"""
    mock_bill_repo.list_for_user.return_value = [
        make_bill("2026-10", 180, 2340),
        make_bill("2026-09", 200, 2600),
        make_bill("2026-08", 200, 2500),
    ]

    bills = client.get("/bills").json()

    assert [b["billing_month"] for b in bills] == ["2026-10", "2026-09", "2026-08"]
    assert bills[0]["comparison"]["kwh_change_percent"] == -10.0
    assert bills[0]["comparison"]["amount_change_php"] == -260
    assert bills[1]["comparison"]["amount_change_percent"] == 4.0
    assert bills[2]["comparison"] is None
    mock_bill_repo.list_for_user.assert_called_with(household.id)


def test_cannot_delete_another_households_bill():
    """Deleting is scoped to the signed-in household"""
    mock_bill_repo.delete_for_user.return_value = False

    response = client.delete("/bills/someone-elses-bill")

    assert response.status_code == 404
    mock_bill_repo.get_for_user.assert_called_once_with("someone-elses-bill", household.id)
    mock_bill_repo.delete_for_user.assert_not_called()


# --- File type detection --------------------------------------------------------------


@pytest.mark.parametrize(
    "content, expected",
    [
        (b"\xff\xd8\xff\xe0rest", "image/jpeg"),
        (PNG, "image/png"),
        (b"RIFF\x00\x00\x00\x00WEBPVP8 ", "image/webp"),
        (b"\x00\x00\x00\x18ftypheic", "image/heic"),
        (PDF, "application/pdf"),
        (b"<html>not a bill</html>", None),
    ],
)
def test_sniff_file_type(content, expected):
    """The real file type comes from its contents, not its name"""
    assert sniff_file_type(content) == expected


def test_gemini_adapter_sends_inline_file_and_closes_client():
    """Exercise the real adapter without a provider request or credentials."""
    import asyncio
    from types import SimpleNamespace
    from unittest.mock import patch
    from app.services.bill_extractor import BillExtractor

    aio = MagicMock()
    aio.__aenter__ = AsyncMock(return_value=aio)
    aio.__aexit__ = AsyncMock(return_value=None)
    aio.models.generate_content = AsyncMock(return_value=SimpleNamespace(parsed=SAMPLE_READING))
    with patch('app.services.bill_extractor.genai.Client', return_value=SimpleNamespace(aio=aio)):
        result = asyncio.run(BillExtractor('synthetic-key', 'synthetic-model').read(PNG, 'image/png'))
    assert result == SAMPLE_READING
    args = aio.models.generate_content.call_args.kwargs
    assert args['contents'][0].inline_data.data == PNG
    assert args['contents'][0].inline_data.mime_type == 'image/png'
    assert args['config'].response_schema is BillReading
    aio.__aexit__.assert_awaited_once()


def test_gemini_adapter_closes_client_on_failure():
    """An unavailable reader releases its connection and returns a controlled error."""
    import asyncio
    from types import SimpleNamespace
    from unittest.mock import patch
    from app.services.bill_extractor import BillExtractor

    aio = MagicMock()
    aio.__aenter__ = AsyncMock(return_value=aio)
    aio.__aexit__ = AsyncMock(return_value=None)
    aio.models.generate_content = AsyncMock(side_effect=TimeoutError('Synthetic timeout'))
    with patch('app.services.bill_extractor.genai.Client', return_value=SimpleNamespace(aio=aio)):
        with pytest.raises(BillReaderUnavailable):
            asyncio.run(BillExtractor('synthetic-key', 'synthetic-model').read(PNG, 'image/png'))
    aio.__aexit__.assert_awaited_once()


@pytest.mark.parametrize("status, expected_attempts", [(503, 2), (403, 1)])
def test_gemini_adapter_retries_only_the_transient_provider_error(monkeypatch, status, expected_attempts):
    import asyncio
    import httpx
    from app.services import bill_extractor

    requests = []
    real_client = bill_extractor.genai.Client

    def respond(request):
        requests.append(request)
        if len(requests) == 1:
            return httpx.Response(status, json={"error": {"code": status, "message": "Synthetic error"}})
        return httpx.Response(200, json={"candidates": [{"content": {"parts": [
            {"text": SAMPLE_READING.model_dump_json()},
        ]}}]})

    def client_with_mock_transport(*, api_key, http_options):
        http_options.httpx_async_client = httpx.AsyncClient(transport=httpx.MockTransport(respond))
        if http_options.retry_options:
            http_options.retry_options.max_delay = 0.01
        return real_client(api_key=api_key, http_options=http_options)

    monkeypatch.setattr(bill_extractor.genai, "Client", client_with_mock_transport)
    extractor = bill_extractor.BillExtractor("synthetic-key", "synthetic-model")
    if status == 503:
        assert asyncio.run(extractor.read(PNG, "image/png")) == SAMPLE_READING
    else:
        with pytest.raises(BillReaderUnavailable):
            asyncio.run(extractor.read(PNG, "image/png"))
    assert len(requests) == expected_attempts
