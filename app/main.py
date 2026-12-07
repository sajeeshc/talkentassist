from contextlib import asynccontextmanager
from pathlib import Path
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse
from sqlalchemy import text

from app.config import get_settings
from app.database import init_db
from app.routers import auth, bots, chat, webhooks, analytics, billing, widget, admin
from app.routers import livechat, leads, onboarding, broadcasts
from app.middleware.page_view import PageViewMiddleware
from app.services.scheduler_service import start_scheduler, stop_scheduler
import app.models.page_view  # noqa: ensure table is created

settings = get_settings()
BASE_DIR = Path(__file__).resolve().parent.parent


@asynccontextmanager
async def lifespan(app: FastAPI):
    await init_db()
    start_scheduler()
    yield
    stop_scheduler()


app = FastAPI(
    title=settings.app_name,
    description="Talkent Assist - AI Chatbot Platform. Create, deploy, and monetize chatbots across all channels.",
    version="1.0.0",
    lifespan=lifespan,
    docs_url=None,  # Disabled - use /api/docs with authentication
    redoc_url=None,
    openapi_url=None,  # Disabled - served via protected endpoint
    openapi_tags=[
        {"name": "Authentication", "description": "Register, login, and API key management"},
        {"name": "Bots", "description": "Create and manage chatbots"},
        {"name": "Chat", "description": "Chat with bots and view conversations"},
        {"name": "Analytics", "description": "Usage statistics and dashboard"},
        {"name": "Leads", "description": "Lead capture and management"},
        {"name": "Billing", "description": "Subscriptions and payments"},
    ],
)

# CORS - allow widget embedding from any origin
# CORS - must allow all origins for embeddable widget to work on customer sites
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Static files (widget JS/CSS, dashboard, landing page)
static_dir = BASE_DIR / "static"
dashboard_dir = BASE_DIR / "dashboard"
landing_dir = BASE_DIR / "landing"
admin_dir = BASE_DIR / "admin"
static_dir.mkdir(exist_ok=True)
dashboard_dir.mkdir(exist_ok=True)
landing_dir.mkdir(exist_ok=True)
admin_dir.mkdir(exist_ok=True)
app.mount("/app/assets", StaticFiles(directory=str(BASE_DIR / "app" / "assets")), name="assets")


# Serve the embeddable widget with a short, revalidated cache so updates reach
# already-deployed customer sites within minutes without changing their embed code.
@app.get("/static/chatbot-widget.js", include_in_schema=False)
async def widget_js():
    return FileResponse(
        str(static_dir / "chatbot-widget.js"),
        media_type="application/javascript",
        headers={"Cache-Control": "public, max-age=300, must-revalidate"},
    )


app.mount("/static", StaticFiles(directory=str(static_dir)), name="static")
app.mount("/dashboard", StaticFiles(directory=str(dashboard_dir), html=True), name="dashboard")
app.mount("/landing", StaticFiles(directory=str(landing_dir)), name="landing")
app.mount("/admin", StaticFiles(directory=str(admin_dir), html=True), name="admin")

# Routers
app.include_router(auth.router)
app.include_router(bots.router)
app.include_router(chat.router)
app.include_router(webhooks.router)
app.include_router(analytics.router)
app.include_router(billing.router)
app.include_router(widget.router)
app.include_router(admin.router)
app.include_router(livechat.router)
app.include_router(leads.router)
app.include_router(onboarding.router)
app.include_router(broadcasts.router)


# ---- Protected API Documentation (Business/Enterprise only) ----
from fastapi import Depends, Request
from fastapi.responses import HTMLResponse, JSONResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from app.database import get_db
from app.middleware.auth import get_current_user
from app.models.user import User
from app.models.subscription import Subscription


def generate_openapi_schema():
    """Generate OpenAPI schema for authenticated users."""
    from fastapi.openapi.utils import get_openapi
    openapi_schema = get_openapi(
        title=app.title,
        version=app.version,
        description=app.description,
        routes=app.routes,
    )
    openapi_schema["components"]["securitySchemes"] = {
        "BearerAuth": {
            "type": "http",
            "scheme": "bearer",
            "bearerFormat": "JWT",
            "description": "JWT token from /api/auth/login"
        },
        "ApiKeyAuth": {
            "type": "apiKey",
            "in": "header",
            "name": "X-API-Key",
            "description": "API Key (Business/Enterprise plans only)"
        }
    }
    openapi_schema["security"] = [{"BearerAuth": []}, {"ApiKeyAuth": []}]
    return openapi_schema


