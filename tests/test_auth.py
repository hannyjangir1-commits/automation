"""Authentication, email verification, password reset, Google OAuth PKCE, guide, and account tests."""

import json
import re
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from app.config import Settings
from app.models import User
from app.services.auth import complete_google_oauth
from app.services.email import TransactionalEmailCategory, get_console_outbox
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from tests.conftest import extract_csrf, signup_and_login_client


@pytest.mark.asyncio
async def test_signup_guide_skip_reopen_and_email_verification(client: AsyncClient) -> None:
    await signup_and_login_client(client, email="founder@uni.edu")

    # Verification email queued in console provider
    outbox = get_console_outbox()
    assert any(m.category == TransactionalEmailCategory.EMAIL_VERIFICATION for m in outbox)
    verify_mail = next(
        m for m in outbox if m.category == TransactionalEmailCategory.EMAIL_VERIFICATION
    )
    match = re.search(r"token=([A-Za-z0-9_-]+)", verify_mail.text_body)
    assert match is not None

    verify_resp = await client.get(f"/auth/verify-email?token={match.group(1)}")
    assert verify_resp.status_code == 200
    assert "verified" in verify_resp.text.lower()

    # One-time guide renders on first visit
    guide = await client.get("/guide")
    assert guide.status_code == 200
    csrf = extract_csrf(guide.text)

    # Skip guide
    skip_resp = await client.post(
        "/guide/complete",
        data={"csrf_token": csrf, "destination": "/dashboard"},
        follow_redirects=False,
    )
    assert skip_resp.status_code == 303
    assert skip_resp.headers["location"] == "/dashboard"

    # Subsequent /guide redirects to dashboard unless reopen=1 from Profile
    guide_again = await client.get("/guide", follow_redirects=False)
    assert guide_again.status_code == 303
    reopened = await client.get("/guide?reopen=1")
    assert reopened.status_code == 200


@pytest.mark.asyncio
async def test_password_reset_revokes_existing_sessions(client: AsyncClient) -> None:
    await signup_and_login_client(client, email="reset@uni.edu", password="OldPassword1!")

    # Confirm authenticated
    dash = await client.get("/dashboard")
    assert dash.status_code == 200

    # Request password reset
    forgot_page = await client.get("/auth/forgot-password")
    csrf = extract_csrf(forgot_page.text)
    await client.post(
        "/auth/forgot-password",
        data={"csrf_token": csrf, "email": "reset@uni.edu"},
    )
    reset_mail = next(
        m
        for m in reversed(get_console_outbox())
        if m.category == TransactionalEmailCategory.PASSWORD_RESET
    )
    token_match = re.search(r"token=([A-Za-z0-9_-]+)", reset_mail.text_body)
    assert token_match is not None

    reset_page = await client.get(f"/auth/reset-password?token={token_match.group(1)}")
    reset_csrf = extract_csrf(reset_page.text)
    res = await client.post(
        "/auth/reset-password",
        data={
            "csrf_token": reset_csrf,
            "token": token_match.group(1),
            "new_password": "NewStrongPass2@",
        },
        follow_redirects=False,
    )
    assert res.status_code == 303

    # Old session cookie is now invalidated
    dash_after = await client.get("/dashboard", follow_redirects=False)
    assert dash_after.status_code == 303
    assert dash_after.headers["location"] == "/auth/signin"


@pytest.mark.asyncio
async def test_google_oauth_pkce_state_and_nonce(
    client: AsyncClient,
    db_session: AsyncSession,
    test_settings: Settings,
) -> None:
    login_resp = await client.get("/auth/google/login", follow_redirects=False)
    assert login_resp.status_code == 302
    parsed = urlparse(login_resp.headers["location"])
    qs = parse_qs(parsed.query)
    assert qs["code_challenge_method"] == ["S256"]
    assert "state" in qs and "nonce" in qs

    # Mismatched state is rejected cleanly
    bad_cb = await client.get(
        "/auth/google/callback?code=abc&state=wrong-state", follow_redirects=False
    )
    assert bad_cb.status_code == 303
    assert "Invalid+or+expired+OAuth+state" in bad_cb.headers["location"]

    # Direct service test with mocked Google OAuth transport verifying nonce & audience
    def _mock_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/token":
            return httpx.Response(
                200,
                json={"access_token": "mock-access", "id_token": "mock-id"},
            )
        if request.url.path == "/tokeninfo":
            return httpx.Response(
                200,
                json={
                    "aud": test_settings.google_oauth_client_id,
                    "nonce": "expected-nonce-123",
                    "sub": "google-sub-999",
                    "email": "oauth.student@uni.edu",
                    "email_verified": "true",
                    "name": "OAuth Student",
                },
            )
        return httpx.Response(404)

    transport = httpx.MockTransport(_mock_handler)
    user, raw_session = await complete_google_oauth(
        db_session,
        test_settings,
        code="auth-code",
        code_verifier="verifier-xyz",
        expected_nonce="expected-nonce-123",
        transport=transport,
    )
    assert user.email == "oauth.student@uni.edu"
    assert user.is_email_verified is True
    assert len(raw_session) > 20


@pytest.mark.asyncio
async def test_account_export_and_delete(client: AsyncClient, db_session: AsyncSession) -> None:
    await signup_and_login_client(client, email="delete.me@uni.edu")

    export_resp = await client.get("/profile/export")
    assert export_resp.status_code == 200
    payload = json.loads(export_resp.text)
    assert payload["account"]["email"] == "delete.me@uni.edu"
    assert len(payload["projects"]) == 1  # Seeded sample project

    prof = await client.get("/profile")
    csrf = extract_csrf(prof.text)
    del_resp = await client.post(
        "/profile/delete",
        data={"csrf_token": csrf, "confirm_email": "delete.me@uni.edu"},
        follow_redirects=False,
    )
    assert del_resp.status_code == 303

    res = await db_session.execute(select(User).where(User.email == "delete.me@uni.edu"))
    assert res.scalar_one_or_none() is None
