"""Website scraper service — crawl a URL and extract text for knowledge base."""
import ipaddress
import re
import socket
from urllib.parse import urljoin, urlparse
import httpx
from html.parser import HTMLParser
from fastapi import HTTPException


def validate_public_url(raw_url: str) -> str:
    """Ensure URL is http(s) and does not resolve to local/private networks (SSRF protection)."""
    url = (raw_url or "").strip()
    if not url:
        raise HTTPException(status_code=400, detail="Website URL is required")
    if not url.startswith(("http://", "https://")):
        url = f"https://{url}"
    parsed = urlparse(url)
    host = (parsed.hostname or "").strip().lower()
    if parsed.scheme not in ("http", "https") or not host:
        raise HTTPException(status_code=400, detail="Enter a valid http:// or https:// URL")
    if host in ("localhost", "127.0.0.1", "::1", "0.0.0.0"):
        raise HTTPException(status_code=400, detail="Local or private URLs are not allowed")
    try:
        infos = socket.getaddrinfo(host, None)
        for info in infos:
            ip = ipaddress.ip_address(info[4][0])
            if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
                raise HTTPException(status_code=400, detail="Local or private URLs are not allowed")
    except socket.gaierror:
        raise HTTPException(status_code=400, detail="Could not resolve website domain")
    return url


class _TextExtractor(HTMLParser):
    """Extract visible text from HTML, skipping scripts/styles."""

    SKIP_TAGS = {"script", "style", "noscript", "svg"}
    # Void elements (self-closing, no end tag)
    VOID_TAGS = {"area", "base", "br", "col", "embed", "hr", "img", "input", 
                 "link", "meta", "param", "source", "track", "wbr"}

    def __init__(self):
        super().__init__()
        self._result: list[str] = []
        self._skip_depth = 0
        self._in_head = False

    def handle_starttag(self, tag, attrs):
        tag = tag.lower()
        if tag == "head":
            self._in_head = True
        if tag in self.SKIP_TAGS:
            self._skip_depth += 1

    def handle_endtag(self, tag):
        tag = tag.lower()
        if tag == "head":
            self._in_head = False
        if tag in self.SKIP_TAGS:
            self._skip_depth = max(0, self._skip_depth - 1)

    def handle_data(self, data):
        if self._skip_depth == 0 and not self._in_head:
            text = data.strip()
            if text:
                self._result.append(text)

    def get_text(self) -> str:
        return "\n".join(self._result)


def extract_text_from_html(html: str) -> str:
    """Parse HTML and return clean visible text."""
    parser = _TextExtractor()
    parser.feed(html)
    text = parser.get_text()
    # Collapse excess whitespace
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def extract_links(html: str, base_url: str) -> list[str]:
    """Extract same-domain links from HTML page."""
    base_domain = urlparse(base_url).netloc
    links = set()
    # Simple regex for href attributes
    for match in re.finditer(r'href=["\']([^"\']+)["\']', html):
        url = match.group(1)
        # Resolve relative URLs
        full_url = urljoin(base_url, url)
        parsed = urlparse(full_url)
        # Same domain, HTTP(S), no fragments/anchors, no file extensions
        if parsed.netloc == base_domain and parsed.scheme in ("http", "https"):
            clean_url = f"{parsed.scheme}://{parsed.netloc}{parsed.path}"
            skip_ext = (".png", ".jpg", ".jpeg", ".gif", ".svg", ".css", ".js",
                        ".pdf", ".zip", ".ico", ".woff", ".woff2", ".ttf", ".mp4", ".mp3")
            if not any(clean_url.lower().endswith(ext) for ext in skip_ext):
                links.add(clean_url.rstrip("/"))
    return list(links)


async def scrape_url(url: str) -> dict:
    """Scrape a single URL and return its text content and metadata."""
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.5",
    }
    async with httpx.AsyncClient(timeout=45, follow_redirects=True, max_redirects=5, verify=True) as client:
        response = await client.get(url, headers=headers)
        response.raise_for_status()

    content_type = response.headers.get("content-type", "")
    if "html" not in content_type.lower() and "text" not in content_type.lower():
        raise ValueError(f"URL returned non-HTML content: {content_type}")

    html = response.text
    text = extract_text_from_html(html)

    # Extract page title
    title_match = re.search(r"<title[^>]*>(.*?)</title>", html, re.IGNORECASE | re.DOTALL)
    title = title_match.group(1).strip() if title_match else url

    # Extract meta description
    desc_match = re.search(r'<meta[^>]+name=["\']description["\'][^>]+content=["\']([^"\']+)["\']', html, re.IGNORECASE)
    description = desc_match.group(1).strip() if desc_match else ""

    return {
        "url": url,
        "title": title,
        "description": description,
        "text": text,
        "links": extract_links(html, url),
        "word_count": len(text.split()),
    }


async def scrape_website(url: str, max_pages: int = 10) -> list[dict]:
    """Crawl a website starting from URL, scraping up to max_pages pages."""
    visited = set()
    to_visit = [url.rstrip("/")]
    results = []
    last_error = None

    while to_visit and len(results) < max_pages:
        current_url = to_visit.pop(0)
        if current_url in visited:
            continue
        visited.add(current_url)

        try:
            page = await scrape_url(current_url)
            # Skip pages with very little content
            if page["word_count"] < 20:
                print(f"[SCRAPER] Skipping {current_url}: only {page['word_count']} words")
                continue
            results.append(page)
            # Add discovered links to queue
            for link in page["links"]:
                if link not in visited and len(to_visit) < max_pages * 3:
                    to_visit.append(link)
        except Exception as e:
            last_error = str(e)
            print(f"[SCRAPER] Failed to scrape {current_url}: {e}")
            continue

    # If no results and we have an error, raise it
    if not results and last_error:
        raise Exception(f"Scraping failed: {last_error}")

    return results
