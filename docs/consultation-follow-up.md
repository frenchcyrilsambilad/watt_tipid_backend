# Consultation follow-up — 30 October 2026

**Status update — 31 October 2026:** frontend #16/#17/#18 and backend #11/#12/#13 are merged and live. Later statements in this document about pending pushes, reviews or release approvals are historical. The next data/plan preparation and remaining human decisions are recorded in [French's preparation handoff](french-data-and-plan-preparation.md). Current access remains unchanged; subscriptions remain demo-only.

**Price decision — 31 October 2026:** French confirmed demo monthly prices: Free PHP 0, Standard PHP 99, Premium PHP 199. Later references to unapproved prices are historical. Benefits, appliance limits and automatic-rate requirements remain pending.

Source: the group's consultation notes and unverified transcript draft. Clear requests are tracked below; uncertain speech is not treated as a confirmed requirement. The group has confirmed **demo subscriptions only, with no real charges**. Demo prices are confirmed: Free PHP 0, Standard PHP 99/month and Premium PHP 199/month. Benefits, appliance limits and automatic-rate requirements remain pending.

## French and Lance's full work list

| Work | French — backend, integration and data | Lance — UI/UX and presentation | Current evidence / remaining work |
| --- | --- | --- | --- |
| Savings report | Keep bill totals and reviewed day counts consistent; deploy reviewed backend #11 after approval | Demonstrate previous/current bills, kWh change, savings and PDF output | Implemented in existing frontend; frontend #16/#17 and backend #11 still await merging. New full acceptance demo remains. |
| Support reply flow | Check ownership, admin replies, unread/read state and persistence | Clearly distinguish technical support from energy advice; show where replies arrive | API journey passed with separate disposable household/admin accounts. New frontend adds AI-adviser link, technical defaults, reply location and refresh every 30 seconds while visible. Browser verification pending. |
| Subscription business reports | Build demo enrolment/payment records; subscriber totals, counts by plan and simulated income must reconcile, exclude admins and distinguish sample income from real money | Plan comparison, demo subscription controls, business-report cards and clear printed exports | Demo tracking, configurable plan API, subscriber counts, simulated income and CSV are implemented in the next backend branch; see `demo-subscriptions.md`. 509 tests and a signed-in API journey pass. No real income is fabricated; frontend screens and final plan definitions remain pending. |
| Plan inclusions | Enforce approved appliance/feature/AI limits on the server, preserve access to existing records, test upgrades/downgrades | Explain each plan and actual limits; keep account settings and support available; show upgrade/value journey | Demo prices are confirmed (Free PHP 0, Standard PHP 99/month, Premium PHP 199/month). Benefits and appliance limits remain pending. Existing access is unchanged and every demo response says `access_enforced: false`. |
| Appliance sources | Store source name, exact URL, review date and usage assumptions; retain compatibility with existing records | Show source details to admins and households; clearly flag missing citations and keep actual inputs editable | Implemented in this branch and companion frontend. Existing records remain unsourced until a person checks them. |
| Electricity-rate sources | Preserve dated rate history; allow citation corrections without rewriting historical prices | Show provider, rate, effective date, source and limitations before a user applies it | Source fields implemented. **Automatic fetching not implemented**; no reliable API has been established or required with certainty. |
| Realistic demo data | Gather real model labels or meter readings and actual usage; verify calculations | Explain average operating power and cycling, label each demo scenario honestly | Existing seed remains synthetic. Real household inputs still need collection from the group; do not present sample numbers as measurements. |
| Replacement comparisons | Compare equal usage and units at saved household rate; monthly/annual savings, purchase cost, 3-year net savings and simple payback | Show a model/scenario form, side-by-side numbers and assumptions, including higher-cost outcomes | Implemented. Owner-scoped, deterministic, no AI/provider call or appliance mutation. Age is context, not an invented efficiency factor. |
| Printable household tips | Keep estimates tied to their saved basis; exclude outdated/stale tips | Printable guide with checklist, priority, effort, assumptions and source links | Implemented at `/savings-guide`. Visual and PDF-layout verification pending; no measured bill-savings claim. |
| Admin report presentation | Preserve exact row/totals calculations and existing CSV export | Add readable headings, filters, generated time, print/PDF output and table layout | Print/PDF control and print table styles implemented. Visual/PDF checks pending. Subscription report itself remains pending. |
| Announcements | Verify publish/schedule filtering and ascending display order | Check warning amber, information blue and success green on household screens | Existing code already has these rules and colours; do a real browser demonstration before marking adviser acceptance done. |
| Long text | Provide any required structured fields/data | Identify the exact screen from the attending groupmate; shorten it with useful headings/icons | **Screen unidentified.** Do not guess which feature should be redesigned. |
| Admin-created users / maintenance | Keep existing behaviour until group clarifies exact requested change | Identify demonstrated control and expected login behaviour | **Not a confirmed removal/change request.** No controls deleted and maintenance/security unchanged. |
| Module tracker | Record evidence and deployment state, not assumptions | Supply screenshots and complete free/paid journeys | Original document: 12 household + 7 admin = 19 role-module points. There are 18 named groups because User Management counts for both roles. Do not add subscription modules to the denominator without approval or claim a completion percentage without auditing all 19. |
| Full demonstration | Fresh account → profile → appliances → bill → tips/adviser/challenge → next bill → savings output; support request → reply; demo subscription → report | Run the same journey on desktop and a real iPhone; make start/end and free/paid differences clear | Final acceptance run pending. The user prefers feature completion before that final run; focused regression checks continue during development. |

