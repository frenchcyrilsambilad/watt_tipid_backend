# AI-OCR Bill Extraction

Households scan a photo or PDF of their electricity bill. Gemini reads it, the household checks and corrects the details, and the reviewed bill is saved.

## Endpoints (signed-in households)

- `POST /bills/extract`: multipart `file` (JPG, PNG, WEBP, HEIC or PDF, up to 4 MB). Returns `provider`, `billing_period_start`, `billing_period_end`, `kwh`, `amount_due_php`, `due_date`, optional `billing_days`, plus `missing_fields`, `unclear_fields`, `review_warnings` and `provider_from_profile`. **Nothing is saved.**
- `POST /bills`: saves a reviewed bill (`source` is `scanned` or `manual`, and `edited_fields` lists what the household corrected). Returns 409 with `existing_bill_id` if that billing month already has a bill, unless `replace_existing` is true.
- `GET /bills`: the household's bills, newest first, each with a `comparison` to the previous bill.
- `DELETE /bills/{id}`: deletes one of the household's own bills.

## Rules

- **Privacy:** the uploaded file is read in memory and never stored or logged. Only the reviewed fields are saved, because bills carry names, addresses and account numbers. The AI prompt also tells the model to ignore them.
- **File checks:** the type comes from the file's first bytes, not its name or header. Files over 4 MB are rejected (Vercel functions accept bodies up to 4.5 MB), and the frontend shrinks large phone photos first.
- **Failures:**
  - A photo that isn't a bill returns 422 "doesn't look like an electricity bill".
  - A bill with no readable details returns 422 "couldn't read the details".
  - An AI outage returns 503.

  Each message suggests entering the details by hand.
- **Limits:** 10 scans per household per hour. Scanning also follows the admin **AI features** switch; typing a bill in still works when AI is off.
- **Missing provider:** if the bill doesn't show one, it is taken from **My Household** and marked for checking.
- **Saving:**
  - The billing month is the month the period ends.
  - One bill per household per month (unique index).
  - Saving also writes that month's `monthly_energy` record, so the dashboard trend uses the real bill.
  - Deleting a bill keeps that monthly record.
- **Validation:**
  - The period must end after it starts, and can't be longer than 62 days.
  - The due date can't be before the period ends; the period end cannot be in the future.
  - kWh must be above 0, and the amount can't be negative.
  - Printed billing days can be reviewed/saved. Legacy records without them keep the inclusive-date assumption.

See [bill-processing reliability and Lance's handoff](bill-processing-reliability.md)
for retry-safe saves, replacement preconditions, history consistency and new fields.

Account deletion also deletes the household's bills.

## Tests

`tests/test_bills.py` uses a fake bill reader, so it never calls Gemini. It covers:
- field mapping, missing and unclear fields, and the My Household provider fallback;
- non-bills, unreadable bills, disguised, empty and oversized files, outages, the scan limit and the AI switch;
- saving, replacing a month, date validation, comparisons, and household isolation.
