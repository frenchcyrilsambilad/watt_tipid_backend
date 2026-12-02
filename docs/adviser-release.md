# WattTipid adviser feedback

## Frontend handoff for Lance

Use the existing Reports print flow and WattTipid logo. Build one print layout for every admin report and the subscriber report, with the report title, date range, generation date in Philippine time, repeated table headers, and an emphasized totals row. Keep the existing CSV action and values. Check an A4 export with enough rows to span several pages.

Start in `src/app/admin/(panel)/reports/page.tsx` and keep the existing **Print or save as PDF** action. Add the brand header inside the actual report output, repeat native table headers in print, keep rows together where they fit, and allow the table itself to paginate. Print the totals and test-mode label whether or not the chart is included.

Show the three plans together. Free has 10 appliances, bill scanning, estimates, and savings tips. Standard is ₱99 for one month and allows 25 appliances, the AI Advisor, a Savings Report, and the printable guide. Premium is ₱199 for one month and allows 50 appliances, replacement comparisons, and new savings challenges. Put a labeled sample comparison next to the Premium button. Show monthly kWh and peso savings, the purchase price if known, and simple payback. The sample should identify its input assumptions. PayMongo checkout buys one month at a time.

## Checkout

- `GET /subscriptions/me` exposes `payment_mode` as `demo`, `test`, or `live`. In test mode show **PayMongo test mode** beside the prices and checkout. Demo buttons belong to demo mode.
- `POST /subscriptions/checkout` accepts `{plan_code, expected_plan_version, request_id}`. Use a UUID generated once per action and retain it for retries. The response contains `id`, `plan`, `mode`, `status`, `amount_centavos`, `currency`, `checkout_url`, `paid_at`, and `period_end`. Open the hosted `checkout_url`.
- `GET /subscriptions/checkout` returns the household's open checkout or `null`, including when they reopen Plans in a different tab. If there is a pending checkout without a URL, submitting the same plan resumes setup.
- Both PayMongo return URLs take the browser to `/plans?checkout=<id>`. Poll `GET /subscriptions/checkout/<id>` while pending. Display `pending`, `succeeded`, `failed`, and `cancelled` separately. A failed attempt with a checkout URL can be retried on the same session. Re-fetch `/subscriptions/me` after success to unlock the server-verified access.
- `POST /subscriptions/checkout/<id>/cancel` asks PayMongo to expire an unused checkout. If a payment is processing, keep the existing checkout and show its status. A return from checkout by itself says nothing about the payment result.
- A confirmed renewal adds one calendar month after the current period. A Premium purchase takes effect immediately and adds one month to any time remaining. Standard becomes available again when Premium expires. Checkout has no automatic renewal.

## Subscriber report

`GET /admin/reports/subscribers?from_date=YYYY-MM-DD&to_date=YYYY-MM-DD&plan=standard&mode=test`. Omit the plan to include both paid tiers. The range is inclusive in Philippine time. The response contains `title`, `generated_at`, `from_date`, `to_date`, `mode`, `plan`, `subscriber_count`, `counts_by_plan`, `revenue_centavos`, `test_volume_centavos`, and `rows`. Each row includes `user_id`, `subscriber_name`, `plan_code`, `plan_name`, `status`, `amount_paid_centavos`, `months_paid`, and the confirmed payment references and amounts in `payments`. Each subscriber counts once based on their latest in-range payment after filtering. Use `revenue_centavos` for confirmed live receipts and `test_volume_centavos` for test amounts. Show a test-mode label on screen and in the PDF. The existing simulated sales report and CSV endpoints continue to use their existing data.

## Recommendations

Keep the existing Premium replacement endpoint. Render the current and suggested model side by side with their monthly usage and costs. Use the returned assumptions and `simple_payback_months` when available. Keep the manufacturer or energy-label source separate from `affiliate_url`. Show **View product** and the commission disclosure only when the exact model has an approved affiliate URL.

For an air conditioner or refrigerator, collect the capacity and current 30-day kWh **per unit**, from a meter or the current model's energy label at comparable usage. Pass `current_capacity=ac_1hp` for a 1.0 HP air conditioner or `current_capacity=fridge_210l` for a frost-free refrigerator around 210 L, along with `current_monthly_kwh`. The fridge uses a 24-hour plugged-in schedule. Optional `purchase_cost_php` is the total for all replacement units. For other sizes, keep the existing manual comparison available. Leave the product link out until the team's affiliate partner confirms a link for that exact SKU.

