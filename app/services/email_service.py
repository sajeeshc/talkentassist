"""Email notification service — sends transactional emails via SendGrid (or SMTP fallback)."""
import asyncio
from datetime import datetime, timezone
from app.config import get_settings


settings = get_settings()


def is_email_configured() -> bool:
    """Check if any email provider is configured."""
    if settings.sendgrid_api_key:
        return True
    return bool(settings.smtp_host and settings.smtp_user and settings.smtp_password)


def _build_html_email(subject: str, heading: str, body_html: str) -> str:
    """Wrap body content in a branded email template."""
    return f"""<!DOCTYPE html>
<html>
<head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1.0"></head>
<body style="margin:0;padding:0;background:#f4f5f7;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,sans-serif">
<table width="100%" cellpadding="0" cellspacing="0" style="background:#f4f5f7;padding:40px 0">
<tr><td align="center">
<table width="600" cellpadding="0" cellspacing="0" style="background:#fff;border-radius:12px;overflow:hidden;box-shadow:0 2px 8px rgba(0,0,0,0.08)">
  <tr><td style="background:linear-gradient(135deg,#667eea,#764ba2);padding:28px 32px">
    <h1 style="margin:0;color:#fff;font-size:20px">{settings.app_name}</h1>
  </td></tr>
  <tr><td style="padding:32px">
    <h2 style="margin:0 0 16px;color:#1a1a2e;font-size:22px">{heading}</h2>
    {body_html}
  </td></tr>
  <tr><td style="padding:20px 32px;background:#f8f9fa;text-align:center;color:#888;font-size:12px">
    &copy; {datetime.now().year} {settings.app_name} &mdash; AI Chatbot Platform
  </td></tr>
</table>
</td></tr></table>
</body></html>"""


def _send_via_sendgrid(to_email: str, subject: str, html_body: str):
    """Send email using SendGrid SMTP relay with API Key SID + Secret."""
    import smtplib
    from email.mime.text import MIMEText
    from email.mime.multipart import MIMEMultipart

    from_email = settings.sendgrid_from_email or "noreply@talkentassist.com"

    msg = MIMEMultipart("alternative")
    msg["From"] = f"{settings.app_name} <{from_email}>"
    msg["To"] = to_email
    msg["Subject"] = subject
    msg.attach(MIMEText(html_body, "html"))

    # SendGrid SMTP: username is the API Key SID, password is the Secret
    smtp_user = settings.sendgrid_api_key
    smtp_pass = settings.sendgrid_api_secret or settings.sendgrid_api_key

    try:
        server = smtplib.SMTP("smtp.sendgrid.net", 587, timeout=10)
        server.starttls()
        server.login(smtp_user, smtp_pass)
        server.sendmail(from_email, [to_email], msg.as_string())
        server.quit()
        print(f"[EMAIL/SendGrid] Sent '{subject}' to {to_email}")
    except Exception as e:
        print(f"[EMAIL/SendGrid] Failed to send to {to_email}: {e}")


def _send_via_smtp(to_email: str, subject: str, html_body: str):
    """Send email using SMTP (fallback)."""
    import smtplib
    from email.mime.text import MIMEText
    from email.mime.multipart import MIMEMultipart

    msg = MIMEMultipart("alternative")
    msg["From"] = settings.smtp_from_email or settings.smtp_user
    msg["To"] = to_email
    msg["Subject"] = subject
    msg.attach(MIMEText(html_body, "html"))

    try:
        if settings.smtp_port == 465:
            server = smtplib.SMTP_SSL(settings.smtp_host, settings.smtp_port, timeout=10)
        else:
            server = smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=10)
            server.starttls()
        server.login(settings.smtp_user, settings.smtp_password)
        server.sendmail(msg["From"], [to_email], msg.as_string())
        server.quit()
        print(f"[EMAIL/SMTP] Sent '{subject}' to {to_email}")
    except Exception as e:
        print(f"[EMAIL/SMTP] Failed to send to {to_email}: {e}")


def _send_email(to_email: str, subject: str, html_body: str):
    """Send an email using the configured provider."""
    if not is_email_configured():
        print("[EMAIL] Not configured, skipping")
        return

    if settings.sendgrid_api_key:
        _send_via_sendgrid(to_email, subject, html_body)
    else:
        _send_via_smtp(to_email, subject, html_body)


def send_email_background(to_email: str, subject: str, html_body: str):
    """Send email in background thread to avoid blocking the request."""
    if not is_email_configured():
        return
    try:
        loop = asyncio.get_event_loop()
        if loop.is_running():
            loop.run_in_executor(None, _send_email, to_email, subject, html_body)
        else:
            _send_email(to_email, subject, html_body)
    except RuntimeError:
        pass


