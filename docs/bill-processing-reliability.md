# Bill processing: frontend/API handoff

French's backend changes retain the existing bill endpoints and add reviewed
printed billing days, clearer extraction warnings, retry-safe saves, optional
replacement preconditions and consistent bill/history reads. No credentials,
customer documents or private database fixtures belong in this branch.

## OCR review contract

`POST /bills/extract` adds:

```json
{
  "billing_days": 26,
  "review_warnings": []
}
```

Existing `provider`, dates, `kwh`, `amount_due_php`, `missing_fields`,
`unclear_fields` and profile-provider metadata remain. `BillField` can now also
be `billing_days`. These values require human review before saving.

Non-finite, negative or out-of-range consumption/amount readings become missing
fields rather than invalid JSON or silently accepted values. Reversed/overlong
periods, contradictory printed days, future period ends and a due date before
the period ends produce review flags/warnings. A non-bill or unreadable bill still
returns 422; provider/rate-limit-store unavailability returns 503 with manual-entry
guidance. Files are processed in memory; extraction never saves bill records.

The prompt distinguishes VECO's meter registers, Billed kWh, No of Days and the
payable amount near the due date from the current-charge/tax-summary totals.
Ambiguous readings remain for the household to check.

## Reviewed billing-day count

`POST /bills` accepts optional `billing_days` (1–63). It must agree with the date
span: the printed meter-boundary count or the inclusive calendar count is allowed.
For example, Aug 1–Aug 27 can legitimately print 26 days. Other counts are rejected
with 422. End dates must not precede start dates or be in the future (Philippine
date); a period spans at most 62 date boundaries. The due date must be on/after
the period end. Usage/amount limits stay finite, positive kWh up to 100,000 and
nonnegative pesos up to 10,000,000.

Saved bill responses add:

```json
{
  "billing_days": 26,
  "period_days": 26,
  "period_days_source": "printed",
  "history_sync_pending": false
}
```

With no reviewed printed count, `billing_days` is null and `period_days_source`
is `date_range_inclusive`. This preserves old records/clients; the API does not
pretend an inferred count was printed on a bill. Recommendation basis and new
challenge snapshots use the same helper. Existing challenge snapshots/results
remain frozen; editing/deleting source bills does not rewrite them.
Challenge bill snapshots also expose `day_count_source`; legacy snapshots default
to `date_range_inclusive`, preserving the original calculation instead of
reinterpreting it after a source-bill correction.
An older client's replacement that omits `billing_days` preserves a previously
reviewed count when both dates are unchanged. Explicit null clears it; changed
dates require the day count to be reviewed again.

**Lance:** add a reviewable No of Days field, pass the reviewed value when saving,
and show the source of the day count. Recheck it when either date changes. Use
`period_days` for bill normalization/report displays rather than always adding
one to the date difference. Older clients that omit the new field retain the old
inclusive-date assumption and do not yet benefit from the printed count.

## Saving and replacing bills

One household/month remains enforced by the existing unique index. The month is
derived from the period end, never accepted from the client.

- An exact retry returns the existing ID/timestamps without adding/editing a bill.
  This also handles concurrent identical submissions and an accepted replacement
  retried after a lost response.
- Different figures for an existing month return 409 unless `replace_existing`
  is true. The duplicate response includes `existing_bill_id` and
  `existing_updated_at`.
- Send optional `expected_bill_id` and `expected_updated_at` with a confirmed
  replacement. A stale edit or a deleted/recreated record returns 409 and must
  be reloaded. An exact replay is accepted even with its original update-time
  precondition. Clients without these optional preconditions still get the
  existing explicit-confirmation behavior; they cannot detect an edit that
  happened before their replacement request reached the server.
- Replacement/deletion uses a household-scoped compare-and-swap to prevent
  changes racing between the server's read and write.

**Lance:** retain both precondition fields when opening the replacement dialog.
For stale-edit conflicts, ask the user to reload/review instead of resubmitting
the same replacement automatically. Refresh bills, dashboard, challenge lists
and Savings Tips/status/summary after successful mutations as appropriate.

## Bills and monthly history

The saved bill is authoritative while it exists. Dashboard history, admin
household records and admin energy reports overlay bills onto monthly snapshots
by household/month. A stale/missing snapshot cannot double-count or override a
reviewed bill. Admin energy CSVs use those same reconciled report rows.

The snapshot write is best-effort after the bill commit. A transient snapshot
failure still returns the successfully saved bill, with `history_sync_pending`
true; canonical reads remain correct. An exact save retry can repair the copy.
Snapshot writes use the current bill and version, so a delayed writer cannot
overwrite a newer snapshot or an independent manual edit after deletion.

`source_bill_id` and `is_bill_linked` are added to dashboard monthly items and
admin monthly records. `is_bill_linked: true` means the current saved bill owns
the displayed values. While linked, household chart-only edits/deletions return
409 with My Bills guidance. Admin corrections update the actual bill through the
same validation/save service and retain the audit log; they no longer create a
chart-only disagreement. Deleting linked history alone is rejected.

**The prior deletion policy is retained:** deleting a bill keeps its latest
monthly snapshot. That snapshot is then independent (`is_bill_linked: false`)
and can be edited/deleted through history. It is not a saved bill and cannot be
selected for a challenge, final bill comparison or recommendation context.
If the history copy cannot be preserved, deletion returns 503 and the bill is
kept. A racing edit returns 409 rather than deleting unseen changes.

**Lance:** distinguish linked bills from retained/manual history in history
dialogs. Offer My Bills for household corrections and explain a 409 rather than
showing a successful local chart edit. Keep admin correction values refreshed
from the API. `history_sync_pending` is maintenance metadata; the user-facing
message should still acknowledge that the bill was saved.

## Verification and local setup

`tests/test_bill_processing_reliability.py` covers authenticated requests,
validation, printed/legacy days, ownership, exact/concurrent retries,
replacement conflicts, snapshot failures, canonical dashboard/report totals,
history edits/deletion and immutable challenge baselines. Seed checks verify two
separate households, an admin and repeatable data without real services.

Use [the local setup guide](local-development.md) and
`python -m app.scripts.check_backend`. Full device acceptance and any additional
real-bill layouts remain separate from these focused implementation checks.
