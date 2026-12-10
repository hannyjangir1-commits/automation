"""Live public research service with strict SSRF protection and untrusted-source labeling."""

import json
import logging
from dataclasses import dataclass
from urllib.parse import quote_plus

import httpx
from app.security.sanitizer import sanitize_plain_text
from app.security.ssrf import SSRFBlockedError, safe_fetch_public_url

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ResearchFinding:
    """Sanitized external finding labeled as untrusted external content."""

    source_name: str
    title: str
    url: str
    snippet: str
    is_untrusted_external: bool = True

    def to_prompt_block(self) -> str:
        """Render finding with explicit prompt-injection boundary labeling."""
        return (
            f"[UNTRUSTED EXTERNAL SOURCE: {self.source_name} | {self.title}]\n"
            f"Summary: {self.snippet}\n"
            "[END UNTRUSTED EXTERNAL SOURCE]"
        )


async def fetch_wikipedia_research(
    query: str,
    *,
    limit: int = 2,
    transport: httpx.AsyncBaseTransport | None = None,
) -> list[ResearchFinding]:
    """Query Wikipedia public API for background market/domain facts."""
    clean_query = sanitize_plain_text(query, max_length=160)
    if not clean_query:
        return []

    search_url = (
        "https://en.wikipedia.org/w/api.php"
        f"?action=query&list=search&srsearch={quote_plus(clean_query)}"
        f"&srlimit={max(1, min(limit, 3))}&format=json&utf8=1"
    )
    findings: list[ResearchFinding] = []
    try:
        _final_url, _ct, raw_bytes = await safe_fetch_public_url(
            search_url,
            transport=transport,
        )
        payload = json.loads(raw_bytes.decode("utf-8", errors="replace"))
        results = payload.get("query", {}).get("search", [])
        for item in results[:limit]:
            title = sanitize_plain_text(str(item.get("title", "")), max_length=120)
            raw_snippet = str(item.get("snippet", ""))
            snippet = sanitize_plain_text(raw_snippet, max_length=500)
            if title and snippet:
                page_slug = quote_plus(title.replace(" ", "_"))
                findings.append(
                    ResearchFinding(
                        source_name="Wikipedia",
                        title=title,
                        url=f"https://en.wikipedia.org/wiki/{page_slug}",
                        snippet=snippet,
                    )
                )
    except (SSRFBlockedError, httpx.HTTPError, json.JSONDecodeError, UnicodeDecodeError) as exc:
        logger.warning("Research fetch skipped/failed safely: %s", type(exc).__name__)
    return findings
