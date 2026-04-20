"""
Configuration — all settings from environment variables.
Copy .env.example to .env and fill in your credentials.
"""

from functools import lru_cache
from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    # ── App ──────────────────────────────────────────────────────────────────
    app_name: str = "WhatsApp Hiring Bot"
    environment: str = "development"          # development | production
    secret_key: str = "change-me-in-production"
    base_url: str = "https://yourdomain.com"  # public URL (for Stripe redirects)

    # ── Database ─────────────────────────────────────────────────────────────
    database_url: str = "sqlite+aiosqlite:///./hiring_bot.db"
    # For production use PostgreSQL:
    # database_url: str = "postgresql+asyncpg://user:pass@localhost/hiring_bot"

    # ── WhatsApp / Meta Cloud API ────────────────────────────────────────────
    # Get these from https://developers.facebook.com → your WhatsApp app
    whatsapp_verify_token: str = "my_verify_token_123"
    whatsapp_api_version: str = "v19.0"
    # NOTE: Each customer/tenant supplies their OWN access token + phone number ID
    # The platform-level token below is only used for demo mode
    whatsapp_demo_access_token: str = ""
    whatsapp_demo_phone_number_id: str = ""

    # ── Stripe ───────────────────────────────────────────────────────────────
    stripe_secret_key: str = "sk_test_..."
    stripe_publishable_key: str = "pk_test_..."
    stripe_webhook_secret: str = "whsec_..."

    # Pricing (in pence/cents — Stripe uses smallest currency unit)
    stripe_monthly_price_id: str = "price_monthly_xxx"   # create in Stripe dashboard
    stripe_annual_price_id: str  = "price_annual_xxx"

    # ── Notifications ────────────────────────────────────────────────────────
    smtp_host: str = "smtp.gmail.com"
    smtp_port: int = 587
    smtp_user: str = ""
    smtp_password: str = ""
    notification_email_from: str = "noreply@yourdomain.com"

    # ── Storage (CV uploads) ─────────────────────────────────────────────────
    # Local disk for dev; swap for S3/GCS in prod
    upload_dir: str = "./uploads"
    max_cv_size_mb: int = 10

    class Config:
        env_file = ".env"
        case_sensitive = False


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()