## New backend contract

`POST /energy/appliances/{appliance_id}/replacement-comparison` requires authentication and an active appliance owned by the current household. It accepts:

```json
{
  "replacement_name": "Candidate model / scenario",
  "replacement_wattage_watts": 700,
  "purchase_cost_php": 60000,
  "existing_age_years": 12,
  "source_name": "Exact model energy label or specification",
  "source_url": "https://example.com/model-specific-source"
}
```

These numbers are a **synthetic calculation example**, not a universal air-conditioner rating or supplier recommendation. Cost covers all units being replaced. Existing watts, usage hours, quantity and rate come from the household records. Both scenarios use 30 days/month. A non-saving scenario retains negative savings; payback is null when savings are zero/negative or the purchase cost is unknown. Age does not alter the calculation. Installation/maintenance/financing and future rate changes are excluded.

Preset and rate create/update/read responses now support optional `source_name`, `source_url`, `source_checked_on` (ISO date or null), and `assumptions`. Old records/clients remain valid. Citations can be corrected on historical rates without changing price or effective date. A public HTTP(S) URL without embedded credentials is required when provided. The review date cannot be future-dated. Metadata records an admin's citation; it is not automatic certification of a manufacturer's claim.

## Sources and collection procedure

- [Philippine DOE PELP](https://pelp.eumb.ph/) and its [product directory](https://pelp.eumb.ph/product-list): locate the **exact model's** energy label. A link to the home page alone does not substantiate a particular wattage.
- [Virginia Cooperative Extension: estimating appliance energy use](https://www.pubs.ext.vt.edu/2901/2901-9014/2901-9014.html): wattage × operating hours / 1000 gives daily kWh; refrigerator compressor operation differs from time plugged in.
- For each actual household example, record model/capacity, nameplate watts or measured average watts, source/photo reference, usage hours, quantity, measurement dates, and limitations. Use comparable models and conditions. A refrigerator's 24 plugged-in hours at maximum compressor wattage is not an average-consumption measurement.
- For rates, retain the official utility advisory URL, provider/customer class, effective date, components included and date reviewed. Do not silently substitute a national average or an old monthly rate. Applying a reference rate remains an explicit household action.

## Verification of this batch

- 481 backend tests passed; mypy passed for 126 source files.
- Companion frontend: 20 regression tests, TypeScript and lint passed; Next.js Webpack production build passed. Default local Turbopack failed starting its worker; no build-script/dependency change was made.
- Disposable in-memory API journey: household signs in → submits technical request → separate admin replies → unread reply visible → household opens reply → badge clears. Another household receives 404 for that request and for replacement comparison of the first household's appliance.
- Source metadata passed an admin create → household read round trip. Replacement API returned the expected savings and made no external AI requests.
- **Browser and print preview are not verified in this batch** because local browser use is disabled in Work settings. No customer data, private credentials, live database, or real payments were used.

## Review / release order

Existing reviewed frontend #16 → backend #11 → frontend #17 must land first. This backend branch is based on #11; the companion frontend branch is based on #17. Release this new backend before its companion frontend so replacement comparisons have an API. All production merges are still pending user approval. No subscription prices, existing access limits, admin roles, accounts or maintenance controls have changed.


## French's next backend batch - 31 October 2026

The demo subscription backend and business reports are implemented; see [Lance's endpoint/UX handoff](demo-subscriptions.md). Plan names, prices and inclusions are configurable rather than hard-coded as approved values. Existing feature restrictions remain off. Validation: 509 isolated tests, mypy across 130 source files, and a cookie-authenticated disposable-account journey through activation, duplicate retry, reports, cancellation and CSV export. Lance can build his demo interfaces against this contract in parallel with final plan decisions. No production merge/deployment has been performed.


## Frontend handoff follow-up

Lance reports two local frontend commits (`7e4f13d`, `461f7e7`) with UI polish and demo plan screens. GitHub frontend #18 has not yet received those commits, so their build/print/journey results remain teammate-reported pending independent code review. The local repository folder has been requested from French.

The two backend issues in that handoff are fixed in backend #13: saved-tip reads/updates work without Gemini configuration, and nested subscription timestamps retain UTC after MongoDB reads. The default MongoDB codec is now explicitly covered. Validation: 516 isolated tests, clean type checking and a signed-in disposable-account check. No production merge or live data change was made.
