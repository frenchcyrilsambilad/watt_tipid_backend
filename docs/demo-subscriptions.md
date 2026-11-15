# Demo subscriptions

## Approved capstone plans

`DEMO_PLAN_LIMITS_ENABLED=true` activates the fixed Free, Standard and Premium catalogue.

| Plan | Demo monthly price | Appliance entries | Features |
| --- | ---: | ---: | --- |
| Free | ₱0 | 10 | Dashboard estimates, bill scanning and history, and Savings Tips |
| Standard | ₱99 | 25 | Free plus AI Advisor, saved chats, the Savings Report and the printable Savings Guide |
| Premium | ₱199 | 50 | Standard plus replacement comparisons and recommendations, and new 30-Day Savings Challenges |

Each active appliance entry counts once, regardless of quantity. A household above its new limit can view, edit and remove entries. Adding becomes available once it is below the limit. Appliance additions use MongoDB transactions, which require a replica set or Atlas deployment with transaction support.

Paid-tier switches take effect immediately and create one simulated activation at the new tier price. Receipt history retains the original plan and amount. A plan expires after one calendar month unless the household activates again. Existing chats and challenge records remain readable. A challenge that is already under way can be completed or cancelled. Older plans outside the approved three codes remain in receipt history. Their households receive Free access until they select an approved plan.

The protected report and guide input routes require Standard or Premium. My Bills and Savings Tips remain available across all plans. Premium model suggestions use manufacturer specifications and the saved household rate and operating hours. The initial catalogue covers eligible televisions and light bulbs.

Deploy both updated applications before enabling the setting. The default `false` retains the previous demo behavior described below.

## Original catalogue mode

In original catalogue mode, admins configure demo plans and the app grants full feature access.

## What is ready

- Admin-managed, configurable demo plans, with draft/published visibility and optimistic version checks.
- Authenticated household activation, cancellation, current status and paginated receipt history. Admins can inspect/manage a household's demo subscription.
- Server-calculated simulated activation amount, using an immutable snapshot of the selected plan's price and benefits.
- Atomic membership state plus simulated-payment receipt. Retried request IDs do not add a second charge; conflicting requests return 409.
- Manual renewal after expiry. A period lasts one Philippine calendar month; month-end/leap-year cases clamp correctly. End time is exclusive.
- Current subscriber counts by plan, projected monthly run rate, monthly simulated income and CSV exports. Real income is explicitly zero.
- Household isolation, admin-only plan/report routes, account-deletion cleanup, and collection counts in system overview.

`access_enforced: false` is deliberately returned. `appliance_limit` and `included_features` are catalogue metadata for the proposed comparison, **not enforced entitlements**. Do not display a lock, promise restricted access, or describe AI as unlimited. Existing AI cooldowns/security controls remain unchanged. Final access enforcement needs the group's decisions and a separate reviewed change.

## Routes

All routes use the existing authenticated session cookies. Admin routes require the existing admin role; no role changes are introduced.

| Method | Route | Response / purpose |
| --- | --- | --- |
| GET | `/subscriptions/plans` | Free plus published demo plans; no drafts |
| GET | `/subscriptions/me` | Current state; read this before an action |
| GET | `/subscriptions/history?offset=0&limit=20` | Own receipts, newest first; max 100/page |
| POST | `/subscriptions/demo/activate` | Activate a published demo plan |
| POST | `/subscriptions/demo/cancel` | Cancel own active demo subscription immediately |
| GET | `/admin/subscriptions/plans` | All plans, including drafts |
| POST | `/admin/subscriptions/plans` | Create a plan; 201 |
| PUT | `/admin/subscriptions/plans/{code}` | Full update, with `expected_version` |
| GET | `/admin/subscriptions/households/{user_id}` | Household state |
| GET | `/admin/subscriptions/households/{user_id}/history` | Household receipts; same pagination |
| POST | `/admin/subscriptions/households/{user_id}/demo/activate` | Admin demonstration activation |
| POST | `/admin/subscriptions/households/{user_id}/demo/cancel` | Admin demonstration cancellation |
| GET | `/admin/reports/subscriptions` | Current household/plan counts and projected run rate |
| GET | `/admin/reports/subscription_income?from_month=2026-10&to_month=2026-11` | Simulated charges, grouped by Philippine month |
| GET | `/admin/reports/{type}/export` | Existing CSV export flow for both new report types |

