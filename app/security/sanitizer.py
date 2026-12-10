"""Markdown rendering and strict HTML/XSS sanitization."""

import markdown
import nh3
from markupsafe import Markup

_ALLOWED_TAGS: set[str] = {
    "p",
    "br",
    "strong",
    "em",
    "b",
    "i",
    "u",
    "s",
    "code",
    "pre",
    "blockquote",
    "ul",
    "ol",
    "li",
    "h1",
    "h2",
    "h3",
    "h4",
    "hr",
    "table",
    "thead",
    "tbody",
    "tr",
    "th",
    "td",
    "a",
}

_ALLOWED_ATTRIBUTES: dict[str, set[str]] = {
    "a": {"href", "title"},
    "code": {"class"},
}

_ALLOWED_URL_SCHEMES: set[str] = {"https", "http"}


def render_safe_markdown(text: str) -> Markup:
    """Convert Markdown text to strictly sanitized HTML safe against XSS."""
    if not text:
        return Markup("")
    raw_html = markdown.markdown(
        text,
        extensions=["fenced_code", "tables", "nl2br"],
        output_format="html",
    )
    cleaned = nh3.clean(
        raw_html,
        tags=_ALLOWED_TAGS,
        attributes=_ALLOWED_ATTRIBUTES,
        url_schemes=_ALLOWED_URL_SCHEMES,
        link_rel="noopener noreferrer nofollow",
        strip_comments=True,
    )
    return Markup(cleaned)  # noqa: S704  # nosec B704


def sanitize_plain_text(text: str, max_length: int = 10000) -> str:
    """Strip HTML tags and control characters from plain text inputs."""
    stripped = nh3.clean(text, tags=set())
    cleaned = "".join(ch for ch in stripped if ch == "\n" or ch == "\t" or ord(ch) >= 32)
    return cleaned.strip()[:max_length]
