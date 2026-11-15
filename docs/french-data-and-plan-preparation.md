# French's plan and reference-data preparation — 31 October 2026

The previous six-PR release is live. Frontend #16/#17/#18 and backend #11/#12/#13 are merged into main. Subscription APIs/screens, source fields and replacement comparisons are implemented. Historical pending-release statements in `consultation-follow-up.md` describe earlier work, not the current deployment.

This batch supplies a reviewable data catalogue, validates its payloads against the existing API schemas, and prepares the decisions needed before publication. It does not change live records or require a Vercel deployment.

## Confirmed demo prices and proposed benefits

French confirmed Free PHP 0, Standard PHP 99/month and Premium PHP 199/month as demo presentation values on 31 October 2026. Benefits and appliance limits remain proposals awaiting a separate group decision. These sample prices have no claim of market validation. No real payments are involved.

| Plan | Confirmed sample monthly price | Proposed appliance records | Proposed inclusions |
| --- | --- | --- | --- |
| Free | PHP 0 | 5 | Estimates, bill scanning, saving tips |
| Standard | PHP 99 | 15 | Free features plus saved chats, savings reports and printable guide |
| Premium | PHP 199 | 50 | Standard features plus replacement comparisons and 30-day challenge |

The current Free plan retains existing access to all features. The table describes a possible future allocation. Demo `included_features` and `appliance_limit` remain descriptive metadata; `access_enforced` remains false. AI provider quotas, failures and application cooldowns still apply to every plan. No plan promises unlimited AI. Proposed record limits count appliance records, not the sum of quantities.

Two draft API payloads are in `data/review-catalogue-2026-10-31.json`. PHP 99 is 9900 centavos; PHP 199 is 19900. Both are unpublished. The reserved Free plan is deliberately not included as a create/update payload.

After the group agrees, use the admin Plans screen to review existing codes first. Create missing drafts or edit an existing draft using its current version; do not overwrite a published plan or its historical receipts blindly. Publish only after checking the displayed price, benefits and demo notice. Feature enforcement is a separate implementation and review, including downgrade behavior that preserves existing records.

## Collected appliance evidence

The catalogue contains inactive create-preset payloads with exact models, source URLs, review date and usage assumptions. Hours are sample inputs; no household was measured.

