# WattTipid Backend

WattTipid Backend is an asynchronous REST API built with FastAPI that powers the WattTipid energy-saving advisory web application.

---

## Overview

The backend handles core energy calculations, appliance tracking, user settings, JWT authentication with HTTP-only cookies, registration/email verification via SMTP, Redis caching & rate limiting, asynchronous AI background analysis sessions, and Server-Sent Events (SSE) streaming for an interactive LangChain AI agent (`WattBot`).

---

## Technology Stack

- **Web Framework**: FastAPI (`0.139.0`) & Uvicorn (`0.51.0`)
- **Database Engine**: MongoDB (Atlas/Local) via PyMongo (`4.13.2`) with typed Pydantic models
- **Caching & Session Storage**: Redis (`6.2.0`)
- **AI & Agent Infrastructure**: LangChain (`1.3.9`), `langchain-google-genai` (`4.3.2`) (Gemini LLM), DuckDuckGo Search (`ddgs` `9.5.3`)
- **Security & Authentication**: JWT (PyJWT/`python-jose`), Google OAuth 2.0 ID Token Verification (`google-auth`), `passlib` with `bcrypt` password hashing, rotating HTTP-only cookies
- **Email Infrastructure**: SMTP (`smtplib` + MIME HTML templates), FastAPI `BackgroundTasks`
- **Validation**: Pydantic v2
- **Testing**: `pytest` (`9.0.3`), `pytest-asyncio`, `httpx`
- **Containerization & Deployment**: Docker (Python 3.12-slim non-root image), Docker Compose, Nginx reverse proxy

---

## Architecture

The backend implements a layered architecture using the Repository Pattern, following a strict **Router → Service → Repository → Database** separation of concerns.
```
watt_tipid_backend/
├── app/
│   ├── constants/         # Domain constants and default configurations
│   ├── core/              # Config settings, logging middleware, security helpers
│   ├── database/          # MongoDB client connection, indexes, PyMongo setup
│   ├── dependencies/      # FastAPI dependency injection (Auth, Services, Repositories)
│   ├── exceptions/        # Custom exception classes and global exception handler
│   ├── middleware/        # Rate limiting middleware, logging context, CORS
│   ├── prompts/           # System prompt templates for AI Advisor & Saving Tips
│   ├── repositories/      # Encapsulated MongoDB data access (Pydantic-typed returns)
│   │   ├── appliance.py
│   │   ├── monthly_energy.py
│   │   ├── refresh_token.py
│   │   ├── saving_tip.py
│   │   ├── saving_tip_session.py
│   │   └── user.py
│   ├── routers/           # HTTP API routes (Auth, Energy, Agents, Tips, Settings)
│   │   ├── agent.py
│   │   ├── appliance.py
│   │   ├── auth.py
│   │   ├── contact.py
│   │   ├── dashboard.py
│   │   ├── saving_tip.py
│   │   └── user_settings.py
│   ├── schemas/           # Pydantic request/response validation contracts
│   ├── services/          # Business logic coordination & AI workflows
│   │   ├── agent_service.py
│   │   ├── appliance_service.py
│   │   ├── auth_service.py
│   │   ├── dashboard_service.py
│   │   ├── email_service.py
│   │   ├── saving_tip_service.py
│   │   ├── tool_executor.py
│   │   └── user_settings_service.py
│   ├── templates/         # HTML & plain-text email body templates
│   ├── tools/             # Request-scoped LangChain agent tools
│   ├── utils/             # Math logic for kWh/tariff cost calculations
│   └── main.py            # FastAPI initialization & ASGI app entrypoint
├── nginx/                 # Nginx reverse proxy configuration
├── tests/                 # Unit & integration test suite (14 test modules)
├── Dockerfile             # Multi-stage non-root container configuration
└── docker-compose.yml     # Local orchestration for API & Redis services
```

### Layer Responsibilities