Plan codes are stable lowercase slugs: 2–40 characters, starting with a letter. The reserved `free` plan preserves current access and cannot be edited through this demo API. Retire other plans by setting `is_published: false`, rather than deleting history. Existing subscribers retain their price snapshot until cancellation/expiry.

## Plan creation and changes

Example for a **synthetic local demonstration only**, not an agreed group plan:

```json
{
  "code": "sample-plan",
  "name": "Synthetic sample plan",
  "description": "Demonstration only; final benefits are not approved.",
  "monthly_price_centavos": 12345,
  "appliance_limit": 10,
  "included_features": ["estimates", "savings_reports"],
  "is_published": false
}
```

Prices are strict whole-number **centavos**: 12345 means PHP 123.45. Do not send pesos, decimal cents, negative values or booleans. `appliance_limit` is a positive number of appliance **records**, or null; quantities are not an enforced plan limit. Valid feature keys:

`estimates`, `bill_scanning`, `saved_chats`, `savings_tips`, `savings_reports`, `printable_guide`, `replacement_comparison`, `challenge`.

The response returns the same fields plus `code`, `version`, `demo_only: true`, and `access_enforced: false`. New plans start at version 1. For PUT, send all editable fields and `expected_version`, without `code`. The version increments after a successful update. A stale version returns 409; keep the edited form and ask the admin to reload/review. Missing `is_published` defaults to false, so always include its current intended value.

## Household activation

Read the catalogue and `/subscriptions/me`. Show the demo price, period, cancellation semantics and lack of real charging. Require an explicit acknowledgement before sending:

```json
{
  "request_id": "31eb05fd-a2ac-45a7-83de-180a8b47db20",
  "expected_version": 0,
  "plan_code": "sample-plan",
  "expected_plan_version": 2,
  "acknowledge_demo": true
}
```

Use a new UUID for a new user-confirmed action. `expected_version` comes from the state; `expected_plan_version` comes from the published plan. The example version 2 assumes the admin has published its draft with an update.

Activation returns `{ event, state, replayed, demo_only: true }`. The event includes `request_id`, `kind`, `subscription_id`, `plan` snapshot, `amount_centavos`, UTC `created_at`, `period_start`, `period_end`, and `demo_only`. Internal actor IDs are not exposed in household receipts.

The state includes:

```json
{
  "version": 1,
  "status": "active",
  "current_plan": {
    "code": "sample-plan",
    "name": "Synthetic sample plan",
    "version": 2,
    "monthly_price_centavos": 12345,
    "appliance_limit": 10,
    "included_features": ["estimates", "savings_reports"]
  },
  "subscription_id": "server-generated UUID",
  "period_start": "server-generated UTC time",
  "period_end": "server-generated UTC time",
  "demo_only": true,
  "real_payments_enabled": false,
  "access_enforced": false,
  "message": "Demonstration only. No money is charged and current feature access is unchanged."
}
```

On a timeout or ambiguous connection failure, retry the **same UUID and payload**, not a new action. A replay returns the original event plus the current account state and `replayed: true`. A reused UUID with another plan/action/version returns 409. Retired/edited plans do not rewrite already committed receipts.

There is at most one active subscription. Changing plans requires cancelling first, then explicitly confirming a fresh activation. The new activation starts a full demo period and records the new full simulated charge; **there is no proration or simulated refund**. Do not implement a hidden upgrade charge or automatic retry with new details.

## Cancellation, expiry and history

Cancel with only `request_id`, current `expected_version`, and `acknowledge_demo: true`. Cancellation is immediate and records a zero-amount event. Prior simulated income remains in the report. No active subscription yields 409. On expiry the state becomes `expired` with Free as `current_plan`; no money/event is invented and no automatic renewal runs. A fresh activation after expiry uses the newest published price/version.

History returns `{ events, total, offset, limit, demo_only: true }`. Free/no-history accounts have version 0 and an empty history. `status` is `free`, `active`, `cancelled` or `expired`. Format dates in `Asia/Manila` and display the period end clearly.

## Reports and presentation

The two new types also appear in `/admin/reports/options`, with titles/descriptions and `uses_period`:

