# Bill-aware Savings Tips backend and frontend handoff

French's backend work connects saved bills to household recommendations, enforces
the savings budget on the server, and flags advice after its inputs change.
The API paths and existing fields are retained. Lance can now connect the added
context and review fields to the Savings Tips UI. Full device acceptance and
production release remain separate from these focused implementation checks.

## Calculation policy

Savings remain **30-day appliance estimates at the household's configured
electricity rate**, matching the dashboard. The formula for one calculated tip is:

```
(watts per unit / 1000) × quantity × reduction hours per unit/day × 30 × configured PHP/kWh
```

The reduction must be a positive finite number and is capped at the saved daily
usage. Missing or zero reductions do not invent a one-hour saving. Monetary
results are rounded once to cents, using decimal half-up rounding. Reference
advice has no peso amount and never contributes to totals.

The household's latest eligible saved bill supplies additional AI context.
Selection uses billing-period end date (then ID for deterministic ties), and
ignores future-ended periods, malformed evidence and other households' bills.
Bill days use the reviewed printed count when available; otherwise they retain
the legacy inclusive-date convention. The bill is normalized to 30 days for
context when its period differs; the original dates, kWh and amount are retained.

The bill's amount/kWh includes all charges. It is **not substituted for the
configured tariff**, and completing tips does not prove a measured bill reduction.
The appliance inventory can cover only part of the actual bill. With no eligible
bill, generation still works from appliances/rate and explicitly says that actual
bill context is unavailable. No uploaded bill image, account number, contact
details or address is copied into this context.

External source lookups use a fixed generic DOE query, never model-provided search
text, household names or bill figures. Only HTTPS links on `doe.gov.ph` or its
subdomains are accepted as reference links. Provider/model configuration remains
unchanged; no new credentials or services are required.

The 200-evaluation output cap is enforced by a local Pydantic validator after
parsing. Do not express it as `Field(max_length=200)`: that emits `maxItems: 200`
on the outer array, which caused the configured Gemini model to reject this
nested schema with `400 INVALID_ARGUMENT`. The smaller per-appliance tip limit
and the remaining validations are retained. Provider binding/parser regression
checks are in `tests/test_saving_tip_provider_schema.py`; they do not call Gemini.

## Added response fields

`POST /saving-tips/generate` still returns 202 with the existing session ID,
message and status. It now includes `basis`. Each saved tip also includes its
immutable `basis`, plus `review_reasons` (an array of codes).

Example basis for three fans and a 31-day bill:

```json
{
  "version": 1,
  "projection_days": 30,
  "electricity_rate_php_kwh": 12.5,
  "rate_source": "household_settings",
  "appliance_fingerprint": "<server fingerprint>",
  "projected_monthly_kwh": 43.2,
  "projected_monthly_cost_php": 540,
  "bill": {
    "id": "<owned saved bill ID>",
    "provider": "VECO",
    "billing_month": "2026-10",
    "billing_period_start": "2026-09-25",
    "billing_period_end": "2026-10-25",
    "period_days": 31,
    "kwh": 310,
    "amount_due_php": 4030,
    "effective_total_price_php_kwh": 13,
    "normalized_30_day_kwh": 300,
    "normalized_30_day_amount_php": 3900
  },
  "is_estimate": true,
  "explanation": "Savings are 30-day appliance estimates using your configured electricity rate. The latest ended saved bill provides household context; its amount per kWh includes other charges and is not substituted for your configured rate. Completing a tip records an action, not measured or guaranteed bill savings."
}
```

`rate_source` is `household_settings` or `default`. `bill` is null when no eligible
saved bill exists. A one-hour reduction for those three 60 W fans at PHP 12.50/kWh
has an estimated monthly saving of PHP 67.50. The bill's PHP 13 effective total
price is shown as context and does not reprice that estimate.

`GET /saving-tips/analysis-status` adds:

| Field | Meaning |
| --- | --- |
| `current_basis` | Inputs that would be used for a new analysis now. |
| `analyzed_basis` | Immutable inputs of the last published analysis, or null. |
| `outdated_reasons` | Reasons the old advice needs review. |

Existing `is_household_outdated` now covers bills and rate as well as appliances.
The opaque snapshot version now includes all these inputs. Treat it as an opaque
string; do not parse it or generate a client-side replacement.

`GET /saving-tips/summary` keeps the original fields and adds:

| Field | Meaning |
| --- | --- |
| `completed_estimated_monthly_savings` | Sum of valid completed calculated actions. |
| `combined_estimated_monthly_savings` | Valid active plus completed estimated savings. |
| `percentage_estimated_cost_reduction` | Active estimated savings / the same batch's projected appliance cost. |
| `reduction_basis` | Always `appliance_projection`. |
| `basis` | Basis of surviving valid estimates; current basis when none remain. |

