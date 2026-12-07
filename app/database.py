from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession, async_sessionmaker
from sqlalchemy.orm import DeclarativeBase
from sqlalchemy import text
from app.config import get_settings


class Base(DeclarativeBase):
    pass


# Auto-fix postgres:// or postgresql:// to postgresql+asyncpg://
db_url = get_settings().database_url
if db_url.startswith("postgresql+asyncpg://"):
    pass  # Already correct
elif db_url.startswith("postgres://"):
    db_url = db_url.replace("postgres://", "postgresql+asyncpg://", 1)
elif db_url.startswith("postgresql://"):
    db_url = db_url.replace("postgresql://", "postgresql+asyncpg://", 1)

# Add SSL for external PostgreSQL (Render, etc.)
connect_args = {}
if "postgresql" in db_url and "localhost" not in db_url and "127.0.0.1" not in db_url:
    import ssl
    ssl_context = ssl.create_default_context()
    ssl_context.check_hostname = False
    ssl_context.verify_mode = ssl.CERT_NONE
    connect_args = {"ssl": ssl_context}

engine = create_async_engine(db_url, echo=False, connect_args=connect_args)
async_session = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)


async def get_db():
    async with async_session() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise


async def init_db():
    # Import all models so Base.metadata knows about them
    import app.models.user  # noqa
    import app.models.bot  # noqa
    import app.models.conversation  # noqa
    import app.models.subscription  # noqa
    import app.models.page_view  # noqa
    import app.models.knowledge  # noqa
    import app.models.payment  # noqa
    import app.models.lead  # noqa
    import app.models.whatsapp_optout  # noqa
    import app.models.broadcast  # noqa
    import app.models.whatsapp_contact  # noqa

    # Enable pgvector extension for PostgreSQL
    if "postgresql" in str(engine.url):
        try:
            async with engine.begin() as conn:
                await conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
        except Exception:
            pass  # Extension may already exist or not be available

    # Create tables (don't drop existing ones)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    # Run migrations for missing columns
    await run_migrations()

    # Seed superadmin if configured
    await seed_superadmin()