| Type | Period | Columns |
| --- | --- | --- |
| `subscriptions` | Current snapshot, not a historical month-end report | `plan_code`, `plan`, `households`, `monthly_price_php`, `monthly_run_rate_php` |
| `subscription_income` | Selected Philippine months (existing max 24 months) | `month`, `simulated_payments`, `simulated_income_php`, `real_income_php` |

Use the existing report `columns`, `rows`, `totals` rendering and CSV flow. Add both names to the frontend `ReportType` union. Suggested chart measures: `households` for subscriptions and `simulated_income_php` for income. Label every business report/demo price clearly. Show `report.description` in print/export views too.

Important interpretation:

- All existing household accounts matching the **current** location filter are counted, including suspended accounts; admins are excluded. No-current/expired/cancelled accounts count as Free. Deleted households and their demo records are removed, matching the existing deletion policy; these are not immutable real accounting books.
- Different historical plan prices/names may produce separate snapshot rows for the same plan code. Subscriber counts total to the household count.
- Monthly run rate = active snapshot price × household count. **It is a projection, not money received.**
- Income sums only committed positive-amount activation events, in integer centavos before conversion. Free activations and cancellations do not add income. Repeated requests do not double count. Row sums reconcile to totals. `real_income_php` is always zero in this demo implementation.
- Exports neutralize spreadsheet-formula prefixes in configurable plan names. On-screen names stay unchanged.

## Error / UX contract

- 401: sign-in required; existing refresh/login behaviour applies.
- 403: admin-only operation or suspended target household; no broader access is granted.
- 404: missing household, another household through a forbidden service operation, or unavailable/unpublished plan.
- 409: stale state/plan version, duplicate code, active-plan overlap, reused request ID, no active subscription to cancel, or demo event limit. The body uses the existing `{ detail: "message" }` shape. Keep the form and show the message; reload/review before a **new** action. Never automatically confirm a changed price.
- 422: invalid/missing fields, reserved Free plan edits or missing demo acknowledgement. Extra payment tokens/user IDs are not accepted.

Suggested UI wording: **“Activate demo plan — no real payment”**, **“Simulated receipt”**, **“Simulated income”**, and a visible notice that plan restrictions are not yet enabled. Do not request card, wallet, GCash or bank details.

## Storage and verification

MongoDB collections: `subscription_plans` (unique `code`) and `subscription_accounts` (unique `user_id`). Each account stores current state, a version and an append-only event array, committed atomically. Internal events retain actor ID/role. The bounded demo ledger permits 500 events per account, then rejects new actions without pruning records. This is a capstone demonstration, not production billing infrastructure.

Verified with 516 isolated backend tests and a clean mypy check across 130 source files. Checks include price snapshots, duplicate/concurrent requests, stale updates, cancellation/expiry/manual renewal, Philippine month boundaries, leap years, role/household isolation, formula-safe CSV, report reconciliation and deletion cleanup. A separate cookie-authenticated in-memory journey passed: sign in → admin draft/publish → household activation/retry → history → admin reports → cancellation → matching CSV.

No private credentials, production database, real AI request or payment provider was used. This PR is stacked on backend #12. Merge only after the prior release is reviewed/approved; Lance's subscription screens should target this contract. Final plan enforcement, actual commercial prices, real payments, automatic rate fetching and final browser acceptance remain outside this implemented batch.


## Integration fixes from the frontend handoff

Saved-tip reads, summaries, analysis status and completion updates no longer construct Gemini. Only `/saving-tips/generate` resolves the AI provider; missing key/model configuration returns a clear 503 before claiming a session or starting a cooldown. Configured generation is covered separately with a mocked provider. No extra AI permission or quota bypass is introduced.

All subscription repository reads restore UTC on nested MongoDB datetimes, including current periods, history and replayed receipts. API timestamps carry a timezone after default-codec MongoDB reads, matching first activation responses. A dedicated regression uses `tz_aware=False`, which the earlier aware-only fixture did not cover. Frontend UTC fallbacks may remain for compatibility with older deployments.

Both fixes were reproduced before editing, then verified with 516 backend tests, mypy, and a separate cookie-authenticated in-memory check with no Gemini key and default MongoDB date handling. They are included in backend #13. Lance's newer frontend commits still need their separate code review before merge.