The original `total_potential_monthly_savings` remains the **active** amount and
`total_yearly_savings` remains 12 × that amount. `percentage_bill_reduction` is
retained as a compatibility alias for `percentage_estimated_cost_reduction`.
Label the latter as estimated appliance-cost reduction, not a guaranteed actual
bill reduction. LOW-effort counts now include only active actions.

## Duplicate and overlap rules

The server accepts at most **one calculated action and one reference action per
appliance per analysis**, including when the model repeats an appliance evaluation.
For each kind it keeps the first valid recommendation in model order; the same
normalized title cannot be repeated across kinds. Multiple reductions of the same
appliance's hours are alternatives, not additive savings. Different appliance
records represent separate user-entered devices/groups.

Generated IDs are stable within a session and persistence is idempotent. A partial
unique index on new `dedup_key` values adds database protection without rewriting
legacy rows. The dedup key is internal; the UI should not display it.

If an older visible batch contains repeated recommendations, only one per
appliance/kind retains its current budget. Completed actions take precedence over
active alternatives; duplicates become `outdated` with
`overlapping_recommendation`. Their old values stay available for explanation but
must not count toward active, completed or combined savings.

Only the latest atomically published batch is current. Previous-session or deleted
tips cannot be reactivated/completed through a direct API call. An unchanged valid
tip can still be completed or undone using the existing status endpoint.

## Changes and review messages

The original basis and savings amounts are never silently rewritten at a new
rate. Reads of tips/status compare saved inputs against current household inputs
and record the need for review. Active/completed outdated advice is excluded from
current savings totals. Once invalidated, reverting an edit does not silently
restore the prior completion state; a fresh successful analysis clears the flag.

| Reason | Suggested UI wording |
| --- | --- |
| `bill_changed` | Your latest bill changed. Generate fresh advice when available. |
| `rate_changed` | Your electricity rate changed. These estimates need review. |
| `appliances_changed` | Your appliance details changed. These estimates need review. |
| `legacy_context_unknown` | This advice was made before calculation details were saved. Generate fresh advice. |
| `calculation_basis_unknown` | We cannot verify the calculation details for this advice. |
| `overlapping_recommendation` | This is an alternative to an action already counted. Its savings are excluded. |

Use generic "Needs review" wording if an older outdated tip has no reason code.
`stale` still represents advice tied to removed appliances. The analysis considers
the whole household, so a changed input can invalidate the whole batch; do not
always say that this particular appliance was edited.

Changing an unselected old/foreign/future bill, a bill due date, appliance icon, or
bookkeeping timestamp does not change the calculation basis. Selecting a newly
eligible latest bill, editing its relevant figures/period/provider, deleting it,
or changing an active appliance/rate does.

## Generation coordination and recovery

Production dependency injection supplies the new household guard repository.
It atomically owns the generation slot, publication pointer and next allowed
generation time across workers. Duplicate deliveries do not call the AI again.
A batch is visible only after its writes complete and its owner publishes it.
Failed or partial refreshes preserve the previous published batch (subject to its
own freshness checks). An expired worker cannot publish over a newer analysis.

The existing **five active appliance records** minimum and **24-hour cooldown
after success** are retained. Editing data does not bypass the cooldown. While
advice needs review and cooldown is active, show the review message and the
existing `next_allowed_analysis_at` countdown. Do not enable unlimited generation.
Failures, timeouts and cancellations consume no new success cooldown.

Generation has a 120-second deadline and a 180-second lease. Status/generation
requests reclaim interrupted sessions after the lease expires. Failed batches
clear only their own unpublished appliance-analysis markers. Account deletion
also removes its guard record.

No data backfill or destructive migration is required. New indexes are created
through the existing MongoDB startup path. Legacy advice with an unknown basis
becomes review-needed on access; its original amounts are retained. Keep guard,
session and tip collections together in normal database backups.

## Lance's frontend work

1. Extend the existing response types with the fields above.
2. Show the bill period, configured rate, 30-day assumption and estimate wording
   from the **saved tip basis**, not the user's live settings.
3. Use current/analyzed basis and reason codes for loading/empty/failed/review
   states. Preserve the cooldown while offering the correct next action.
4. Keep `outdated`/`stale` values out of progress totals. Server summary fields
   provide active, completed and combined amounts without double counting.
5. Invalidate `savingTips`, `savingTipsSummary` and `savingTipsAnalysisStatus`
   queries after relevant bill, rate or appliance mutations, and after generation
   finishes or fails. These are the existing React Query keys in `useSavingTips`.
6. Keep the existing route paths. Display priority/effort labels across all tip
   states; that presentation work is separate from this backend change.

Focused tests are in `tests/test_bill_aware_saving_tips.py`: authenticated HTTP
requests through the real services/repositories against disposable in-memory
MongoDB, with simulated AI/web search and an injectable clock. They cover basis
selection/privacy, normalization, arithmetic, ownership, input invalidation,
overlap, completion/undo budgets, concurrent requests, idempotency, cooldown races,
worker expiry, timeout/cancellation, partial persistence and account cleanup.
No production accounts, bills, provider requests or email are used in these checks.