- **Routers**: Handle HTTP requests/responses, validate Pydantic schemas, delegate execution to services.
- **Services**: Execute application business logic, coordinate workflow state transitions, construct LLM prompts, manage background processing.
- **Repositories**: Direct PyMongo interaction, query execution, document parsing into typed Pydantic models (`UserInDB`, `ApplianceInDB`, `SavingTipInDB`).
- **Database**: MongoDB collection definitions with automated compound indexes and Redis client connection management.

---

## Key Features & Subsystems

### 1. Database & Indexing Strategy
- **MongoDB Collections**: `users`, `refresh_tokens`, `appliances`, `monthly_energy`, `saving_tips`, `saving_tip_sessions`.
- **Indexes**:
  - `users`: Partial unique index on `google_id` (`{"google_id": {"$type": "string"}}`).
  - `refresh_tokens`: TTL index on `expires_at` (`expireAfterSeconds=0`).
  - `appliances`: Compound index on `[("user_id", 1), ("is_active", 1)]`.
  - `monthly_energy`: Compound unique index on `[("user_id", 1), ("month", 1)]`.
  - `saving_tips`: Compound index on `[("user_id", 1), ("status", 1)]`.
  - `saving_tip_sessions`: Compound index on `[("user_id", 1), ("started_at", -1)]`.

### 2. Authentication & Security
- **JWT & Google OAuth 2.0 Integration**: Supports native email/password authentication alongside Google OIDC ID Token verification (`POST /auth/google`) using `google-auth`. Automatically links Google accounts to existing email profiles or registers new users upon verification.
- **Cookie Security**: Emits `access_token` (15-min TTL) and `refresh_token` (7-day TTL) in `HttpOnly`, `SameSite` cookies.
- **Refresh Token Rotation**: Revokes previous token hash (`token_hash`) upon refresh and issues a fresh token pair.
- **Registration Verification**: 6-digit numeric OTP code sent via email, cached in Redis with a 5-minute TTL, rate limited to 3 failed attempts and a 60-second resend cooldown.
- **2-Tier Auth Cache**: `get_current_user` dependency checks Redis (`user:{id}`, 15-min TTL) prior to querying MongoDB.

### 3. Email Infrastructure
- **SMTP Worker**: Built on `smtplib.SMTP` with `STARTTLS`.
- **Async Execution**: Non-blocking dispatch via FastAPI `BackgroundTasks`.
- **Email Workflows**: Registration verification OTP, email change verification, and contact inquiry submissions.

### 4. AI & Agent Architecture (`WattBot`)
- **LLM Engine**: Powered by LangChain (`langchain-google-genai`) with Google Gemini.
- **User-Scoped Tools**:
  - `get_user_appliances`: Retrieves active household inventory.
  - `get_user_energy_summary`: Computes current total kWh and projected costs.
  - `add_user_appliance` / `update_user_appliance`: Modifies user inventory dynamically.
  - `delete_user_appliance`: Requires explicit user confirmation parameter (`confirmed=True`).
  - `web_search`: Live search via DuckDuckGo (`ddgs`).
- **SSE Event Streaming (`POST /agents/chat/stream`)**: Delivers real-time Server-Sent Events with execution timeline events (`token`, `tool_start`, `tool_end`, `activity`, `complete`, `error`).

### 5. Household Saving Tips State Machine
- **Analysis Lifecycle**: Asynchronous status transition (`IN_PROGRESS` → `COMPLETED` / `FAILED` / `OUTDATED`).
- **Snapshot Versioning**: SHA-256 hash generated from active appliance configurations. If household appliances change mid-analysis, the session is invalidated as `OUTDATED`.
- **24-Hour Cooldown**: Enforces a 24-hour waiting period between full AI household re-evaluations.
- **Calculated vs Reference Tips**:
  - `CALCULATED`: Dynamic PHP savings calculated via `(wattage_watts / 1000) * reduction_hours * 30 * electricity_rate`.
  - `REFERENCE`: Priority assignment based on appliance monthly kWh impact.

---

## API Endpoints

