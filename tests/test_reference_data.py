"""
Tests for admin reference data (appliance presets, electricity rates) and household data maintenance
"""

# pylint: disable=wrong-import-position

from datetime import date, datetime, timezone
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
import app.services.reference_data_service as reference_module
from app.dependencies.auth import get_current_user
from app.dependencies.repositories import (
    get_appliance_preset_repository,
    get_electricity_rate_repository,
    get_user_repository,
    get_appliance_repository,
    get_monthly_energy_repository,
    get_saving_tip_repository,
)
from app.schemas.auth import User
from app.database.models import (
    ApplianceInDB,
    AppliancePresetInDB,
    ElectricityRateInDB,
    MonthlyEnergyInDB,
    UserInDB,
    UserRole,
    UserSettings,
)

mock_preset_repo = MagicMock()
mock_rate_repo = MagicMock()
mock_user_repo = MagicMock()
mock_appliance_repo = MagicMock()
mock_energy_repo = MagicMock()
mock_tip_repo = MagicMock()

ADMIN_ID = "admin-uuid"
HOUSEHOLD_ID = "household-uuid"
NOW = datetime.now(timezone.utc)
TODAY = date(2026, 10, 21)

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
household_user = admin_user.model_copy(update={"id": HOUSEHOLD_ID, "role": UserRole.USER})
current_user_holder = {"user": admin_user}


async def mock_get_current_user():
    """Return whichever user the test has signed in"""
    return current_user_holder["user"]


def make_preset(**overrides) -> AppliancePresetInDB:
    """Build an appliance preset"""
    fields = {
        "id": "preset-1",
        "name": "Inverter aircon 1HP",
        "category": "Cooling",
        "wattage_watts": 1000,
        "daily_usage_hours": 8,
        "created_by": ADMIN_ID,
        "updated_by": ADMIN_ID,
    }
    fields.update(overrides)
    return AppliancePresetInDB(**fields)


def make_rate(rate_id: str, effective_from: str, provider="VECO", value=12.0) -> ElectricityRateInDB:
    """Build an electricity rate record"""
    return ElectricityRateInDB(
        id=rate_id,
        provider=provider,
        rate_php_per_kwh=value,
        effective_from=effective_from,
        created_by=ADMIN_ID,
        updated_by=ADMIN_ID,
    )


def make_household_db() -> UserInDB:
    """Build the household's user document"""
    return UserInDB(
        id=HOUSEHOLD_ID,
        email="maria@watttipid.ph",
        password="hash",
        first_name="Maria",
        last_name="Santos",
        barangay_city="Cebu City",
        settings=UserSettings(electricity_rate_php_kwh=13.0),
    )


@pytest.fixture(autouse=True)
def setup_overrides(monkeypatch):
    """Set overrides, pin today's date and reset mocks before each test"""
    app.dependency_overrides[get_appliance_preset_repository] = lambda: mock_preset_repo
    app.dependency_overrides[get_electricity_rate_repository] = lambda: mock_rate_repo
    app.dependency_overrides[get_user_repository] = lambda: mock_user_repo
    app.dependency_overrides[get_appliance_repository] = lambda: mock_appliance_repo
    app.dependency_overrides[get_monthly_energy_repository] = lambda: mock_energy_repo
    app.dependency_overrides[get_saving_tip_repository] = lambda: mock_tip_repo
    app.dependency_overrides[get_current_user] = mock_get_current_user
    current_user_holder["user"] = admin_user
    monkeypatch.setattr(reference_module, "today_in_ph", lambda: TODAY)
    for repo in (
        mock_preset_repo,
        mock_rate_repo,
        mock_user_repo,
        mock_appliance_repo,
        mock_energy_repo,
        mock_tip_repo,
    ):
        repo.reset_mock(return_value=True, side_effect=True)
    yield
    app.dependency_overrides.clear()
    pymongo.MongoClient = _original_mongo_client


client = TestClient(app)


# --- Access -----------------------------------------------------------------


def test_household_cannot_use_admin_reference_or_household_routes():
    """Household accounts get 403 on every admin route in this module"""
    current_user_holder["user"] = household_user

    assert client.get("/admin/reference/appliance-presets").status_code == 403
    assert client.post("/admin/reference/rates", json={}).status_code == 403
    assert client.get(f"/admin/users/{HOUSEHOLD_ID}/household").status_code == 403
    assert (
        client.put(f"/admin/users/{HOUSEHOLD_ID}/monthly-energy/2026-09", json={"kwh": 1}).status_code
        == 403
    )
    mock_rate_repo.create.assert_not_called()
    mock_energy_repo.upsert_trend.assert_not_called()


