"""Security tests: password policy, Argon2id, XSS sanitization, CSRF, headers, and log redaction."""

import logging

import pytest
from app.security.middleware import SecretRedactingFilter
from app.security.passwords import hash_password, validate_password_strength, verify_password
from app.security.sanitizer import render_safe_markdown
from httpx import AsyncClient


def test_password_strength_policy() -> None:
    assert validate_password_strength("short1!") != []
    assert validate_password_strength("alllowercase1!") != []
    assert validate_password_strength("ALLUPPERCASE1!") != []
    assert validate_password_strength("NoDigitsHere!") != []
    assert validate_password_strength("NoSymbol1234") != []
    assert validate_password_strength("ValidPass1!") == []


def test_argon2id_hashing_and_verification() -> None:
    pw = "StudentStartup9!"
    hashed = hash_password(pw)
    assert hashed.startswith("$argon2id$")
    assert verify_password(pw, hashed) is True
    assert verify_password("WrongPass9!", hashed) is False


def test_markdown_xss_sanitization() -> None:
    malicious = (
        "# Heading\n\n"
        '<script>alert("xss")</script>\n'
        '<img src="x" onerror="alert(1)">\n'
        "[Click](javascript:alert(1))\n"
        "[Safe](https://en.wikipedia.org/wiki/Startup_company)"
    )
    rendered = str(render_safe_markdown(malicious))
    assert "<script" not in rendered.lower()
    assert "onerror" not in rendered.lower()
    assert "javascript:" not in rendered.lower()
    assert 'href="https://en.wikipedia.org/wiki/Startup_company"' in rendered
    assert "noopener noreferrer nofollow" in rendered


def test_secret_redacting_log_filter() -> None:
    filt = SecretRedactingFilter()
    rec = logging.LogRecord(
        name="test",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg=(
            "Calling with AIzaSyDummySecretValue1234567890, "
            "xkeysib-mocked-secret-key-987654321, and Bearer abcdef"
        ),
        args=(),
        exc_info=None,
    )
    filt.filter(rec)
    assert "AIza" not in rec.msg
    assert "xkeysib-" not in rec.msg
    assert "Bearer abcdef" not in rec.msg
    assert "[REDACTED]" in rec.msg


@pytest.mark.asyncio
async def test_security_headers_and_csrf_enforcement(client: AsyncClient) -> None:
    resp = await client.get("/")
    assert resp.status_code == 200
    assert "Content-Security-Policy" in resp.headers
    assert resp.headers["X-Content-Type-Options"] == "nosniff"
    assert resp.headers["X-Frame-Options"] == "DENY"

    # POST without CSRF token must be rejected
    bad_post = await client.post("/theme", data={"theme": "light"})
    assert bad_post.status_code == 403


@pytest.mark.asyncio
async def test_request_size_limit_enforced(client: AsyncClient) -> None:
    oversized = await client.post(
        "/theme",
        headers={"Content-Length": str(5 * 1024 * 1024)},
        content=b"x",
    )
    assert oversized.status_code == 413