| Method | Path | Description | Authentication |
|---|---|---|---|
| `POST` | `/auth/register` | Initiates registration & sends OTP email | None |
| `POST` | `/auth/register/verify` | Verifies OTP code & creates user account | None |
| `POST` | `/auth/register/resend` | Resends OTP verification code | None |
| `POST` | `/auth/login` | Authenticates user & sets HttpOnly cookies | None |
| `POST` | `/auth/google` | Authenticates via Google OIDC ID token, links account, sets cookies | None |
| `POST` | `/auth/refresh` | Rotates refresh token & updates cookies | Cookie Auth |
| `POST` | `/auth/logout` | Revokes refresh token & clears cookies | Cookie Auth |
| `GET` | `/auth/me` | Fetches authenticated user profile | Cookie Auth |
| `GET` | `/energy/appliances` | Lists all appliances for authenticated user | Cookie Auth |
| `POST` | `/energy/appliances` | Registers a new appliance | Cookie Auth |
| `PUT` | `/energy/appliances/{id}` | Updates existing appliance details | Cookie Auth |
| `DELETE` | `/energy/appliances/{id}` | Deletes an appliance | Cookie Auth |
| `GET` | `/dashboard/summary` | Calculates real-time cost, score, and trends | Cookie Auth |
| `POST` | `/dashboard/monthly-trend` | Logs or updates a historical monthly energy record | Cookie Auth |
| `DELETE` | `/dashboard/monthly-trend/{month}` | Deletes historical monthly energy log | Cookie Auth |
| `GET` | `/user-settings/profile` | Retrieves user settings & electricity rate | Cookie Auth |
| `PUT` | `/user-settings/profile` | Updates basic profile information | Cookie Auth |
| `PUT` | `/user-settings/rate` | Updates custom electricity tariff rate (`₱/kWh`) | Cookie Auth |
| `POST` | `/user-settings/email/request` | Requests email address update & sends OTP | Cookie Auth |
| `POST` | `/user-settings/email/verify` | Verifies OTP and updates email address | Cookie Auth |
| `POST` | `/user-settings/password` | Verifies current password and sets new password | Cookie Auth |
| `POST` | `/agents/chat` | Sync AI agent chat interaction | Cookie Auth |
| `POST` | `/agents/chat/stream` | Async SSE streaming chat with activity timeline | Cookie Auth |
| `GET` | `/saving-tips` | Retrieves saving tips for latest completed session | Cookie Auth |
| `GET` | `/saving-tips/summary` | Aggregates potential monthly/yearly savings | Cookie Auth |
| `PUT` | `/saving-tips/{id}/status` | Updates saving tip lifecycle status | Cookie Auth |
| `GET` | `/saving-tips/analysis-status` | Checks active analysis session and cooldown status | Cookie Auth |
| `POST` | `/saving-tips/generate` | Starts async household AI analysis session | Cookie Auth |
| `POST` | `/contact` | Submits contact inquiry and sends notification email | None |
| `GET` | `/health` | Health check endpoint (verifies Redis connection) | None |
| `GET` | `/admin/users/summary` | Account counts for the admin dashboard | Admin |
| `GET` | `/admin/users` | Lists accounts (`search`, `role`, `status`, `page`, `page_size`) | Admin |
| `POST` | `/admin/users` | Creates a household or admin account | Admin |
| `GET` | `/admin/users/{id}` | Fetches one account (never includes credentials) | Admin |
| `PUT` | `/admin/users/{id}` | Edits account details or role | Admin |
| `PUT` | `/admin/users/{id}/status` | Suspends (signs out everywhere) or reactivates an account | Admin |
| `DELETE` | `/admin/users/{id}` | Permanently deletes an account and its household records | Admin |
| `GET` | `/content/{type}` | Published `tip`, `faq` or active `announcement` items | None |
| `GET` | `/admin/content/summary` | Total and published counts per content type | Admin |
| `GET` | `/admin/content` | Lists content, including drafts (optional `type` filter) | Admin |
| `POST` | `/admin/content` | Creates a tip, FAQ or announcement (draft by default) | Admin |
| `PUT` | `/admin/content/{id}` | Edits content, including publishing or unpublishing | Admin |
| `DELETE` | `/admin/content/{id}` | Permanently deletes a content item | Admin |
| `GET` | `/reference/appliance-presets` | Active common appliances for the add-appliance form | Cookie Auth |
| `GET` | `/reference/rates/current` | Each provider's rate in effect today | Cookie Auth |
| `GET` / `POST` | `/admin/reference/appliance-presets` | Lists or adds common appliances | Admin |
| `PUT` / `DELETE` | `/admin/reference/appliance-presets/{id}` | Edits, hides or deletes a common appliance | Admin |
| `GET` / `POST` | `/admin/reference/rates` | Lists rate history (with effective periods) or adds a rate | Admin |
| `PUT` / `DELETE` | `/admin/reference/rates/{id}` | Edits or deletes an upcoming rate (notes only once in effect) | Admin |
| `GET` | `/admin/users/{id}/household` | A household's appliances and bill history | Admin |
| `PUT` / `DELETE` | `/admin/users/{id}/appliances/{appliance_id}` | Corrects or removes one of the household's appliances | Admin |
| `PUT` / `DELETE` | `/admin/users/{id}/monthly-energy/{YYYY-MM}` | Corrects or deletes an existing month of bill history | Admin |
| `GET` | `/admin/reports/options` | Report types and the barangays/cities households are in | Admin |
| `GET` | `/admin/reports/{type}` | Generates `energy`, `users`, `appliances` or `savings` (`from_month`, `to_month`, `location`) | Admin |
| `GET` | `/admin/reports/{type}/export` | The same report as a CSV download | Admin |
| `GET` | `/system/status` | Maintenance, sign-up and AI switches for the household app | None |
| `GET` / `PUT` | `/admin/system/settings` | Reads or changes system and security settings | Admin |
| `POST` | `/admin/system/sign-out-everyone` | Ends every session except the acting admin's, immediately | Admin |
| `GET` | `/admin/system/overview` | Environment, service health, integrations (secrets masked), backup status | Admin |
| `POST` | `/admin/system/backups` | Records that a database backup was taken | Admin |
| `GET` | `/admin/system/audit-logs` | Admin actions and security events (`category`, `page`, `page_size`) | Admin |
| `POST` | `/support/feedback` | Sends feedback (topic, 1–5 rating, message) | Cookie Auth |
| `POST` | `/support/inquiries` | Sends a question or concern (topic, subject, message) | Cookie Auth |
| `GET` | `/support/tickets` | The household's own requests | Cookie Auth |
| `GET` | `/support/tickets/{id}` | One of the household's own requests with team replies (404 for others') | Cookie Auth |
| `GET` | `/admin/support/summary` | Counts by status and type, average feedback rating | Admin |
| `GET` | `/admin/support/tickets` | Queue of all requests (`kind`, `status`, `search`, `page`, `page_size`) | Admin |
| `GET` | `/admin/support/tickets/{id}` | A request with replies and status history | Admin |
| `POST` | `/admin/support/tickets/{id}/replies` | Replies to the household, optionally changing the status | Admin |
| `PUT` | `/admin/support/tickets/{id}/status` | Moves a request to `open`, `in_progress`, `resolved` or `closed` | Admin |

