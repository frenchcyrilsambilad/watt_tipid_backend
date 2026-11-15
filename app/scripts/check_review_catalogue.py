"""Validate the review data offline. Never load .env, connect, seed or publish."""

import argparse
from datetime import date
import json
from pathlib import Path

from app.schemas.reference import AppliancePresetCreate
from app.schemas.subscription import PlanCreate

DEFAULT_CATALOGUE = Path(__file__).resolve().parents[2] / "data" / "review-catalogue-2026-10-31.json"


def validate_catalogue(path: Path) -> dict[str, int]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if data["status"] != "prices_confirmed_inclusions_pending":
        raise ValueError("This review file must keep benefits and limits explicitly pending")
    plans = [PlanCreate.model_validate(row) for row in data["draft_plan_payloads"]]
    if any(plan.is_published or plan.code == "free" for plan in plans):
        raise ValueError("Review plans must be drafts and must not replace reserved Free access")
    if len({plan.code for plan in plans}) != len(plans):
        raise ValueError("Duplicate draft plan codes")
    prices = {"free": data["proposed_free_plan"]["monthly_price_centavos"],
              **{plan.code: plan.monthly_price_centavos for plan in plans}}
    if prices != data["confirmed_demo_prices_centavos"]:
        raise ValueError("Draft prices must match the recorded demo-price confirmation")
    presets = [AppliancePresetCreate.model_validate(row["payload"]) for row in data["appliance_presets"]]
    if any(p.is_active or not all((p.source_name, p.source_url, p.source_checked_on, p.assumptions)) for p in presets):
        raise ValueError("Review presets must be inactive and retain their citations and assumptions")
    if len({p.name.casefold() for p in presets}) != len(presets):
        raise ValueError("Duplicate preset names")
    reviewed_on = date.fromisoformat(data["reviewed_on"])
    if any(p.source_checked_on != reviewed_on for p in presets):
        raise ValueError("Preset review dates must match this dated catalogue")
    rates = data["electricity_rate_evidence"]
    if any(row["effective_from"] is not None or row["status"] != "evidence_only_not_importable" for row in rates):
        raise ValueError("Unconfirmed rate periods must remain evidence-only")
    return {"draft_plans": len(plans), "inactive_presets": len(presets), "evidence_only_rates": len(rates)}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("catalogue", nargs="?", type=Path, default=DEFAULT_CATALOGUE)
    args = parser.parse_args()
    try:
        counts = validate_catalogue(args.catalogue)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        parser.error(str(exc))
    print(json.dumps(counts))
    print("Offline validation only. No database connection, publication, feature restriction or payment.")


if __name__ == "__main__":
    main()
