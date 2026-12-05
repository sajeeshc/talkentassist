# 🤖 ChatBot Platform

A production-ready AI chatbot platform you can sell as a SaaS product. Build once, sell to unlimited customers. Each customer gets their own AI chatbot that works on their website, WhatsApp, and via API.

## 💰 Business Model

| Plan | Price | Messages/mo | Bots | Features |
|------|-------|-------------|------|----------|
| **Free** | ₹0 | 500 | 1 | Web widget, basic analytics |
| **Starter** | ₹999/mo | 5,000 | 2 | WhatsApp, live chat, WordPress |
| **Pro** | ₹2,999/mo | 15,000 | 5 | PDF/RAG, analytics, Shopify |
| **Business** | ₹7,999/mo | 50,000 | 15 | API access, webhooks |
| **Enterprise** | ₹14,999/mo | 100,000 | 50 | Maximum capacity, priority support |

## 🏗️ Architecture

```
┌─────────────────────────────────────────────────┐
│                   FastAPI Backend                │
├──────────┬──────────┬──────────┬────────────────┤
│  Auth    │  Bots    │  Chat    │  Billing       │
│  Service │  Service │  Engine  │  (Stripe)      │
├──────────┴──────────┴──────────┴────────────────┤
│              OpenAI / LLM Service               │
├─────────────────────────────────────────────────┤
│              SQLite / PostgreSQL                 │
└─────────────────────────────────────────────────┘
        ↑               ↑              ↑
   Web Widget      WhatsApp API    REST API
  (any website)   (Meta Cloud)    (custom apps)
```

## 🚀 Quick Start

### 1. Clone & Install

```bash
cd CHATBOT
python -m venv venv
venv\Scripts\activate        # Windows
# source venv/bin/activate   # Mac/Linux

pip install -r requirements.txt
```

### 2. Configure

```bash
copy .env.example .env
# Edit .env with your OpenAI API key and other settings
```

### 3. Run

```bash
uvicorn app.main:app --reload
```

Open:
- **API Docs**: http://localhost:8000/docs
- **Dashboard**: http://localhost:8000/dashboard
- **Health Check**: http://localhost:8000/health

## 📁 Project Structure

```
CHATBOT/
├── app/
│   ├── main.py              # FastAPI app entry point
│   ├── config.py             # Environment configuration
│   ├── database.py           # Database setup (async SQLAlchemy)
│   ├── models/               # Database models
│   │   ├── user.py           # Users & API keys
│   │   ├── bot.py            # Bot configuration
│   │   ├── conversation.py   # Conversations & messages
│   │   └── subscription.py   # Plans & subscriptions
│   ├── schemas/              # Pydantic request/response schemas
│   ├── routers/              # API endpoints
│   │   ├── auth.py           # Register, login, API keys
│   │   ├── bots.py           # CRUD bots
│   │   ├── chat.py           # Chat endpoint (public)
│   │   ├── webhooks.py       # WhatsApp webhooks
│   │   ├── analytics.py      # Usage stats & dashboard
│   │   ├── billing.py        # Stripe subscriptions
│   │   └── widget.py         # Widget config & embed code
│   ├── services/             # Business logic
│   │   ├── ai_service.py     # OpenAI integration
│   │   ├── auth_service.py   # Auth & JWT
│   │   ├── bot_service.py    # Bot management
│   │   ├── chat_service.py   # Chat processing engine
│   │   ├── whatsapp_service.py # WhatsApp integration
│   │   └── usage_service.py  # Analytics & usage tracking
│   └── middleware/
│       └── auth.py           # JWT & API key auth
├── static/
│   └── chatbot-widget.js     # Embeddable chat widget
├── dashboard/                # Admin dashboard (HTML/CSS/JS)
├── Dockerfile
├── docker-compose.yml
├── requirements.txt
└── .env.example
```

## 🔌 API Endpoints

### Authentication
| Method | Endpoint | Description |
|--------|----------|-------------|
| POST | `/api/auth/register` | Create account |
| POST | `/api/auth/login` | Sign in |
| GET | `/api/auth/me` | Get current user |
| POST | `/api/auth/api-keys` | Generate API key |