### Admin-Managed Content

The `content_items` collection holds three kinds of content that admins write and households read:

- **Tips** (`tip`): general energy-saving habits, optionally tagged with an appliance category. Shown on the Savings Tips page next to the AI recommendations.
- **FAQs** (`faq`): fixed question-and-answer pairs. Shown on the landing page and the AI Advisor page, labelled as official answers so they are never mistaken for AI-generated replies.
- **Announcements** (`announcement`): banners at the top of household pages, with an `info`, `success` or `warning` style and an optional `starts_at` / `ends_at` window.

New items are drafts until `is_published` is true, and `sort_order` controls display order (lowest first). `/content/{type}` is public and only ever returns published items, so drafts and scheduled announcements stay hidden.

### Reference Data & Household Maintenance

- **Common appliances** (`appliance_presets`): typical wattage and daily hours that households can pick when adding an appliance. Hiding a preset (`is_active: false`) removes it from the picker; appliances households already added are copies and never change.
- **Electricity rates** (`electricity_rates`): one record per provider per start date (`effective_from`, `YYYY-MM-DD`), always in `PHP/kWh`. A rate applies until the provider's next rate starts, and its status (`upcoming`, `current`, `past`) uses the Philippine calendar date. Once a rate takes effect it is kept as history: only its notes can change and it can't be deleted. Households can apply a current rate to their own settings.
- **Household data**: admins correct a household's appliances and bill history through the same services households use, scoped to that household's ID, so records can't move to another household or month. Correcting a month keeps the rate it was saved with.