# --- Notification Templates ---

def notify_new_lead(owner_email: str, lead_data: dict):
    """Email the bot owner when a new lead is captured."""
    name = lead_data.get("name") or "Anonymous"
    email = lead_data.get("email") or "N/A"
    phone = lead_data.get("phone") or "N/A"
    company = lead_data.get("company") or "N/A"
    message = lead_data.get("message") or ""
    bot_name = lead_data.get("bot_name") or "Your Bot"

    body = f"""
    <p style="color:#555;line-height:1.6">A new lead was captured by <strong>{bot_name}</strong>:</p>
    <table style="width:100%;border-collapse:collapse;margin:16px 0">
      <tr><td style="padding:8px 12px;background:#f8f9fa;font-weight:600;width:120px;border:1px solid #e9ecef">Name</td>
          <td style="padding:8px 12px;border:1px solid #e9ecef">{name}</td></tr>
      <tr><td style="padding:8px 12px;background:#f8f9fa;font-weight:600;border:1px solid #e9ecef">Email</td>
          <td style="padding:8px 12px;border:1px solid #e9ecef">{email}</td></tr>
      <tr><td style="padding:8px 12px;background:#f8f9fa;font-weight:600;border:1px solid #e9ecef">Phone</td>
          <td style="padding:8px 12px;border:1px solid #e9ecef">{phone}</td></tr>
      <tr><td style="padding:8px 12px;background:#f8f9fa;font-weight:600;border:1px solid #e9ecef">Company</td>
          <td style="padding:8px 12px;border:1px solid #e9ecef">{company}</td></tr>
    </table>
    {"<p style='color:#555;line-height:1.6'><strong>Message:</strong> " + message + "</p>" if message else ""}
    <a href="{settings.app_url}/dashboard#leads" style="display:inline-block;margin-top:16px;padding:12px 24px;background:#667eea;color:#fff;text-decoration:none;border-radius:8px;font-weight:600">View Lead in Dashboard</a>
    """
    html = _build_html_email(
        f"New Lead: {name}",
        f"🎯 New Lead Captured",
        body,
    )
    send_email_background(owner_email, f"New Lead from {bot_name}: {name}", html)


def notify_handoff_request(owner_email: str, handoff_data: dict):
    """Email the bot owner when a visitor requests live agent."""
    visitor = handoff_data.get("visitor_name") or "A visitor"
    reason = handoff_data.get("reason") or "Requested human agent"
    conversation_id = handoff_data.get("conversation_id") or ""

    body = f"""
    <p style="color:#555;line-height:1.6"><strong>{visitor}</strong> is requesting to speak with a human agent.</p>
    <div style="background:#fff3cd;border:1px solid #ffc107;border-radius:8px;padding:16px;margin:16px 0">
      <strong>⚡ Reason:</strong> {reason}
    </div>
    <p style="color:#555">Respond quickly to convert this visitor into a customer.</p>
    <a href="{settings.app_url}/dashboard#livechat" style="display:inline-block;margin-top:16px;padding:12px 24px;background:#667eea;color:#fff;text-decoration:none;border-radius:8px;font-weight:600">Open Live Chat</a>
    """
    html = _build_html_email(
        f"Live Chat Request from {visitor}",
        "💬 Live Agent Requested",
        body,
    )
    send_email_background(owner_email, f"Live Chat: {visitor} needs help", html)


