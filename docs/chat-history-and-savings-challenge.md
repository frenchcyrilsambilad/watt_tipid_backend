# Saved AI conversations and the 30-Day Savings Challenge

These APIs implement the two backend modules awaiting frontend screens. They
use the existing authenticated household account and MongoDB connection. No new
API keys, paid services, scheduled jobs or environment variables are needed.
This branch builds on backend appliance-quantity PR #8. The screens still need
to be connected and tested before the modules can be marked Done or released.

## Saved conversations

All endpoints require the existing access-token cookie. A household can only
read, send to, or delete its own conversations. Another household receives 404.
Reading or deleting history does not invoke Gemini and works when AI generation
is disabled. Sending still respects the existing AI-enabled system setting.

| Method | Path | Purpose |
| --- | --- | --- |
| POST | `/agents/conversations` | Create a conversation with `{ "title": "Fan savings" }`; title is optional. Returns 201 with its ID. |
| GET | `/agents/conversations?limit=20&offset=0` | Newest-updated first; summary includes ID, title, timestamps and turn count. Limit 1–50, offset 0–10000. |
| GET | `/agents/conversations/{id}` | Restore ordered turns, `busy` and any `pending_turn`. |
| DELETE | `/agents/conversations/{id}` | Erase text and hide the conversation. Returns 204; 409 while a reply is in progress. |
| POST | `/agents/chat` | Send one persistent turn and receive JSON. |
| POST | `/agents/chat/stream` | Send one persistent turn and receive existing SSE events. |

### Send and restore

1. Create a conversation when the user chooses New chat. Keep its ID while
   viewing the thread, and restore the list from the API after a reload.
2. Generate a fresh UUID request ID for each deliberate send.
3. Send this body to either chat endpoint:

```json
{
  "conversation_id": "<UUID returned by conversation creation>",
  "request_id": "<fresh UUID for this send>",
  "message": "How can I reduce my fan's electricity use?"
}
```

4. JSON replies contain `message`, `conversation_id` and `request_id`. The SSE
   `complete` event contains those two IDs; token/activity/tool events keep their
   existing shape. A completion event is emitted only after saving the answer.
5. On reload, fetch the detail endpoint and hydrate the chat from `turns`.
   Each turn contains `request_id`, `user_message`, `assistant_message`,
   `status`, `created_at` and `finished_at`. Render the user message, and render
   the assistant message only for `completed` turns. Failed/interrupted turns
   should offer an explicit retry after checking any appliance changes.
6. `pending_turn` is null or contains `request_id`, `user_message`, `created_at`
   and status `pending`/`interrupted`. Show it after reload so the question does
   not disappear while its reply is running. Poll detail while `busy` is true;
   do not automatically resubmit a pending request.

Both IDs must be supplied together. Message length is 1–5000 trimmed characters.
For a persistent conversation, the server uses the latest five completed
exchanges as context (at most 5000 characters per message). It ignores submitted
client `history`, so the frontend cannot inject a fabricated assistant record.
Only the server's final generated reply is stored; partial streamed output is
not treated as a completed answer. Tool execution details are not part of the
saved display transcript.

### Retry and reset behavior

- Retrying an uncertain **successful** send with the same request ID and same
  text replays the saved answer, without another model call or tool execution.
- Reusing an ID with different text returns 409. An in-progress conversation
  also returns 409 before SSE headers are sent.
- After a failed/interrupted send, the old ID returns 409. An explicit retry
  uses a **new** ID. AI tools may already have changed an appliance before an
  interrupted answer, so refresh appliances and show that possibility first.
  This API does not promise exactly-once execution of tools across failures.
- Each generation has a 90-second timeout and a five-minute database lease.
  Disconnects release the lease when observed. If the process is terminated,
  the next new request after lease expiry records the old attempt as interrupted.
  An expired worker cannot overwrite the new worker's answer.
- Start a new conversation after 100 attempts. Each answer is bounded to 20,000
  characters so a conversation remains comfortably below MongoDB's document
  limit, including worst-case UTF-8 text. History is never silently truncated.
- Reset/New chat must create a new conversation ID, not reuse the old ID with
  an empty browser history. Delete is available when the user wants to erase it.

Old clients that omit **both** IDs retain the stateless chat contract and are
not silently migrated into a server conversation. Their JSON reply remains
`{ "message": "..." }` and their SSE completion remains `{ "type": "complete" }`.
Existing browser-only chats cannot be recovered from the database.

## 30-Day Savings Challenge

The server starts exactly 30 elapsed days from its current UTC timestamp.
Dates, status and results cannot be provided by the client. Philippines bill
dates are interpreted at UTC+08:00. One household may have one open challenge;
an elapsed challenge remains open until completed or cancelled.