def test_households_see_only_active_presets():
    """The household picker lists active presets only"""
    current_user_holder["user"] = household_user
    mock_preset_repo.list_presets.return_value = [make_preset()]

    response = client.get("/reference/appliance-presets")

    assert response.status_code == 200
    assert response.json()[0]["monthly_kwh"] == 240
    mock_preset_repo.list_presets.assert_called_once_with(active_only=True)


# --- Appliance presets ------------------------------------------------------


def test_create_preset():
    """Admins can add a preset; its monthly kWh is calculated"""
    mock_preset_repo.get_by_name.return_value = None

    response = client.post(
        "/admin/reference/appliance-presets",
        json={
            "name": "  Electric fan ",
            "category": "Cooling",
            "wattage_watts": 50,
            "daily_usage_hours": 10,
        },
    )

    assert response.status_code == 201
    assert response.json()["name"] == "Electric fan"
    assert response.json()["monthly_kwh"] == 15
    assert mock_preset_repo.create.call_args.args[0].created_by == ADMIN_ID


def test_create_preset_rejects_duplicate_name():
    """Preset names are unique, ignoring case"""
    mock_preset_repo.get_by_name.return_value = make_preset(name="Electric Fan")

    response = client.post(
        "/admin/reference/appliance-presets",
        json={"name": "electric fan", "category": "Cooling", "wattage_watts": 50, "daily_usage_hours": 10},
    )

    assert response.status_code == 400
    mock_preset_repo.create.assert_not_called()


@pytest.mark.parametrize(
    "overrides",
    [
        {"category": "Garage"},
        {"wattage_watts": 0},
        {"daily_usage_hours": 25},
        {"name": "   "},
    ],
)
def test_create_preset_validates_input(overrides):
    """Unknown categories, impossible wattage or hours and blank names are rejected"""
    payload = {"name": "Rice cooker", "category": "Kitchen", "wattage_watts": 700, "daily_usage_hours": 1}
    payload.update(overrides)

    response = client.post("/admin/reference/appliance-presets", json=payload)

    assert response.status_code == 422
    mock_preset_repo.create.assert_not_called()


def test_rename_preset_to_taken_name_fails():
    """Renaming can't create a duplicate"""
    mock_preset_repo.get_by_id.return_value = make_preset()
    mock_preset_repo.get_by_name.return_value = make_preset(id="preset-2", name="Electric fan")

    response = client.put(
        "/admin/reference/appliance-presets/preset-1", json={"name": "Electric fan"}
    )

    assert response.status_code == 400
    mock_preset_repo.update.assert_not_called()


def test_hide_preset():
    """Admins can hide a preset from households without deleting it"""
    mock_preset_repo.get_by_id.side_effect = [make_preset(), make_preset(is_active=False)]

    response = client.put(
        "/admin/reference/appliance-presets/preset-1", json={"is_active": False}
    )

    assert response.status_code == 200
    assert response.json()["is_active"] is False
    assert mock_preset_repo.update.call_args.args[1]["is_active"] is False


def test_delete_missing_preset_returns_404():
    """Deleting an unknown preset returns 404"""
    mock_preset_repo.get_by_id.return_value = None

    assert client.delete("/admin/reference/appliance-presets/missing").status_code == 404


# --- Electricity rates ------------------------------------------------------

RATE_HISTORY = [
    make_rate("upcoming", "2026-11-01", value=12.8),
    make_rate("current", "2026-09-01", value=12.3),
    make_rate("past", "2026-06-01", value=11.9),
]


def test_rate_history_has_periods_and_statuses():
    """Each rate runs until the day before the provider's next rate"""
    mock_rate_repo.list_rates.return_value = RATE_HISTORY

    response = client.get("/admin/reference/rates")

    assert response.status_code == 200
    rates = {r["id"]: r for r in response.json()}
    assert rates["upcoming"]["status"] == "upcoming"
    assert rates["upcoming"]["effective_to"] is None
    assert rates["current"]["status"] == "current"
    assert rates["current"]["effective_to"] == "2026-10-31"
    assert rates["past"]["status"] == "past"
    assert rates["past"]["effective_to"] == "2026-08-31"
    assert rates["past"]["unit"] == "PHP/kWh"


