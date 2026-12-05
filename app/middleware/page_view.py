import re
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from app.database import async_session
from app.models.page_view import PageView


# Skip tracking for API calls, static files, health checks, and asset files
SKIP_PATTERNS = re.compile(r"^/(api|static|health|docs|openapi|favicon)")
SKIP_EXTENSIONS = re.compile(r"\.(js|css|png|jpg|jpeg|gif|svg|ico|woff2?|ttf|eot|map|webp)$", re.IGNORECASE)


def parse_user_agent(ua: str) -> dict:
    """Extract device type, browser, and OS from user agent string."""
    ua_lower = (ua or "").lower()

    # Device type
    if any(k in ua_lower for k in ("mobile", "android", "iphone", "ipod")):
        device = "mobile"
    elif any(k in ua_lower for k in ("ipad", "tablet")):
        device = "tablet"
    else:
        device = "desktop"

    # Browser
    if "edg" in ua_lower:
        browser = "Edge"
    elif "chrome" in ua_lower and "safari" in ua_lower:
        browser = "Chrome"
    elif "firefox" in ua_lower:
        browser = "Firefox"
    elif "safari" in ua_lower:
        browser = "Safari"
    elif "opera" in ua_lower or "opr" in ua_lower:
        browser = "Opera"
    else:
        browser = "Other"

    # OS
    if "windows" in ua_lower:
        os_name = "Windows"
    elif "mac os" in ua_lower or "macintosh" in ua_lower:
        os_name = "macOS"
    elif "linux" in ua_lower:
        os_name = "Linux"
    elif "android" in ua_lower:
        os_name = "Android"
    elif "iphone" in ua_lower or "ipad" in ua_lower:
        os_name = "iOS"
    else:
        os_name = "Other"

    return {"device_type": device, "browser": browser, "os": os_name}


def get_client_ip(request: Request) -> str:
    """Get real client IP, considering proxies."""
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()
    real_ip = request.headers.get("x-real-ip")
    if real_ip:
        return real_ip
    return request.client.host if request.client else "unknown"


class PageViewMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        response = await call_next(request)

        path = request.url.path
        if SKIP_PATTERNS.match(path) or SKIP_EXTENSIONS.search(path):
            return response

        try:
            ip = get_client_ip(request)
            ua_str = request.headers.get("user-agent", "")
            ua_info = parse_user_agent(ua_str)
            hostname = request.headers.get("host", "") or request.url.hostname or ""

            page_view = PageView(
                path=path,
                hostname=hostname[:255] if hostname else None,
                ip_address=ip,
                user_agent=ua_str[:1000] if ua_str else None,
                referer=request.headers.get("referer", "")[:1000] or None,
                device_type=ua_info["device_type"],
                browser=ua_info["browser"],
                os=ua_info["os"],
                status_code=response.status_code,
            )

            async with async_session() as session:
                session.add(page_view)
                await session.commit()
        except Exception:
            pass  # Never break the app for analytics

        return response
