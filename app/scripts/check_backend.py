"""Run isolated regression checks without loading .env or using live services."""

import os
from pathlib import Path
import sys


def main() -> None:
    # Set before pytest/application imports. Individual tests install fake
    # Mongo/Redis/provider dependencies; no developer credentials are loaded.
    os.environ.update(PYTHON_DOTENV_DISABLED="1", env="dev", CORS_ORIGINS="http://localhost:3000",
        MONGODB_URL="mongodb://127.0.0.1:27017", MONGODB_DATABASE="watttipid_dev_checks",
        REDIS_URL="redis://127.0.0.1:6379/15", JWT_SECRET="isolated-test-key-not-for-running-a-server",
        GEMINI_API_KEY="", GEMINI_MODEL="gemini-3.5-flash-lite", GOOGLE_API_KEY="", GOOGLE_CLIENT_ID="",
        SMTP_USER="", SMTP_PASSWORD="", CONTACT_FORM_RECIPIENT_EMAIL="", DEMO_PLAN_LIMITS_ENABLED="false")
    os.chdir(Path(__file__).resolve().parents[2])
    import pytest
    raise SystemExit(pytest.main(sys.argv[1:] or ["-q"]))


if __name__ == "__main__":
    main()