def test_current_rates_for_households():
    """Households get today's rate for each provider"""
    current_user_holder["user"] = household_user
    mock_rate_repo.list_rates.return_value = RATE_HISTORY + [
        make_rate("meralco", "2026-10-01", provider="Meralco", value=13.5)
    ]

    response = client.get("/reference/rates/current")

    assert response.status_code == 200
    assert {(r["provider"], r["rate_php_per_kwh"]) for r in response.json()} == {
        ("VECO", 12.3),
        ("Meralco", 13.5),
    }


def test_create_rate_reuses_provider_spelling():
    """'veco' is stored as the existing 'VECO' so history stays together"""
    mock_rate_repo.find_provider_name.return_value = "VECO"
    mock_rate_repo.exists.return_value = False
    # The saved list contains whatever the service just created
    mock_rate_repo.list_rates.side_effect = lambda: [
        mock_rate_repo.create.call_args.args[0]
    ]

    response = client.post(
        "/admin/reference/rates",
        json={"provider": "veco", "rate_php_per_kwh": 13.1, "effective_from": "2026-12-01"},
    )

    assert response.status_code == 201
    assert mock_rate_repo.create.call_args.args[0].provider == "VECO"


def test_create_rate_rejects_duplicate_start_date():
    """A provider can't have two rates starting the same day"""
    mock_rate_repo.find_provider_name.return_value = "VECO"
    mock_rate_repo.exists.return_value = True

    response = client.post(
        "/admin/reference/rates",
        json={"provider": "VECO", "rate_php_per_kwh": 13.1, "effective_from": "2026-09-01"},
    )

    assert response.status_code == 400
    mock_rate_repo.create.assert_not_called()


def test_create_rate_rejects_non_positive_value():
    """Rates must be above zero"""
    response = client.post(
        "/admin/reference/rates",
        json={"provider": "VECO", "rate_php_per_kwh": 0, "effective_from": "2026-12-01"},
    )

    assert response.status_code == 422


def test_rate_in_effect_cannot_change_value():
    """History is kept: a started rate's value and date are locked"""
    mock_rate_repo.get_by_id.return_value = RATE_HISTORY[1]

    response = client.put("/admin/reference/rates/current", json={"rate_php_per_kwh": 99})

    assert response.status_code == 400
    mock_rate_repo.update.assert_not_called()


def test_rate_in_effect_can_change_notes():
    """Notes can still be corrected on a started rate"""
    mock_rate_repo.get_by_id.return_value = RATE_HISTORY[1]
    mock_rate_repo.list_rates.return_value = RATE_HISTORY

    response = client.put(
        "/admin/reference/rates/current", json={"notes": "VECO advisory, Sept 2026"}
    )

    assert response.status_code == 200
    assert mock_rate_repo.update.call_args.args[1]["notes"] == "VECO advisory, Sept 2026"


def test_only_upcoming_rates_can_be_deleted():
    """Started rates stay; upcoming rates can be withdrawn"""
    mock_rate_repo.get_by_id.return_value = RATE_HISTORY[2]
    assert client.delete("/admin/reference/rates/past").status_code == 400
    mock_rate_repo.delete.assert_not_called()

    mock_rate_repo.get_by_id.return_value = RATE_HISTORY[0]
    assert client.delete("/admin/reference/rates/upcoming").status_code == 200
    mock_rate_repo.delete.assert_called_once_with("upcoming")


# --- Household data ---------------------------------------------------------


def make_appliance(**overrides) -> ApplianceInDB:
    """Build one of the household's appliances"""
    fields = {
        "id": "appliance-1",
        "user_id": HOUSEHOLD_ID,
        "name": "Refrigerator",
        "category": "Kitchen",
        "wattage_watts": 150,
        "daily_usage_hours": 24,
        "created_at": NOW,
        "updated_at": NOW,
    }
    fields.update(overrides)
    return ApplianceInDB(**fields)