## Defense configuration

- In Vercel, use branch-scoped **Preview** variables on the backend branch. Point `MONGODB_URL` and `MONGODB_DATABASE` at the consultation test database. Set `REDIS_URL` and a preview-only `JWT_SECRET`. Check `GET /health` on the deployed backend before testing checkout. MongoDB needs a replica set so the confirmed payment and entitlement can commit together.
- Set `PAYMONGO_MODE=test` and put the PayMongo dashboard's secret **test** API key in `PAYMONGO_SECRET_KEY`. Set `PAYMONGO_RETURN_ORIGIN` to the HTTPS frontend preview origin. If the browser calls the API directly, allow that origin in `CORS_ORIGINS`.
- In PayMongo's **Test** dashboard, register a publicly reachable HTTPS callback ending in `/webhooks/paymongo` for `checkout_session.payment.paid`. Vercel's sign-in screen prevents PayMongo from reaching protected preview URLs. Use a public callback that forwards the original request body and `Paymongo-Signature` header to the protected backend if needed. Put the endpoint's signing secret in `PAYMONGO_WEBHOOK_SECRET` and redeploy the preview. Keep the two credentials in backend environment variables.
- The defense path uses PayMongo's published test card `4343434343434345`, any future expiry and any three-digit CVC. Use the [PayMongo testing guide](https://docs.paymongo.com/docs/payment-acceptance-testing).
- In the admin subscriber report, choose **Test**, the Philippine date, and **Premium**. Note the existing count and total. Open a fresh household on Free, compare plans, complete one ₱199 Premium checkout with the test card, and verify Premium replacement access. The report should add one Premium subscriber and ₱199 in test payments, with ₱0 in live revenue.
- Match the payment reference in Vercel's subscriber report to the PayMongo event. The delivery should show HTTP 200 with `{"received": true}`. Resend that delivery, then confirm the report totals and the subscriber's access expiry are the same as after the original delivery. Save the PDF and compare its totals with the report.
- Leave `PAYMONGO_MODE=disabled` where the demo plan flow is still in use. Only configure `live` after the team approves accepting real payments and has its live API key and webhook secret. Set the desired live checkout methods in `PAYMONGO_PAYMENT_METHODS`.

### Backend-only rehearsal

From the backend repository, run `python -m app.scripts.rehearse_paymongo https://your-test-backend.example.com`. On a protected Vercel preview, use `--vercel-auth` with the backend project's local `VERCEL_OIDC_TOKEN`. The script prompts for a test household and a test admin, then opens a fresh checkout only when the household is on Free and the API reports test mode. Copy the checkout URL into the browser and use the published test card. When you return, the script verifies access, matches the ₱199 payment to the admin report, and checks the result of a webhook resend. Use a quiet test window for the before-and-after report totals. You can run this before the new frontend and PDF layout are available.

## PayMongo checkout simulator (while the merchant account is waitlisted)

PayMongo has not yet approved WattTipid's merchant account, so there are no test API keys. For the defense, the backend preview can simulate PayMongo Hosted Checkout:

- Set `PAYMONGO_MODE=test`, `PAYMONGO_SIMULATOR=true` and `PAYMONGO_RETURN_ORIGIN` (the frontend preview origin). `JWT_SECRET` must be set; the simulator derives its webhook signing secret from it. No PayMongo keys are needed.
- Checkout opens `/plans/test-checkout?checkout=<id>` on the frontend instead of checkout.paymongo.com. The page accepts only the simulator's test cards: `4343 4343 4343 4345` and `5555 4444 4444 4457` pay; `4400 0000 0000 0016` is declined and `5100 0000 0000 0198` has insufficient funds.
- `POST /subscriptions/checkout/<id>/simulate-payment` records the card result. A successful card produces a `checkout_session.payment.paid` event in PayMongo's format, signed with PayMongo's `Paymongo-Signature` scheme, and passes it through the same verification and idempotent fulfilment as a real webhook. Simulated payments are test-mode records, so they appear under **Test** in the subscriber report and never count as revenue.
- `POST /admin/payments/<id>/resend-simulated-webhook` redelivers a paid order's event. The report totals and the household's access end date must stay the same.
- The simulator never runs in live mode. When PayMongo approves the account, set `PAYMONGO_SIMULATOR=false` and add the test keys and webhook secret as described above.
