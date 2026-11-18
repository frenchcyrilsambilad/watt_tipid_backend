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

- Set `PAYMONGO_MODE=test` on the isolated demo backend. Put the PayMongo dashboard's secret **test** API key in `PAYMONGO_SECRET_KEY`. Use a MongoDB replica set so the confirmed payment and entitlement can commit together.
- Set `PAYMONGO_RETURN_ORIGIN` to the HTTPS frontend origin. In the PayMongo dashboard, register the reachable backend URL ending in `/webhooks/paymongo` for `checkout_session.payment.paid`. Put its signing secret in `PAYMONGO_WEBHOOK_SECRET`. Keep both secrets on the backend.
- The defense path uses PayMongo's published test card `4343434343434345`, any future expiry and any three-digit CVC. Use the [PayMongo testing guide](https://docs.paymongo.com/docs/payment-acceptance-testing).
- Open a fresh household on Free, compare plans, purchase one month of Premium at ₱199 through the test checkout, then verify Premium replacement access. In the admin subscriber report choose **Test**, the Philippine date, and **Premium**. A single purchase should add one confirmed Premium subscriber and ₱199 in test payments, with ₱0 in live revenue. Cross-check the report payment reference with PayMongo and export the PDF.
- Leave `PAYMONGO_MODE=disabled` where the demo plan flow is still in use. Only configure `live` after the team approves accepting real payments and has its live API key and webhook secret. Set the desired live checkout methods in `PAYMONGO_PAYMENT_METHODS`.