### Admin Reports

Four reports cover household accounts only (admins are excluded), filtered by a month range of up to 24 months (default: the last six) and optionally one barangay/city:

| Report | Rows | Source |
|---|---|---|
| `energy` | Per month: households with a bill, total kWh, total bills, averages per household | `monthly_energy` |
| `users` | Per month: new household accounts and the running total | `users.created_at` |
| `appliances` | Per category: households, appliances, average wattage, estimated kWh and share (current snapshot, no period) | active `appliances` |
| `savings` | Per month: households analysed, analyses completed/failed, tips generated, estimated monthly savings | `saving_tip_sessions`, `saving_tips` |

Months follow the Philippine calendar. Totals are computed from the same records as the rows, and the CSV export is written from the same report object, so its headers, rows and totals always match the screen.

### System Settings, Security & Audit Log

Settings live in one `system_settings` document (`id: "global"`), cached in Redis for 60 seconds and cleared on every change. Unknown fields are rejected, so settings can't be used to change roles.

| Setting | Effect |
|---|---|
| `registration_open` | When false, `/auth/register` and creating a new account through Google sign-in return 403 |
| `ai_features_enabled` | When false, `/agents/chat`, `/agents/chat/stream` and `/saving-tips/generate` return 503 |
| `maintenance_mode`, `maintenance_message` | Households get 503 with the message on every route except `/auth/*`; admins are unaffected |
| `login_lockout_enabled`, `login_max_attempts` (3–20), `login_lockout_minutes` (1–1440) | Failed sign-ins per email are counted in Redis; reaching the limit returns 429 until the lock expires |

**Sign everyone out** revokes every refresh token except the acting admin's and saves `sessions_revoked_before`. Access tokens now carry `iat`, and any token issued before that time gets 401, so sessions end immediately rather than when the 15-minute access token expires. The acting admin's client refreshes silently.

**Audit log** (`audit_logs`, kept for a year): every admin action across accounts, content, appliances & rates, household data, settings and backups, plus automatic sign-in locks. Summaries are written by the app and never include passwords, codes, tokens or keys.

**Backups**: MongoDB Atlas free clusters (M0) have no automatic backups. Take one with `mongodump`, then record it under System → Status & backups so the team can see when the last one was made.

### Help & Support

Household feedback and inquiries are `support_tickets`. Each ticket stores the household's message and, inside the same document, the admin replies and every status change (`history`), so a reply can never be separated from the inquiry it answers. Households only ever read their own tickets (another household's ticket returns 404) and see replies signed with the admin's first name, never their email. A household can send at most 5 requests per hour. Deleting an account deletes its tickets.

### Roles & Admin Access

- Every user has a `role`: `user` (household, the default) or `admin`. Accounts created before roles existed have no `role` field and are treated as `user`.
- `get_current_admin` guards every `/admin/*` route and returns `403` for household accounts.
- Suspended accounts (`is_active: false`) get `403 This account has been suspended` on login and on every request, and their refresh tokens are revoked.
- Admins cannot change their own role, suspend themselves or delete themselves, so the admin area can't be locked out by accident.

**Creating the first admin.** Only admins can change roles in the app, so promote the first one from the command line. Register the account normally, point `.env` at the target database, then run:

