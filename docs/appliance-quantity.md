# Appliance quantity: backend and frontend handoff

French owns this backend contract. Lance owns quantity controls and the display of
estimates. Implemented on `feat/appliance-quantity`; integrate and test the frontend
before publishing quantity-aware flows to production.

## Request contract

`POST /energy/appliances` accepts `quantity`, a JSON integer greater than zero.
The default is `1`. Wattage and daily usage describe **one unit**. Use one record
only for identical units with the same wattage and daily usage.

```json
{
  "name": "Bedroom fans",
  "category": "Cooling",
  "wattage_watts": 60,
  "daily_usage_hours": 8,
  "quantity": 3
}
```

`PUT /energy/appliances/{appliance_id}` updates quantity without requiring other
fields:

```json
{"quantity": 2}
```

Omit quantity when editing another field to preserve its saved value. Send `1`
explicitly to reset it. Zero, negative numbers, fractional numbers, floating-point
JSON values such as `1.0`, strings, booleans, and explicit `null` return HTTP 422.
Frontend number controls must convert their value to an integer JSON number.
Never send an empty string or `null` to represent omission.

The authenticated household is always the owner. Updating another household's
record returns 404. Quantity does not change role or ownership behavior.

## Responses and calculations

Appliance list/create/update responses include `quantity`. Their `monthly_kwh`
already includes all units:

`monthly_kwh = wattage_watts / 1000 × quantity × daily_usage_hours × 30`

`monthly_cost = monthly_kwh × electricity_rate_php_kwh`

Three 60 W fans at eight hours per day use **43.2 kWh** over the assumed 30 days.
At PHP 12.50/kWh, their projected cost is **PHP 540**. Two use **28.8 kWh / PHP 360**.
These are projections; saved bills remain measured records and are not rewritten.

The dashboard summary adds:

| Field | Meaning |
|---|---|
| `appliance_count` | Active appliance records; existing meaning is preserved |
| `appliance_unit_count` | Sum of quantity across the active records |
| `estimation_days` | Days assumed by the projection, currently 30 |

Dashboard totals, categories, score/current projection and admin report kWh all
use quantity. Existing report appliance-count/average-wattage columns still refer
to records. Appliance presets describe one unit and need no quantity migration.

`calculate_appliance_kwh(watts, hours, quantity=1, usage_days=30)` is the common
backend calculation helper. It retains full precision. The optional period
argument is for service callers; this release does not add a configurable-days
HTTP setting. Show the 30-day assumption in the frontend.

## Legacy records and savings tips

Documents with no quantity load as `1`. Reading old records does not rewrite them.
Older clients that omit quantity continue to work. Single-unit household snapshot
versions remain unchanged, so rollout alone does not invalidate existing analyses.

Changing quantity resets that appliance's analysis and marks its tips outdated.
Submitting the same quantity or editing an unrelated icon preserves the analysis.
New tips include `appliance_quantity` (legacy default `1`); their
`appliance_monthly_kwh` and savings amounts include all units. The AI context also
states quantity and wattage per unit.

For the frontend calculation dialog, use the saved tip snapshot:

`kwh_saved = wattage_watts / 1000 × appliance_quantity × reduction_hours × 30`

Clamp reduction hours to the saved per-unit daily usage. Do not multiply a returned
`monthly_kwh`, `appliance_monthly_kwh`, or savings amount by quantity again.
Backend quantity support is separate from the remaining duplicate/overlapping-tip
guard and bill-context work.

## Integration acceptance

1. Add three fans through Lance's form; reload and see quantity 3 and 43.2 kWh.
2. Edit to two; list/dashboard should show 28.8 kWh and PHP 360 at PHP 12.50/kWh.
3. Edit another field without quantity; the count must remain two.
4. Verify old records display one, invalid counts are rejected, and a second
   household cannot read or change the record.
5. Verify quantity changes mark old tips for review. Generate fixture-backed tips
   and check the dialog uses the saved quantity rather than current appliance data.
6. Test the completed UI/API flow on desktop and iPhone Safari before deployment.

Run `python -m pytest tests/test_appliance_quantity.py` for the 32 automated
regressions, and `python -m pytest` for the full suite. Tests use disposable
in-memory MongoDB collections and mocked external services; no real bill or AI
provider request is needed.