def notify_daily_digest(owner_email: str, stats: dict):
    """Send daily summary email with key metrics."""
    conversations = stats.get("conversations", 0)
    messages = stats.get("messages", 0)
    leads = stats.get("leads", 0)
    handoffs = stats.get("handoffs", 0)

    body = f"""
    <p style="color:#555;line-height:1.6">Here's your chatbot performance for the last 24 hours:</p>
    <table style="width:100%;border-collapse:collapse;margin:16px 0">
      <tr>
        <td style="text-align:center;padding:20px;background:#f0f4ff;border-radius:8px;margin:4px">
          <div style="font-size:32px;font-weight:700;color:#667eea">{conversations}</div>
          <div style="color:#888;font-size:13px;margin-top:4px">Conversations</div>
        </td>
        <td style="width:8px"></td>
        <td style="text-align:center;padding:20px;background:#f0fff4;border-radius:8px">
          <div style="font-size:32px;font-weight:700;color:#48bb78">{messages}</div>
          <div style="color:#888;font-size:13px;margin-top:4px">Messages</div>
        </td>
        <td style="width:8px"></td>
        <td style="text-align:center;padding:20px;background:#fff5f5;border-radius:8px">
          <div style="font-size:32px;font-weight:700;color:#f56565">{leads}</div>
          <div style="color:#888;font-size:13px;margin-top:4px">Leads</div>
        </td>
        <td style="width:8px"></td>
        <td style="text-align:center;padding:20px;background:#fffaf0;border-radius:8px">
          <div style="font-size:32px;font-weight:700;color:#ed8936">{handoffs}</div>
          <div style="color:#888;font-size:13px;margin-top:4px">Handoffs</div>
        </td>
      </tr>
    </table>
    <a href="{settings.app_url}/dashboard" style="display:inline-block;margin-top:16px;padding:12px 24px;background:#667eea;color:#fff;text-decoration:none;border-radius:8px;font-weight:600">Open Dashboard</a>
    """
    html = _build_html_email(
        "Daily Digest",
        f"📊 Daily Report — {datetime.now(timezone.utc).strftime('%B %d, %Y')}",
        body,
    )
    send_email_background(owner_email, f"{settings.app_name} Daily Report: {conversations} conversations, {leads} leads", html)


def notify_payment_received(owner_email: str, payment_data: dict):
    """Email confirmation when a payment is successfully processed."""
    plan = payment_data.get("plan", "")
    amount = payment_data.get("amount", "")
    currency = payment_data.get("currency", "INR")

    body = f"""
    <p style="color:#555;line-height:1.6">Your payment has been processed successfully!</p>
    <div style="background:#f0fff4;border:1px solid #48bb78;border-radius:8px;padding:20px;margin:16px 0;text-align:center">
      <div style="font-size:14px;color:#888">Plan Activated</div>
      <div style="font-size:28px;font-weight:700;color:#2d3748;margin:8px 0">{plan.title()} Plan</div>
      <div style="font-size:16px;color:#48bb78;font-weight:600">{currency} {amount}</div>
    </div>
    <a href="{settings.app_url}/dashboard#billing" style="display:inline-block;margin-top:16px;padding:12px 24px;background:#667eea;color:#fff;text-decoration:none;border-radius:8px;font-weight:600">View Subscription</a>
    """
    html = _build_html_email(
        "Payment Confirmed",
        "✅ Payment Successful",
        body,
    )
    send_email_background(owner_email, f"Payment Confirmed: {plan.title()} Plan", html)


def notify_contact_form(contact_data: dict):
    """Send contact form submission to admin email."""
    name = contact_data.get("name") or "Anonymous"
    email = contact_data.get("email") or "N/A"
    subject = contact_data.get("subject") or "General Inquiry"
    message = contact_data.get("message") or ""

    # Send to admin email
    admin_email = settings.smtp_from_email or settings.smtp_user or "hello@talkentassist.com"

    body = f"""
    <p style="color:#555;line-height:1.6">You received a new message from your website contact form:</p>
    <table style="width:100%;border-collapse:collapse;margin:16px 0">
      <tr><td style="padding:8px 12px;background:#f8f9fa;font-weight:600;width:120px;border:1px solid #e9ecef">Name</td>
          <td style="padding:8px 12px;border:1px solid #e9ecef">{name}</td></tr>
      <tr><td style="padding:8px 12px;background:#f8f9fa;font-weight:600;border:1px solid #e9ecef">Email</td>
          <td style="padding:8px 12px;border:1px solid #e9ecef"><a href="mailto:{email}">{email}</a></td></tr>
      <tr><td style="padding:8px 12px;background:#f8f9fa;font-weight:600;border:1px solid #e9ecef">Subject</td>
          <td style="padding:8px 12px;border:1px solid #e9ecef">{subject}</td></tr>
    </table>
    <div style="background:#f8f9fa;border:1px solid #e9ecef;border-radius:8px;padding:16px;margin:16px 0">
      <p style="color:#888;font-size:12px;margin:0 0 8px">Message:</p>
      <p style="color:#333;line-height:1.6;margin:0;white-space:pre-wrap">{message}</p>
    </div>
    <p style="color:#888;font-size:12px;margin-top:16px">Reply directly to this email to respond to the inquiry.</p>
    """
    html = _build_html_email(
        f"Contact Form: {subject}",
        f"📧 New Contact Form Submission",
        body,
    )
    send_email_background(admin_email, f"[{settings.app_name}] Contact: {subject} - {name}", html)
