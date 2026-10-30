"""Consultation calculations and reference provenance, isolated from live services."""

from datetime import datetime, timezone, timedelta
from unittest.mock import MagicMock
import mongomock
import pytest
from fastapi import HTTPException
from pydantic import ValidationError
from app.database.models import ApplianceInDB, UserInDB, UserSettings
from app.repositories.appliance_preset import AppliancePresetRepository
from app.repositories.electricity_rate import ElectricityRateRepository
from app.schemas.reference import AppliancePresetCreate, AppliancePresetUpdate, ElectricityRateCreate, ElectricityRateUpdate
from app.schemas.reference_source import ReferenceSource
from app.schemas.replacement import ReplacementInput
from app.services.reference_data_service import ReferenceDataService
from app.services.replacement_service import ReplacementService
from app.schemas.auth import User
from app.utils.ph_time import today_in_ph


def comparison_service():
    appliances, users = MagicMock(), MagicMock()
    appliances.get_by_id_and_user.return_value = ApplianceInDB(
        id="old", user_id="household", name="Existing model", category="Cooling",
        wattage_watts=1000, daily_usage_hours=8, quantity=2, created_at=datetime.now(timezone.utc), updated_at=datetime.now(timezone.utc),
    )
    users.get_by_id.return_value = UserInDB(id="household", email="local@example.com", password="unused",
        first_name="Local", last_name="Household", barangay_city="Test", settings=UserSettings(electricity_rate_php_kwh=12.5))
    return ReplacementService(appliances, users)


def test_replacement_uses_saved_rate_quantity_and_equal_usage():
    service = comparison_service()
    data = ReplacementInput(replacement_name="Comparison", replacement_wattage_watts=700, purchase_cost_php=60000, existing_age_years=12)
    result = service.compare("household", "old", data)
    assert result.current_monthly_kwh == 480
    assert result.replacement_monthly_kwh == 336
    assert result.monthly_savings_php == 1800
    assert result.yearly_savings_php == 21600
    assert result.simple_payback_months == 33.3
    assert result.three_year_net_savings_php == 4800
    service.appliances.get_by_id_and_user.assert_called_once_with("old", "household")
    younger = service.compare("household", "old", data.model_copy(update={"existing_age_years": 1}))
    assert younger.monthly_savings_php == result.monthly_savings_php


@pytest.mark.parametrize("watts,savings", [(1000, 0), (1200, -1200)])
def test_cost_increases_are_not_hidden_and_do_not_claim_payback(watts, savings):
    result = comparison_service().compare("household", "old", ReplacementInput(
        replacement_name="Other model", replacement_wattage_watts=watts, purchase_cost_php=10000))
    assert result.monthly_savings_php == savings
    assert result.simple_payback_months is None
    assert result.three_year_net_savings_php == savings * 36 - 10000


def test_unknown_purchase_cost_does_not_become_a_free_appliance():
    result = comparison_service().compare("household", "old", ReplacementInput(replacement_name="Candidate", replacement_wattage_watts=700))
    assert result.simple_payback_months is None
    assert result.three_year_net_savings_php is None


def test_foreign_or_inactive_appliance_is_not_comparable():
    service = comparison_service()
    data = ReplacementInput(replacement_name="Candidate", replacement_wattage_watts=700)
    for item in [None, service.appliances.get_by_id_and_user.return_value.model_copy(update={"is_active": False})]:
        service.appliances.get_by_id_and_user.return_value = item
        with pytest.raises(HTTPException) as exc:
            service.compare("foreign", "old", data)
        assert exc.value.status_code == 404


@pytest.mark.parametrize("fields", [{"replacement_wattage_watts": float('nan')}, {"replacement_wattage_watts": float('inf')}, {"purchase_cost_php": -1}, {"existing_age_years": 101}, {"source_url": "javascript:alert(1)"}, {"source_url": "https://user:secret@example.com/spec"}])
def test_invalid_scenario_inputs_are_rejected(fields):
    with pytest.raises(ValidationError):
        ReplacementInput(**({"replacement_name": "Candidate", "replacement_wattage_watts": 700} | fields))


def test_reference_sources_round_trip_and_legacy_records_remain_readable():
    db = mongomock.MongoClient().watttipid_dev_consultation
    service = ReferenceDataService(AppliancePresetRepository(db.presets), ElectricityRateRepository(db.rates), MagicMock())
    admin = User(id="admin", email="admin@example.com", first_name="Demo", last_name="Admin", is_active=True,
        barangay_city="Test", created_at=datetime.now(timezone.utc))
    source = dict(source_name="Model-specific manufacturer label", source_url="https://example.com/model-label", source_checked_on=today_in_ph(), assumptions="Synthetic citation for this test; 8 operating hours, not plugged-in hours.")
    preset = service.create_preset(admin, AppliancePresetCreate(name="Model", category="Cooling", wattage_watts=700, daily_usage_hours=8, **source))
    assert db.presets.find_one({"id": preset.id})["source_checked_on"] == today_in_ph().isoformat()
    assert service.list_presets(True)[0].source_name == source["source_name"]
    revised = service.update_preset(admin, preset.id, AppliancePresetUpdate(source_url="", source_checked_on=None))
    assert revised.source_url == "" and revised.source_checked_on is None
    rate = service.create_rate(admin, ElectricityRateCreate(provider="Synthetic", rate_php_per_kwh=12.5, effective_from=today_in_ph(), **source))
    revised_rate = service.update_rate(admin, rate.id, ElectricityRateUpdate(source_name="Corrected citation"))
    assert revised_rate.rate_php_per_kwh == 12.5
    assert revised_rate.source_name == "Corrected citation"
    assert service.list_current_rates()[0].source_url == source["source_url"]
    raw = db.presets.find_one({"id": preset.id})
    for key in source:
        raw.pop(key, None)
    db.presets.replace_one({"id": preset.id}, raw)
    assert service.list_presets(True)[0].source_url == ""


def test_source_review_cannot_be_future_dated():
    with pytest.raises(ValidationError):
        ReferenceSource(source_checked_on=today_in_ph() + timedelta(days=1))