| Method | Path | Purpose |
| --- | --- | --- |
| POST | `/challenges` | Start with the most recent eligible saved bill. |
| GET | `/challenges?limit=20&offset=0` | Newest-started first, including closed challenges; same bounded pagination as history. |
| GET | `/challenges/{id}` | Restore goal, dates, elapsed days, bill snapshots and result. |
| POST | `/challenges/{id}/complete` | Attach an eligible next bill and calculate the final result. |
| POST | `/challenges/{id}/cancel` | Close an unfinished challenge without claiming savings. |

### Start

Fetch the household's existing `/bills` list. Select the latest bill whose
billing period has ended, then send:

```json
{
  "baseline_bill_id": "<saved bill UUID>",
  "goal_reduction_percent": 10,
  "request_id": "<fresh UUID for this start action>"
}
```

The reduction goal defaults to 10%, and must be greater than 0 and at most 100%.
A repeated identical start request returns the same challenge, including after
cancellation/completion. A new ID while another challenge is open returns 409.
Use a new request ID for a genuinely new challenge. Unique database indexes
enforce this even if two requests arrive together.

The response includes `id`, `request_id`, `status`, `phase`, `started_at`,
`ends_at`, `finished_at`, `days_elapsed`, `days_remaining`,
`goal_reduction_percent`, `target_daily_kwh`, `baseline`, `follow_up`, `result`.
Baseline and follow-up are snapshots with bill ID, provider, period dates,
inclusive day count, kWh, amount, kWh/day and effective total price/kWh.

### Show progress and upload the next bill

- `status: active`, `phase: in_progress`: show dates, goal, elapsed/remaining
  days and target average kWh/day. Do not invent live measured savings.
- After 30 days, `phase: awaiting_bill`: prompt the user to scan or enter the
  next bill through the existing My Bills workflow and save/review it there.
  There is no automatic success or failure at midnight.
- Send `{ "follow_up_bill_id": "<saved next bill UUID>" }` to complete.
  The server checks account ownership, same provider, a later non-overlapping
  period, no future period end, and coverage of the challenge's end date.
  A bill before the challenge ends cannot complete it. If no qualifying bill
  has arrived, keep showing Awaiting next bill.
- `status/phase: completed`: show the frozen comparison. Repeating completion
  with the same bill is safe; choosing another bill returns 409.
- `status/phase: cancelled`: show the cancellation date, without a savings
  result. Starting another challenge is then allowed.

All challenge IDs and bill IDs are scoped to the signed-in household. Missing
or foreign records return 404. Invalid evidence returns 422. An elapsed-time or
state conflict returns 409 with a human-readable detail.

### Result calculations

Billing periods use **inclusive days**, matching My Bills. Goal achievement
compares unrounded average daily kWh, not raw totals from different-length bills:

```
daily reduction % = (baseline kWh/day - follow-up kWh/day) / baseline kWh/day * 100
goal achieved = daily reduction % >= goal reduction %
raw kWh saved = baseline kWh - follow-up kWh
raw pesos saved = baseline amount - follow-up amount
30-day kWh saved = (baseline kWh/day - follow-up kWh/day) * 30
30-day pesos saved = (baseline pesos/day - follow-up pesos/day) * 30
usage effect = raw kWh saved * (baseline amount / baseline kWh)
rate and other charges effect = raw pesos saved - usage effect
```

Positive savings mean a reduction; negative savings mean an increase. Display
negative results as increases, not as zero savings. `usage_effect_php` and
`rate_and_other_charges_effect_php` explain the raw peso difference at the
baseline effective price. Effective price includes all bill charges, not just
the utility's energy tariff. The response's `explanation` spells out these
limits. The normalized 30-day amounts are comparisons, not an independently
metered bill for exactly the challenge window, and do not prove causation.

Example: a baseline of 300 kWh / PHP 3600 over 30 days and follow-up of
248 kWh / PHP 2976 over 31 days saves 52 raw kWh / PHP 624, with a 20% reduction
in average daily consumption. The normalized 30-day comparison is 60 kWh /
PHP 720. A 10% goal succeeds. A shorter bill with unchanged daily consumption
does not meet that goal even if its raw total is lower.

The baseline freezes when the challenge starts; follow-up and results freeze
when it completes. Editing/deleting a bill later cannot change a historic result.
Deleting an account removes its conversations and challenges as well as its
existing household records. Challenge documents retain no uploaded bill image.

## Validation and frontend handoff

`tests/test_conversations_and_challenges.py` exercises authenticated API requests
through real repositories against isolated in-memory MongoDB, with simulated
AI replies and an injectable clock. Existing quantity and application tests
must also pass. Tests never connect to Atlas, Upstash, Google AI or email.

Lance can build the history list/restore/reset/retry screens and the challenge
start/progress/next-bill/result screens independently once this backend is
available. Test a reload after a successful and interrupted chat, another
household's access, duplicate clicks, different-length bills, increased usage,
cancellation, phone layout and keyboard navigation. Keep whole modules For
Review until both API and screens are verified together.
