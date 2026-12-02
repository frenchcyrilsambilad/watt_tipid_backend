"""
Configuration variables
"""

import os
from typing import Literal
from dotenv import load_dotenv

load_dotenv()


ENV = os.getenv("env")
CORS_ORIGINS = [
    origin.strip().rstrip("/")
    for origin in os.getenv("CORS_ORIGINS", "http://localhost:3000").split(",")
    if origin.strip()
]
MONGODB_URL = os.getenv("MONGODB_URL")
MONGODB_DATABASE = os.getenv("MONGODB_DATABASE", "")

REDIS_URL = os.getenv("REDIS_URL", "redis://localhost:6379")

JWT_SECRET = os.getenv("JWT_SECRET", "")
JWT_ALGORITHM = os.getenv("JWT_ALGORITHM", "HS256")

ACCESS_TOKEN_EXPIRE_MINUTES = int(os.getenv("ACCESS_TOKEN_EXPIRE_MINUTES", "15"))
REFRESH_TOKEN_EXPIRE_DAYS = int(os.getenv("REFRESH_TOKEN_EXPIRE_DAYS", "7"))

GOOGLE_CLIENT_ID = os.getenv("GOOGLE_CLIENT_ID", "")

DEFAULT_RATE = float(os.getenv("DEFAULT_RATE", "14.89"))  # VECO published rate, effective Oct 23, 2026
DEMO_PLAN_LIMITS_ENABLED = os.getenv("DEMO_PLAN_LIMITS_ENABLED", "").lower() in {"1", "true"}

PAYMONGO_MODE = os.getenv("PAYMONGO_MODE", "disabled").strip().lower()
PAYMONGO_SECRET_KEY = os.getenv("PAYMONGO_SECRET_KEY", "").strip()
PAYMONGO_WEBHOOK_SECRET = os.getenv("PAYMONGO_WEBHOOK_SECRET", "").strip()
PAYMONGO_RETURN_ORIGIN = os.getenv("PAYMONGO_RETURN_ORIGIN", "").strip().rstrip("/")
PAYMONGO_PAYMENT_METHODS = list(dict.fromkeys(
    method.strip() for method in os.getenv("PAYMONGO_PAYMENT_METHODS", "qrph").split(",") if method.strip()
))
# Test mode only: simulate PayMongo Hosted Checkout while the merchant account is waitlisted.
PAYMONGO_SIMULATOR = os.getenv("PAYMONGO_SIMULATOR", "").strip().lower() in {"1", "true"}
AFFILIATE_URL_CS_U9CKQ = os.getenv("AFFILIATE_URL_CS_U9CKQ", "").strip()
AFFILIATE_URL_HT220IVFBPH = os.getenv("AFFILIATE_URL_HT220IVFBPH", "").strip()

GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "")

SMTP_HOST = os.getenv("SMTP_HOST", "smtp.gmail.com")
SMTP_PORT = int(os.getenv("SMTP_PORT", "587"))
SMTP_USER = os.getenv("SMTP_USER", "")
SMTP_PASSWORD = os.getenv("SMTP_PASSWORD", "")
SMTP_FROM_NAME = os.getenv("SMTP_FROM_NAME", "WattTipid")
CONTACT_FORM_RECIPIENT_EMAIL = os.getenv(
    "CONTACT_FORM_RECIPIENT_EMAIL", SMTP_USER
)

EMAIL_VERIFICATION_EXPIRE_MINUTES = int(
    os.getenv("EMAIL_VERIFICATION_EXPIRE_MINUTES", "5")
)
EMAIL_VERIFICATION_RESEND_SECONDS = int(
    os.getenv("EMAIL_VERIFICATION_RESEND_SECONDS", "60")
)
EMAIL_VERIFICATION_MAX_ATTEMPTS = int(os.getenv("EMAIL_VERIFICATION_MAX_ATTEMPTS", "3"))

COOKIE_SECURE: bool
COOKIE_SAMESITE: Literal["lax", "strict", "none"]

if ENV == "dev":
    COOKIE_SECURE = False
    COOKIE_SAMESITE = "lax"
else:
    COOKIE_SECURE = True
    COOKIE_SAMESITE = "none"
