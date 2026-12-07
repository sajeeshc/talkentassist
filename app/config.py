from pydantic_settings import BaseSettings
from functools import lru_cache


class Settings(BaseSettings):
    app_name: str = "Talkent Assist"
    app_env: str = "development"
    app_url: str = "http://localhost:8000"
    # Development default - MUST be overridden in production via SECRET_KEY env var
    secret_key: str = "dev-only-insecure-key-change-in-production"

    # Database
    database_url: str = "sqlite+aiosqlite:///./chatbot.db"

    # OpenAI
    openai_api_key: str = ""
    openai_model: str = "gpt-4o-mini"

    # WhatsApp is configured per-bot (not globally); optional Meta App Secret for X-Hub-Signature-256 verification
    whatsapp_app_secret: str = ""

    # Stripe (only secret key required - products/prices created automatically)
    stripe_secret_key: str = ""
    stripe_webhook_secret: str = ""  # Optional, for production webhook verification

    # Razorpay billing
    razorpay_key_id: str = ""
    razorpay_key_secret: str = ""
    razorpay_webhook_secret: str = ""  # Optional, for production webhook verification
    razorpay_currency: str = "INR"  # INR is default for Indian Razorpay accounts
    razorpay_subscription_total_count: int = 120  # 10 years of monthly billing
    razorpay_plan_starter: str = ""  # Optional existing Razorpay plan IDs

    # Email / SMTP
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_user: str = ""
    smtp_password: str = ""
    smtp_from_email: str = ""  # Defaults to smtp_user if empty

    # SendGrid (preferred over SMTP when set)
    sendgrid_api_key: str = ""  # API Key or API Key SID
    sendgrid_api_secret: str = ""  # API Key Secret (if using SID)
    sendgrid_from_email: str = ""  # e.g. noreply@yourdomain.com
    razorpay_plan_pro: str = ""
    razorpay_plan_enterprise: str = ""

    # Rate limits
    rate_limit_free: str = "30/hour"
    rate_limit_starter: str = "120/hour"
    rate_limit_pro: str = "500/hour"
    rate_limit_enterprise: str = "5000/hour"

    # RAG Configuration
    embedding_model: str = "text-embedding-3-small"
    embedding_dimensions: int = 1536
    default_chunk_size: int = 512
    default_chunk_overlap: int = 50
    max_chunks_per_query: int = 5
    similarity_threshold: float = 0.2
    max_document_size_mb: int = 10

    # JWT
    jwt_algorithm: str = "HS256"
    jwt_expiration_minutes: int = 1440  # 24 hours

    # Superadmin (auto-created on startup if set)
    # Development defaults - override in production via SUPERADMIN_EMAIL and SUPERADMIN_PASSWORD env vars
    superadmin_email: str = "admin@talkent.com"
    superadmin_password: str = "Admin@123"

    # Secret token for external cron triggers (e.g. daily digest). Set in production.
    cron_secret: str = ""

    model_config = {
        "env_file": (".env.production", ".env"),
        "env_file_encoding": "utf-8",
        "extra": "ignore",
    }


@lru_cache()
def get_settings() -> Settings:
    import os
    # Debug: print env vars at startup
    print(f"[CONFIG] OPENAI_API_KEY from os.environ: {'SET (' + os.environ.get('OPENAI_API_KEY', '')[:8] + '...)' if os.environ.get('OPENAI_API_KEY') else 'NOT SET'}")
    print(f"[CONFIG] DATABASE_URL from os.environ: {'SET' if os.environ.get('DATABASE_URL') else 'NOT SET'}")
    s = Settings()
    print(f"[CONFIG] Settings.openai_api_key: {'SET (' + s.openai_api_key[:8] + '...)' if s.openai_api_key else 'EMPTY'}")
    
    # Validate production requirements
    if s.app_env == "production":
        errors = []
        if "dev-only" in s.secret_key or "change-me" in s.secret_key.lower():
            errors.append("SECRET_KEY must be set to a secure random value in production")
        if s.superadmin_password == "Admin@123":
            errors.append("SUPERADMIN_PASSWORD must be changed from default in production")
        if s.app_url == "http://localhost:8000":
            errors.append("APP_URL must be set to your production URL")
        if errors:
            print(f"[CONFIG] ⚠️ PRODUCTION SECURITY WARNINGS:")
            for err in errors:
                print(f"[CONFIG]   - {err}")
    
    return s