| Exact model | Recorded power | Interpretation and source |
| --- | --- | --- |
| Panasonic F-405SS | 62 W | Manufacturer maximum. [Panasonic Philippines](https://www.panasonic.com/ph/consumer/air-solution/fan/stand/f-405ss.html). Specification found in the official search index; direct retrieval timed out. |
| Samsung QA43LS03HEGXXP | 69 W | Typical on-mode. [Samsung Philippines specifications](https://www.samsung.com/ph/lifestyle-tvs/the-frame/ls03he-43-inch-4k-samsung-vision-ai-smart-tv-qa43ls03hegxxp/). Its maximum and standby values are separate. |
| Philips 8718699627539 | 9 W | Electrical input for the exact AU-market SKU, not brightness-equivalent watts. [Philips specification](https://www.lighting.philips.com.au/consumer/p/led-bulb-9w-a60-e27-6500k-nondim/8718699627539). Official indexed specification; direct retrieval timed out. Verify local packaging/model before using it as a Philippine household preset. |
| Philips HD1172/07 | 1000 W | Rated heater-on power. [Philips Philippines](https://www.philips.com.ph/c-p/HD1172_07/classic-dry-iron). Thermostat cycling matters; the official page marks this legacy model discontinued. |

Reopen the sources and compare actual model labels before enabling a preset. Do not relabel a general fan/refrigerator preset as sourced using an unrelated exact model. These are reference examples, not purchase recommendations or proof of actual consumption.

For a real household record, collect: exact model, quantity, source/nameplate reference, watts basis (rated / typical / measured), observed use hours, observation dates, operating mode and limitations. For cycling equipment, collect measured kWh over a known interval or equivalent full-power hours. Keep identifying bill/account details out of the public repository.

Under the catalogue's explicitly assumed usage (one of each; 8 fan hours, 4 TV hours, 6 bulb hours, 0.25 equivalent heater-on hours daily), the 30-day estimates are 14.88, 8.28, 1.62 and 7.50 kWh respectively: 32.28 kWh total. These are calculation scenarios, not a measured household baseline or claimed savings.

## Utility-rate evidence and update procedure

The official [Visayan Electric October advisory](https://www.visayanelectric.com/post/visayan-electric-implements-erc-safeguards-to-cushion-october-rate-adjustment) reports PHP 15.30/kWh for residential customers. Its indexed article was reviewed on 31 October 2026; direct text extraction showed the title but omitted the article body. The [utility FAQ/rate archive](https://www.visayanelectric.com/customer-services/faq) describes average-rate assumptions, including Cebu City's local franchise tax.

The pack records the advisory as **evidence only**. Its exact service-period start/end, components and household applicability remain unconfirmed. It therefore has no `ElectricityRateCreate` payload and no guessed effective date. An article's publication date or month name is not a confirmed tariff start date. Do not treat it as a universal rate or an exact bill formula.

Recommended procedure pending adviser confirmation: check the official monthly schedule; record customer class, applicable dates, price/components, exact source and review date; compare with a redacted bill; have an admin add a new dated record. Preserve previous price records. Households explicitly choose whether to apply a reference rate; never silently rewrite their saved rate or historical bills. No reliable automatic API has been established in this work.

## Adviser message ready to send

> Good day, Sir/Ma'am. We have implemented WattTipid's demo subscription tracking, subscriber/income reports, source citations and replacement comparisons. The demo does not collect real money. We selected sample prices of Free PHP 0, Standard PHP 99/month and Premium PHP 199/month. The proposed limits are 5, 15 and 50 appliance records respectively, with benefits shown in the attached plan table. May we confirm whether this allocation is suitable for the capstone? For electricity rates, is an administrator-reviewed monthly update from the official utility schedule acceptable, or must the system fetch rates automatically? If automatic updates are required, which providers, schedule and fallback behavior should we support? Finally, which screen contained the long text mentioned during consultation, and what should be shortened? We will retain existing feature access until the plan rules are agreed and implemented.

This message is prepared only; it has not been sent.

## Lance's handoff

> The reference catalogue and demo plan table are ready for review. French confirmed demo prices of Free PHP 0, Standard PHP 99/month and Premium PHP 199/month; future limits and benefits remain proposals. Use the exact source labels and power assumptions; do not describe rated/max power as measured consumption. Please review how model/source/assumption text fits on phones, plan comparisons, demo labels, and printed reports. Current feature access is unchanged, so do not show plan locks or unlimited AI claims. Please identify the exact long-text screen with our adviser. Backend source storage, comparisons and demo APIs are already live; no new API is required for these review payloads.

## Verification and remaining work

Run from the backend repository:

```powershell
python -m app.scripts.check_review_catalogue
```

This command imports only schema modules, reads the JSON, validates draft plans/inactive presets and evidence-only rate status, and prints counts. It has no connection, import, seed or publication mode. No .env, credential, provider or household database is used.

Verification completed: catalogue validation (2 draft plans, 4 inactive presets, 1 evidence-only rate), mypy for the new checker, and a separate in-memory service journey. The journey preserved source dates/assumptions on round trips, hid drafts from household listings, reconciled the scenario to 32.28 kWh, and recorded a synthetic activation as 9900 centavos with real payments/access enforcement off. No rate was imported. No live database, API key, AI request, email or browser session was used. Existing 516 backend regressions passed for the preceding production release; that full suite was not repeated for this data/documentation batch.

Completed here: confirmed sample prices, proposed plan allocation, machine-readable draft payloads, four model-specific citations, a dated utility evidence record, an offline schema check and adviser/Lance handoffs. Still human-dependent: group approval of benefits/limits, actual household observations, confirmed utility dates and adviser clarification. Final mobile/print acceptance remains separate.