```bash
python -m app.scripts.make_admin someone@example.com          # grant admin
python -m app.scripts.make_admin someone@example.com --revoke # back to household user
```

Alternatively, set `role: "admin"` on the user's document in MongoDB Atlas. The change applies on the user's next login (or within 15 minutes, when the Redis user cache expires).

---

## Environment Variables

Configured in `.env` (refer to `.env.example`):

| Category | Variable | Description | Default / Example |
|---|---|---|---|
| **App** | `env` | Case-sensitive environment mode (`dev` for local HTTP cookies) | `dev` |
| **Database** | `MONGODB_URL` | MongoDB connection URI | `mongodb://localhost:27017` |
| **Database** | `MONGODB_DATABASE` | Target database name | `watttipid_dev_demo` for local fixtures |
| **Cache** | `REDIS_URL` | Redis connection URL | `redis://localhost:6379/0` |
| **Security** | `JWT_SECRET` | Secret key for HS256 JWT signing | *(Keep Secret)* |
| **Security** | `GOOGLE_CLIENT_ID` | Google OAuth 2.0 Web Client ID for OIDC verification | `your-client-id.apps.googleusercontent.com` |
| **AI / LLM** | `GEMINI_API_KEY` | API key for Google Gemini LLM | *(Keep Secret)* |
| **AI / LLM** | `GEMINI_MODEL` | Model ID used by the existing Gemini adapter | See `.env.example` |
| **Tariff** | `DEFAULT_RATE` | Default rate in PHP per kWh (VECO published rate, effective Oct 23, 2026) | `14.89` |
| **Email** | `SMTP_HOST` / `SMTP_PORT` | SMTP server configuration | `smtp.gmail.com` / `587` |
| **Email** | `SMTP_USER` / `SMTP_PASSWORD` | SMTP authentication credentials | *(Keep Secret)* |
| **Email** | `SMTP_FROM_NAME` | Display name of the SMTP sender | `WattTipid` |
| **Email** | `CONTACT_FORM_RECIPIENT_EMAIL` | Contact-form recipient; defaults to `SMTP_USER` | Public project contact |

---

## Development Setup

Start with [the teammate setup guide](docs/local-development.md). It covers
Windows/PowerShell, isolated MongoDB/Redis, synthetic household/admin accounts,
the exact environment names, focused tests and bill-reader checks. The fixture
command refuses remote MongoDB URLs and non-development database names.

### Local Run with Virtual Environment

1. Navigate to the backend directory:
   ```bash
   cd watt_tipid_backend
   ```

2. Create and activate a Python 3.12 virtual environment:
   ```bash
   python3 -m venv .venv
   source .venv/bin/activate
   ```

3. Install dependencies:
   ```bash
   pip install -r requirements.txt
   ```

4. Set up `.env` from `.env.example` and update database credentials.

5. Launch the FastAPI Uvicorn development server:
   ```bash
   uvicorn app.main:app --reload --port 8005
   ```

### Docker Compose Run

Run API and Redis instances in isolated Docker containers:

```bash
docker compose up --build
```

For this container-only route, Redis is reached as
`redis://watt_tipid_redis:6379`, and MongoDB must be reachable from inside the API
container. The host-based setup in `docs/local-development.md` uses the loopback
URLs from `.env.example` instead.

---

## Testing & Verification

Run the test suite with disposable configuration (ignores `.env` and blanks provider/email credentials):

```bash
python -m app.scripts.check_backend
```

Run static type checking with `mypy`:

```bash
python -m mypy app --ignore-missing-imports
```

## License

Copyright (c) 2026 French Cyril B. Sambilad, Lance Eigenman Omega, RJ N. Roble, and John Lloyd E. Repolido, College of Computer Studies, University of Cebu – Main Campus. All rights reserved.

This repository is publicly available for portfolio and educational viewing purposes only. No permission is granted to copy, modify, distribute, or use the source code for commercial purposes without prior written permission.
