"""SSRF protection for outbound research requests."""

import asyncio
import ipaddress
import socket
from urllib.parse import urljoin, urlparse

import httpx

ALLOWED_SCHEMES = {"https"}
ALLOWED_CONTENT_TYPES = {"application/json", "text/plain", "text/html"}
MAX_REDIRECTS = 3
MAX_RESPONSE_BYTES = 512 * 1024  # 512 KiB
REQUEST_TIMEOUT_SECONDS = 8.0

# Default trusted public research domains (expandable via explicit allowlist)
DEFAULT_ALLOWED_RESEARCH_DOMAINS: tuple[str, ...] = (
    "en.wikipedia.org",
    "www.wikipedia.org",
    "api.wikimedia.org",
    "arxiv.org",
    "export.arxiv.org",
    "api.github.com",
    "data.sec.gov",
    "api.census.gov",
)


class SSRFBlockedError(ValueError):
    """Raised when an outbound URL fails SSRF validation."""


def _is_forbidden_ip(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    """Return True if an IP address is private, loopback, link-local, or reserved."""
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
        or not ip.is_global
    )


def _host_in_allowlist(hostname: str, allowed_domains: tuple[str, ...]) -> bool:
    host = hostname.lower().rstrip(".")
    return any(host == domain or host.endswith(f".{domain}") for domain in allowed_domains)


async def validate_public_url(
    url: str,
    allowed_domains: tuple[str, ...] = DEFAULT_ALLOWED_RESEARCH_DOMAINS,
) -> str:
    """Validate URL scheme, allowlisted domain, and resolved public IP addresses."""
    parsed = urlparse(url.strip())
    if parsed.scheme.lower() not in ALLOWED_SCHEMES:
        raise SSRFBlockedError(f"Disallowed URL scheme: {parsed.scheme!r}")
    if parsed.username or parsed.password:
        raise SSRFBlockedError("Embedded credentials in URLs are forbidden.")
    if not parsed.hostname:
        raise SSRFBlockedError("URL must include a hostname.")
    if parsed.port not in (None, 443):
        raise SSRFBlockedError(f"Non-standard port {parsed.port} is not allowed.")

    hostname = parsed.hostname.lower().rstrip(".")
    if hostname in {"localhost", "metadata.google.internal"}:
        raise SSRFBlockedError(f"Blocked internal hostname: {hostname}")

    if allowed_domains and not _host_in_allowlist(hostname, allowed_domains):
        raise SSRFBlockedError(f"Domain {hostname!r} is not on the research allowlist.")

    # Reject raw private/non-global IP literals directly
    try:
        literal_ip = ipaddress.ip_address(hostname)
        if _is_forbidden_ip(literal_ip):
            raise SSRFBlockedError("Target IP address is not globally routable.")
        return parsed.geturl()
    except ValueError:
        pass

    loop = asyncio.get_running_loop()
    try:
        addr_info = await loop.getaddrinfo(
            hostname,
            443,
            type=socket.SOCK_STREAM,
        )
    except socket.gaierror as exc:
        raise SSRFBlockedError(f"Could not resolve hostname {hostname!r}.") from exc

    if not addr_info:
        raise SSRFBlockedError(f"No DNS records resolved for {hostname!r}.")

    for entry in addr_info:
        sockaddr = entry[4]
        ip_str = sockaddr[0].split("%")[0]
        ip_obj = ipaddress.ip_address(ip_str)
        if _is_forbidden_ip(ip_obj):
            raise SSRFBlockedError(f"Resolved IP {ip_obj} is forbidden.")

    return parsed.geturl()


async def safe_fetch_public_url(
    url: str,
    *,
    allowed_domains: tuple[str, ...] = DEFAULT_ALLOWED_RESEARCH_DOMAINS,
    headers: dict[str, str] | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> tuple[str, str, bytes]:
    """Fetch a public URL with SSRF validation, manual redirect revalidation, and size caps.

    Returns (final_url, content_type, body_bytes).
    """
    current_url = await validate_public_url(url, allowed_domains=allowed_domains)
    request_headers = {
        "User-Agent": "VenturelumeResearchBot/1.0 (+https://venturelume.app)",
        "Accept": "application/json, text/plain, text/html;q=0.8",
    }
    if headers:
        request_headers.update(headers)

    async with httpx.AsyncClient(
        timeout=httpx.Timeout(REQUEST_TIMEOUT_SECONDS, connect=4.0),
        follow_redirects=False,
        transport=transport,
    ) as client:
        for _hop in range(MAX_REDIRECTS + 1):
            async with client.stream("GET", current_url, headers=request_headers) as resp:
                if resp.status_code in {301, 302, 303, 307, 308}:
                    location = resp.headers.get("location")
                    if not location:
                        raise SSRFBlockedError("Redirect response missing Location header.")
                    next_url = urljoin(current_url, location)
                    current_url = await validate_public_url(
                        next_url,
                        allowed_domains=allowed_domains,
                    )
                    continue

                resp.raise_for_status()
                raw_ct = resp.headers.get("content-type", "").split(";")[0].strip().lower()
                if raw_ct and raw_ct not in ALLOWED_CONTENT_TYPES:
                    raise SSRFBlockedError(f"Disallowed content-type: {raw_ct!r}")

                content_length = resp.headers.get("content-length")
                if (
                    content_length
                    and content_length.isdigit()
                    and int(content_length) > MAX_RESPONSE_BYTES
                ):
                    raise SSRFBlockedError("Response exceeds maximum allowed size.")

                chunks: list[bytes] = []
                total = 0
                async for chunk in resp.aiter_bytes():
                    total += len(chunk)
                    if total > MAX_RESPONSE_BYTES:
                        raise SSRFBlockedError("Response body exceeded maximum allowed size.")
                    chunks.append(chunk)
                return current_url, raw_ct or "text/plain", b"".join(chunks)

        raise SSRFBlockedError("Too many redirects.")
