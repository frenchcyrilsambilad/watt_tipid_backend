# Teammate setup: isolated WattTipid backend

Run these steps from the backend repository. Use Python 3.12 and the frontend's
existing Node setup. This guide uses a separate local MongoDB database and Redis;
the seed command does not use the database URL in `.env`.

## 1. Install and prepare settings (Windows PowerShell)

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
if (!(Test-Path .env)) { Copy-Item .env.example .env }
```

Edit `.env` locally. The exact names read by `app/core/config.py` include:

```dotenv
env=dev
CORS_ORIGINS=http://localhost:3000
MONGODB_URL=mongodb://127.0.0.1:27017
MONGODB_DATABASE=watttipid_dev_demo
REDIS_URL=redis://127.0.0.1:6379/0
JWT_SECRET=replace-with-your-random-local-secret
DEFAULT_RATE=14.89
GEMINI_MODEL=gemini-3.5-flash-lite
GEMINI_API_KEY=
SMTP_HOST=smtp.gmail.com
SMTP_PORT=587
SMTP_USER=
SMTP_PASSWORD=
```

`env`, `MONGODB_DATABASE` and `DEFAULT_RATE` are case-sensitive names. `ENV`,
`MONGODB_DB_NAME` and `DEFAULT_ELECTRICITY_RATE` do not configure this app.
Choose a random JWT secret for this local installation. `.env` is Git-ignored.
The model above matches the project's current configuration; use an enabled model
in your own Gemini project if your project differs.

Only Gemini features need `GEMINI_API_KEY`. SMTP is needed for real registration,
verification and contact delivery; the synthetic accounts below already exist
and do not send email. Google sign-in needs an OAuth client configured for the
frontend origin; password login works for the seeded accounts without it.

## 2. Start local data services

Use locally installed MongoDB and Redis, or start dedicated Docker containers:

```powershell
docker run --name watttipid-dev-mongo -p 127.0.0.1:27017:27017 -d mongo:8
docker run --name watttipid-dev-redis -p 127.0.0.1:6379:6379 -d redis:7
```

If those named containers already exist, use `docker start` for them. Keep the
same local hostnames in `.env`. No Atlas or Upstash credentials are needed for
these development fixtures.

## 3. Create reproducible demo accounts and bills

```powershell
.\.venv\Scripts\python.exe -m app.scripts.seed_demo --database watttipid_dev_demo
```

Enter a **new local demo password** (12–72 UTF-8 bytes), then repeat it. The three
demo accounts share that local password. The command creates:

| Account | Purpose | Data |
| --- | --- | --- |
| `demo.household.a@example.com` | Household with falling consumption | Five appliance records with quantities, two bills |
| `demo.household.b@example.com` | Separate household with rising consumption | Its own five appliances and two bills |
| `demo.admin@example.com` | Local administration | Admin role, no household bills |

Bills use two distinct, ended months and explicitly reviewed billing days.
Names/locations and all usage/bill figures are synthetic. IDs are stable; reruns
insert missing records without changing existing passwords or local edits. The
command refuses non-loopback URLs and names without the `watttipid_dev_` prefix.
For a fresh dataset, choose another development database name and point the local
app at that same name. No cleanup or collection-drop command runs automatically.

## 4. Run the app and connect the frontend

```powershell
.\.venv\Scripts\python.exe -m uvicorn app.main:app --reload --host 127.0.0.1 --port 8005
```

Use the frontend's existing backend-URL setting to point its local development
server at `http://localhost:8005`, then sign in with one of the demo accounts.
Keep CORS aligned with the actual frontend origin. The API uses local HTTP cookies
when `env=dev`. Open `http://localhost:8005/docs` for the endpoint contract.

The demo data supports bill comparison, appliance calculations, dashboard totals,
household isolation and admin corrections. AI operations additionally need your
own local Gemini key. Challenge completion remains server-timed: automated tests
use an injected clock instead of changing dates in any shared database.

Linux/macOS use `python3.12 -m venv .venv` and `.venv/bin/python` in place of the
Windows executable path; the module commands and environment names are the same.

## 5. Run isolated regression checks

```powershell
.\.venv\Scripts\python.exe -m app.scripts.check_backend
.\.venv\Scripts\python.exe -m mypy app --ignore-missing-imports
```

Focused bill checks:

```powershell
.\.venv\Scripts\python.exe -m app.scripts.check_backend -q tests/test_bills.py tests/test_bill_processing_reliability.py tests/test_demo_seed.py
```

The check runner disables `.env` loading, replaces service configuration with
disposable values and blanks AI/email credentials before pytest imports the app.
The suite uses in-memory MongoDB, simulated Redis and provider responses. The
fixture tests validate the seed's record relationships, rerun behavior and real
password/cookie sign-in for all three demo roles against in-memory storage. They
do not claim that a particular laptop already has MongoDB/Docker installed.

## 6. Check OCR against an authorized bill

Use a redacted file that you are permitted to send to your Gemini project. Review
the original locally and record expected provider, period, printed day count,
kWh, payable amount and due date. Compare them against `/bills/extract` before
saving. Scanning itself does not save a bill or image.

Important VECO distinctions:

- **Period From / Period To** are meter-reading period dates.
- **Billed kWh** is consumption; meter register values and average daily kWh are
  different numbers.
- **No of Days** may differ from inclusive date counting. Send the reviewed
  `billing_days` value back when saving.
- The payable **TOTAL AMOUNT DUE** near the payment due date can differ from
  **CURRENT BILL** and tax-summary totals because of balances or credits.

One matching bill is one checked example, not an accuracy percentage for all
VECO bills. Add more authorized layouts/photos, including unreadable examples,
to the acceptance evidence. Keep bill files and keys out of Git.

## Data maintenance and handoff

MongoDB startup creates the existing indexes. New bill fields are optional for
legacy documents; no destructive migration is required. Back up bills,
monthly history, recommendation sessions/tips/guards and challenge records
together. Challenge snapshots intentionally preserve the bill facts used at
start/completion, while new recommendations read current saved bills.

See [the bill-processing API handoff](bill-processing-reliability.md) for Lance's
new UI fields and replacement/history behavior. Deployment of this branch is a
separate reviewed step; local configuration does not change Vercel settings.