### Bot Management
| Method | Endpoint | Description |
|--------|----------|-------------|
| POST | `/api/bots/` | Create bot |
| GET | `/api/bots/` | List your bots |
| GET | `/api/bots/{id}` | Get bot details |
| PUT | `/api/bots/{id}` | Update bot |
| DELETE | `/api/bots/{id}` | Delete bot |
| POST | `/api/bots/{id}/knowledge` | Upload knowledge base |

### Chat (Public)
| Method | Endpoint | Description |
|--------|----------|-------------|
| POST | `/api/chat/{bot_id}` | Send message to bot |

### Analytics
| Method | Endpoint | Description |
|--------|----------|-------------|
| GET | `/api/analytics/usage` | Usage stats |
| GET | `/api/analytics/dashboard` | Full analytics |

### Billing
| Method | Endpoint | Description |
|--------|----------|-------------|
| GET | `/api/billing/plans` | List plans |
| GET | `/api/billing/subscription` | Current subscription |
| POST | `/api/billing/checkout` | Create Razorpay or Stripe checkout |
| POST | `/api/billing/razorpay/verify` | Verify Razorpay checkout signature |
| POST | `/api/billing/razorpay/webhook` | Razorpay subscription webhooks |

## 🌐 Embedding the Widget

Your customers add this to their website:

```html
<script>
  window.CHATBOT_CONFIG = {
    botId: "YOUR_BOT_ID",
    apiUrl: "https://your-domain.com"
  };
</script>
<script src="https://your-domain.com/static/chatbot-widget.js" defer></script>
```

The widget is fully customizable (colors, title, position, welcome message) through the dashboard.

## 📱 WhatsApp Setup

1. Create a Meta Business App at https://developers.facebook.com
2. Set up WhatsApp Business API
3. Add your webhook URL: `https://your-domain.com/api/webhooks/whatsapp`
4. Set the verify token in `.env`
5. Link a bot to a WhatsApp phone number via the API

## 💳 Billing Setup

### Razorpay

1. Create Razorpay API keys in the Razorpay Dashboard.
2. Add `RAZORPAY_KEY_ID`, `RAZORPAY_KEY_SECRET`, `RAZORPAY_WEBHOOK_SECRET`, and `RAZORPAY_CURRENCY` to `.env`.
3. Optionally create subscription plans in Razorpay and set `RAZORPAY_PLAN_STARTER`, `RAZORPAY_PLAN_PRO`, and `RAZORPAY_PLAN_ENTERPRISE`. If left blank, the app creates monthly plans automatically from `app/models/subscription.py`.
4. Set up webhook endpoint: `https://your-domain.com/api/billing/razorpay/webhook`
5. Listen for: `subscription.charged`, `subscription.cancelled`, `subscription.completed`, `subscription.expired`, `subscription.halted`, `subscription.paused`

Razorpay is used automatically when both `RAZORPAY_KEY_ID` and `RAZORPAY_KEY_SECRET` are configured. If Razorpay is not configured, the app falls back to Stripe when `STRIPE_SECRET_KEY` is set.

### Stripe

1. Create a Stripe account at https://stripe.com
2. Add `STRIPE_SECRET_KEY` and optionally `STRIPE_WEBHOOK_SECRET` to `.env`
3. The app creates products/prices automatically from `app/models/subscription.py`
4. Set up webhook endpoint: `https://your-domain.com/api/billing/webhook`
5. Listen for: `checkout.session.completed`, `customer.subscription.deleted`

## 🐳 Production Deployment

```bash
# With Docker
docker-compose up -d

# Or deploy to any cloud:
# - Railway (railway.app) - easiest
# - Render (render.com) - free tier
# - AWS / GCP / Azure
# - DigitalOcean App Platform
```

For production, update `.env`:
- Set `DATABASE_URL` to PostgreSQL
- Set a strong `SECRET_KEY`
- Set `APP_URL` to your domain
- Configure Razorpay or Stripe keys

## 🔑 Revenue Potential

With this platform you can:
- **Sell to small businesses** who need a chatbot on their website (₹999/mo each)
- **Sell to growing companies** who need more capacity (₹2,999-₹7,999/mo each)
- **Sell high-volume plans** to agencies and large businesses (₹14,999/mo each)
- **Add-on services**: bot setup, custom training, premium support
- At just **100 Pro customers** = **₹2,99,900/month recurring revenue**

## 📄 License

Proprietary - All rights reserved.