def test_get_household_data():
    """Admins see the household's appliances and bill history, without credentials"""
    mock_user_repo.get_by_id.return_value = make_household_db()
    mock_appliance_repo.get_user_appliances.return_value = [make_appliance()]
    mock_energy_repo.get_user_trends.return_value = [
        MonthlyEnergyInDB(user_id=HOUSEHOLD_ID, month="2026-09", kwh=210, cost_php=2730, rate_php_kwh=13.0)
    ]

    response = client.get(f"/admin/users/{HOUSEHOLD_ID}/household")

    assert response.status_code == 200
    data = response.json()
    assert "password" not in data["user"]
    assert data["electricity_rate_php_kwh"] == 13.0
    assert data["appliances"][0]["monthly_kwh"] == 108
    assert data["monthly_energy"][0]["month"] == "2026-09"
    mock_appliance_repo.get_user_appliances.assert_called_once_with(HOUSEHOLD_ID)


def test_household_of_unknown_user_returns_404():
    """Unknown users return 404"""
    mock_user_repo.get_by_id.return_value = None

    assert client.get("/admin/users/missing/household").status_code == 404


def test_month_correction_keeps_original_rate():
    """Correcting kWh recalculates the bill with that month's saved rate"""
    mock_user_repo.get_by_id.return_value = make_household_db()
    mock_energy_repo.get_trend.return_value = MonthlyEnergyInDB(
        user_id=HOUSEHOLD_ID, month="2026-09", kwh=210, cost_php=2520, rate_php_kwh=12.0
    )
    mock_energy_repo.upsert_trend.return_value = MonthlyEnergyInDB(
        user_id=HOUSEHOLD_ID, month="2026-09", kwh=200, cost_php=2400, rate_php_kwh=12.0
    )

    response = client.put(
        f"/admin/users/{HOUSEHOLD_ID}/monthly-energy/2026-09", json={"kwh": 200}
    )

    assert response.status_code == 200
    kwargs = mock_energy_repo.upsert_trend.call_args.kwargs
    assert kwargs["user_id"] == HOUSEHOLD_ID
    assert kwargs["month"] == "2026-09"
    assert kwargs["cost_php"] == 2400
    assert kwargs["rate_php_kwh"] == 12.0


def test_month_correction_requires_existing_record():
    """Admins correct records; they don't invent new months"""
    mock_user_repo.get_by_id.return_value = make_household_db()
    mock_energy_repo.get_trend.return_value = None

    response = client.put(
        f"/admin/users/{HOUSEHOLD_ID}/monthly-energy/2026-08", json={"kwh": 200}
    )

    assert response.status_code == 404
    mock_energy_repo.upsert_trend.assert_not_called()


def test_month_path_must_be_a_month():
    """The month must be YYYY-MM"""
    response = client.put(
        f"/admin/users/{HOUSEHOLD_ID}/monthly-energy/2026-13", json={"kwh": 200}
    )

    assert response.status_code == 422


def test_cannot_edit_another_households_appliance():
    """Appliance edits are scoped to the household in the URL"""
    mock_user_repo.get_by_id.return_value = make_household_db()
    mock_appliance_repo.get_by_id_and_user.return_value = None

    response = client.put(
        f"/admin/users/{HOUSEHOLD_ID}/appliances/someone-elses-appliance",
        json={"wattage_watts": 100},
    )

    assert response.status_code == 404
    mock_appliance_repo.get_by_id_and_user.assert_called_once_with(
        "someone-elses-appliance", HOUSEHOLD_ID
    )
    mock_appliance_repo.update_appliance.assert_not_called()


def test_remove_household_appliance_marks_tips_stale():
    """Removing works like the household's own delete"""
    mock_user_repo.get_by_id.return_value = make_household_db()
    mock_appliance_repo.delete_appliance.return_value = True

    response = client.delete(f"/admin/users/{HOUSEHOLD_ID}/appliances/appliance-1")

    assert response.status_code == 200
    mock_appliance_repo.delete_appliance.assert_called_once_with("appliance-1", HOUSEHOLD_ID)
    mock_tip_repo.mark_tips_stale_by_appliance_id.assert_called_once_with(
        "appliance-1", HOUSEHOLD_ID
    )


def test_delete_household_month():
    """Admins can delete a month from the household's history"""
    mock_user_repo.get_by_id.return_value = make_household_db()
    mock_energy_repo.delete_trend.return_value = True

    response = client.delete(f"/admin/users/{HOUSEHOLD_ID}/monthly-energy/2026-09")

    assert response.status_code == 200
    mock_energy_repo.delete_trend.assert_called_once_with(HOUSEHOLD_ID, "2026-09")