async def run_migrations():
    """Add missing columns to existing tables."""
    migrations = [
        # (table, column, sql to add column)
        ("bots", "rag_config", "ALTER TABLE bots ADD COLUMN rag_config JSON"),
        ("bots", "kb_only_mode", "ALTER TABLE bots ADD COLUMN kb_only_mode BOOLEAN DEFAULT false"),
        ("conversations", "status", "ALTER TABLE conversations ADD COLUMN status VARCHAR(20) DEFAULT 'bot'"),
        ("conversations", "agent_id", "ALTER TABLE conversations ADD COLUMN agent_id VARCHAR(36)"),
        ("conversations", "handoff_reason", "ALTER TABLE conversations ADD COLUMN handoff_reason VARCHAR(255)"),
        ("bots", "lead_capture_enabled", "ALTER TABLE bots ADD COLUMN lead_capture_enabled BOOLEAN DEFAULT true"),
        ("bots", "lead_capture_fields", "ALTER TABLE bots ADD COLUMN lead_capture_fields JSON"),
        ("bots", "webhook_url", "ALTER TABLE bots ADD COLUMN webhook_url VARCHAR(500)"),
        ("bots", "webhook_events", "ALTER TABLE bots ADD COLUMN webhook_events JSON"),
        ("bots", "whatsapp_phone_id", "ALTER TABLE bots ADD COLUMN whatsapp_phone_id VARCHAR(50)"),
        ("bots", "whatsapp_api_token", "ALTER TABLE bots ADD COLUMN whatsapp_api_token VARCHAR(500)"),
        ("bots", "whatsapp_verify_token", "ALTER TABLE bots ADD COLUMN whatsapp_verify_token VARCHAR(500)"),
        ("bots", "whatsapp_connected", "ALTER TABLE bots ADD COLUMN whatsapp_connected BOOLEAN DEFAULT false"),
        ("users", "onboarding_completed", "ALTER TABLE users ADD COLUMN onboarding_completed BOOLEAN DEFAULT false"),
        ("users", "referral_code", "ALTER TABLE users ADD COLUMN referral_code VARCHAR(10)"),
        ("users", "referred_by", "ALTER TABLE users ADD COLUMN referred_by VARCHAR(36)"),
        ("users", "referral_rewards", "ALTER TABLE users ADD COLUMN referral_rewards INTEGER DEFAULT 0"),
        ("users", "daily_digest_enabled", "ALTER TABLE users ADD COLUMN daily_digest_enabled BOOLEAN DEFAULT true"),
        ("users", "referral_reward_claimed", "ALTER TABLE users ADD COLUMN referral_reward_claimed BOOLEAN DEFAULT false"),
        ("page_views", "hostname", "ALTER TABLE page_views ADD COLUMN hostname VARCHAR(255)"),
        ("subscriptions", "broadcast_used", "ALTER TABLE subscriptions ADD COLUMN broadcast_used INTEGER DEFAULT 0"),
        ("subscriptions", "broadcast_limit", "ALTER TABLE subscriptions ADD COLUMN broadcast_limit INTEGER DEFAULT 0"),
        ("broadcasts", "skipped_not_opted_in", "ALTER TABLE broadcasts ADD COLUMN skipped_not_opted_in INTEGER DEFAULT 0"),
        ("broadcasts", "scheduled_at", "ALTER TABLE broadcasts ADD COLUMN scheduled_at TIMESTAMP"),
        ("broadcasts", "recipients_payload", "ALTER TABLE broadcasts ADD COLUMN recipients_payload JSON"),
    ]

    async with engine.begin() as conn:
        for table, column, sql in migrations:
            try:
                # Check if column already exists
                if "sqlite" in str(engine.url):
                    result = await conn.execute(text(f"PRAGMA table_info({table})"))
                    columns = [row[1] for row in result.fetchall()]
                    if column in columns:
                        continue
                else:
                    # PostgreSQL: check information_schema
                    result = await conn.execute(text(
                        f"SELECT 1 FROM information_schema.columns WHERE table_name='{table}' AND column_name='{column}'"
                    ))
                    if result.fetchone():
                        continue
                await conn.execute(text(sql))
                print(f"[MIGRATION] Added column {table}.{column}")
            except Exception as e:
                if "duplicate column" not in str(e).lower() and "already exists" not in str(e).lower():
                    print(f"[MIGRATION] Skipped {table}.{column}: {e}")

        # Alter column types if needed (PostgreSQL only)
        if "postgresql" in str(engine.url):
            alter_statements = [
                "ALTER TABLE bots ALTER COLUMN whatsapp_verify_token TYPE VARCHAR(500)",
            ]
            for sql in alter_statements:
                try:
                    await conn.execute(text(sql))
                    print(f"[MIGRATION] Executed: {sql[:50]}...")
                except Exception as e:
                    pass  # Column may already be correct size

        # One-time backfill: subscriptions created before the broadcast meter existed
        # got broadcast_limit=0 from the column default; set it from their current plan.
        try:
            from app.models.subscription import PLANS as _PLANS
            for _key, _plan in _PLANS.items():
                _lim = _plan.get("broadcast_limit", 0)
                if _lim > 0:
                    await conn.execute(
                        text("UPDATE subscriptions SET broadcast_limit=:lim WHERE plan=:plan AND broadcast_limit=0"),
                        {"lim": _lim, "plan": _key},
                    )
        except Exception as e:
            print(f"[MIGRATION] broadcast_limit backfill skipped: {e}")


async def seed_superadmin():
    """Create superadmin user if SUPERADMIN_EMAIL and SUPERADMIN_PASSWORD are set."""
    from sqlalchemy import select
    from app.models.user import User
    from app.models.subscription import Subscription, PLANS

    settings = get_settings()
    if not settings.superadmin_email or not settings.superadmin_password:
        return

    async with async_session() as db:
        result = await db.execute(select(User).where(User.email == settings.superadmin_email))
        existing = result.scalar_one_or_none()

        if existing:
            if not existing.is_admin:
                existing.is_admin = True
                await db.commit()
                print(f"[SEED] Promoted {settings.superadmin_email} to admin")
            return

        import bcrypt
        hashed = bcrypt.hashpw(settings.superadmin_password.encode(), bcrypt.gensalt()).decode()

        admin = User(
            email=settings.superadmin_email,
            hashed_password=hashed,
            company_name="Admin",
            is_admin=True,
            is_active=True,
        )
        db.add(admin)
        await db.flush()

        # Create enterprise subscription for admin
        plan = PLANS["enterprise"]
        subscription = Subscription(
            user_id=admin.id,
            plan="enterprise",
            status="active",
            messages_limit=plan["messages_limit"],
            bots_limit=plan["bots_limit"],
            knowledge_chunks_limit=plan["knowledge_chunks_limit"],
            broadcast_limit=plan.get("broadcast_limit", 0),
        )
        db.add(subscription)
        await db.commit()
        print(f"[SEED] Created superadmin: {settings.superadmin_email}")