async def require_api_docs_access(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Require Business or Enterprise plan for API docs access."""
    # Allow in development mode
    if settings.app_env == "development":
        return user
    
    result = await db.execute(select(Subscription).where(Subscription.user_id == user.id))
    subscription = result.scalar_one_or_none()
    
    if not subscription or subscription.plan not in ("business", "enterprise"):
        raise HTTPException(
            status_code=403,
            detail="API documentation is available only for Business and Enterprise plans. Please upgrade your subscription."
        )
    
    return user


@app.get("/api/docs", response_class=HTMLResponse, include_in_schema=False)
async def get_swagger_ui(user: User = Depends(require_api_docs_access)):
    """Swagger UI - requires Business or Enterprise plan."""
    return f"""
    <!DOCTYPE html>
    <html>
    <head>
        <title>{settings.app_name} API Documentation</title>
        <link rel="stylesheet" type="text/css" href="https://cdn.jsdelivr.net/npm/swagger-ui-dist@5/swagger-ui.css">
        <style>
            body {{ margin: 0; padding: 0; }}
            .swagger-ui .topbar {{ display: none; }}
            .swagger-ui .info {{ margin: 20px 0; }}
        </style>
    </head>
    <body>
        <div id="swagger-ui"></div>
        <script src="https://cdn.jsdelivr.net/npm/swagger-ui-dist@5/swagger-ui-bundle.js"></script>
        <script>
            window.onload = function() {{
                SwaggerUIBundle({{
                    url: "/api/openapi.json",
                    dom_id: '#swagger-ui',
                    presets: [SwaggerUIBundle.presets.apis, SwaggerUIBundle.SwaggerUIStandalonePreset],
                    layout: "BaseLayout",
                    deepLinking: true,
                    showExtensions: true,
                    showCommonExtensions: true,
                    requestInterceptor: (req) => {{
                        const token = localStorage.getItem('token');
                        if (token) {{
                            req.headers['Authorization'] = 'Bearer ' + token;
                        }}
                        return req;
                    }}
                }});
            }};
        </script>
    </body>
    </html>
    """


@app.get("/api/openapi.json", include_in_schema=False)
async def get_openapi_json(user: User = Depends(require_api_docs_access)):
    """OpenAPI JSON schema - requires Business or Enterprise plan."""
    return JSONResponse(content=generate_openapi_schema())


# Page view tracking middleware
app.add_middleware(PageViewMiddleware)


@app.get("/")
async def root():
    return FileResponse(str(BASE_DIR / "landing" / "index.html"))


@app.get("/health")
async def health():
    import os
    s = get_settings()
    env_key = os.environ.get("OPENAI_API_KEY", "")
    return {
        "status": "healthy",
        "openai_key_set": bool(s.openai_api_key or env_key),
        "openai_key_prefix": (s.openai_api_key or env_key)[:8] + "..." if (s.openai_api_key or env_key) else "EMPTY",
        "source": "settings" if s.openai_api_key else ("os.environ" if env_key else "none"),
    }


# Debug endpoints - only available in development
if settings.app_env == "development":
    @app.get("/db-test")
    async def db_test():
        """Test database connectivity."""
        from app.database import async_session, engine
        try:
            async with engine.begin() as conn:
                result = await conn.execute(text("SELECT 1"))
                row = result.scalar()
            return {"db": "connected", "result": row, "url_prefix": str(engine.url)[:30]}
        except Exception as e:
            return {"db": "error", "error": str(e)}

    @app.get("/db-tables")
    async def db_tables():
        """List database tables."""
        from app.database import engine
        try:
            async with engine.begin() as conn:
                result = await conn.execute(text(
                    "SELECT tablename FROM pg_tables WHERE schemaname = 'public'"
                ))
                tables = [row[0] for row in result.fetchall()]
            return {"tables": tables}
        except Exception as e:
            return {"error": str(e)}

    @app.get("/register-test")
    async def register_test():
        """Test registration to see error."""
        import traceback
        from app.database import async_session
        from app.services.auth_service import register_user
        try:
            async with async_session() as db:
                user = await register_user(db, "debug@test.com", "test1234", "Debug")
                await db.commit()
                return {"success": True, "user_id": user.id}
        except HTTPException as e:
            return {"http_error": e.detail}
        except Exception as e:
            return {"error": str(e), "traceback": traceback.format_exc()}

    @app.get("/debug/bot-test")
    async def bot_test():
        """Test bot creation to debug production issues."""
        import traceback
        from app.database import async_session
        from sqlalchemy import select
        from app.models.user import User
        from app.models.subscription import Subscription
        from app.models.bot import Bot

        try:
            async with async_session() as db:
                result = await db.execute(select(User).limit(1))
                user = result.scalar_one_or_none()
                if not user:
                    return {"error": "No users found"}

                sub_result = await db.execute(select(Subscription).where(Subscription.user_id == user.id))
                subscription = sub_result.scalar_one_or_none()

                bot_result = await db.execute(select(Bot).where(Bot.owner_id == user.id))
                bots = bot_result.scalars().all()

                test_bot = Bot(
                    owner_id=user.id,
                    name="Debug Test Bot",
                    description="Testing bot creation",
                    system_prompt="You are a test bot.",
                )
                db.add(test_bot)
                await db.flush()
                bot_id = test_bot.id

                await db.delete(test_bot)
                await db.commit()

                return {
                    "success": True,
                    "user_id": user.id,
                    "subscription": {"plan": subscription.plan, "bots_limit": subscription.bots_limit} if subscription else None,
                    "current_bots": len(bots),
                    "test_bot_id": bot_id,
                }
        except Exception as e:
            return {"error": str(e), "traceback": traceback.format_exc()}
