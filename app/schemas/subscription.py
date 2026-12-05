from pydantic import BaseModel
from datetime import datetime


class SubscriptionResponse(BaseModel):
    id: str
    plan: str
    status: str
    messages_used: int
    messages_limit: int
    bots_limit: int
    knowledge_chunks_limit: int
    current_period_start: datetime | None
    current_period_end: datetime | None
    cancelled_at: datetime | None = None

    model_config = {"from_attributes": True}


class SubscriptionUpgrade(BaseModel):
    plan: str  # pro, enterprise


class RazorpayPaymentVerify(BaseModel):
    plan: str
    razorpay_payment_id: str
    razorpay_subscription_id: str
    razorpay_signature: str


class UsageStats(BaseModel):
    messages_used: int
    messages_limit: int
    bots_used: int
    bots_limit: int
    knowledge_chunks_used: int
    knowledge_chunks_limit: int
    usage_percentage: float
    knowledge_percentage: float


class AnalyticsResponse(BaseModel):
    total_conversations: int
    total_messages: int
    messages_today: int
    active_sessions: int
    leads_captured: int = 0
    top_bots: list[dict]
    daily_messages: list[dict]
    daily_conversations: list[dict] = []
    recent_leads: list[dict] = []


class PaymentHistoryResponse(BaseModel):
    id: str
    amount: float
    currency: str
    status: str
    plan: str
    plan_name: str
    provider: str
    provider_payment_id: str | None
    description: str | None
    failure_reason: str | None
    created_at: datetime

    model_config = {"from_attributes": True}


class PaymentHistoryListResponse(BaseModel):
    payments: list[PaymentHistoryResponse]
    total: int
    page: int
    per_page: int


class AdminPaymentHistoryResponse(PaymentHistoryResponse):
    user_id: str
    user_email: str
    company_name: str | None


class SubscriptionEventResponse(BaseModel):
    id: str
    event_type: str
    from_plan: str | None
    to_plan: str | None
    status: str
    description: str | None
    created_at: datetime

    model_config = {"from_attributes": True}


class SubscriptionHistoryResponse(BaseModel):
    events: list[SubscriptionEventResponse]
    total: int
