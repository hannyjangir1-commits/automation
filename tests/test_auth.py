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


@pytest.mark.asyncio
async def test_brevo_email_adapter_success_failure_timeout_and_env_isolation(
    client: AsyncClient,
) -> None:
    from app.services.email import (
        BrevoEmailProvider,
        ConsoleEmailProvider,
        TransactionalEmail,
        get_email_provider,
    )

    # Console-only in development even when email_provider="brevo" and key set
    dev_settings = Settings(
        app_env="development",
        email_provider="brevo",
        brevo_api_key="xkeysib-dev-key-not-used",  # type: ignore[arg-type]
        email_from="verified@venturelume.app",
    )
    assert isinstance(get_email_provider(dev_settings), ConsoleEmailProvider)

    # Production without BREVO_API_KEY fails truthfully (never returns fake console success)
    prod_missing_key = Settings(
        app_env="production",
        email_provider="brevo",
        brevo_api_key="",  # type: ignore[arg-type]
        email_from="verified@venturelume.app",
    )
    prod_provider = get_email_provider(prod_missing_key)
    assert isinstance(prod_provider, BrevoEmailProvider)
    fail_missing = await prod_provider.send(
        TransactionalEmail(
            to_email="student@uni.edu",
            category=TransactionalEmailCategory.EMAIL_VERIFICATION,
            subject="Verify",
            text_body="Verify at https://venturelume.app/auth/verify-email?token=app-tok-123",
        )
    )
    assert fail_missing.delivered is False
    assert fail_missing.provider == "brevo"

    # Mocked Brevo HTTPS success sends exact app-generated verification/reset text
    captured_payload: dict[str, object] = {}

    def _brevo_ok(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == "https://api.brevo.com/v3/smtp/email"
        assert request.headers.get("api-key") == "xkeysib-mocked-test-key"
        captured_payload.update(json.loads(request.content.decode("utf-8")))
        return httpx.Response(201, json={"messageId": "<mock-msg-id>"})

    prod_settings = Settings(
        app_env="production",
        email_provider="brevo",
        brevo_api_key="xkeysib-mocked-test-key",  # type: ignore[arg-type]
        email_from="verified@venturelume.app",
    )
    ok_provider = BrevoEmailProvider(prod_settings, transport=httpx.MockTransport(_brevo_ok))
    app_link = "https://venturelume.app/auth/reset-password?token=app-owned-token-xyz"
    ok_res = await ok_provider.send(
        TransactionalEmail(
            to_email="student@uni.edu",
            category=TransactionalEmailCategory.PASSWORD_RESET,
            subject="Reset your Venturelume password",
            text_body=f"Reset link: {app_link}",
        )
    )
    assert ok_res.delivered is True
    assert ok_res.provider == "brevo"
    assert app_link in str(captured_payload["textContent"])
    assert captured_payload["sender"] == {"name": "Venturelume", "email": "verified@venturelume.app"}

    # Mocked Brevo HTTP 500 error & TimeoutException report truthful failures
    err_provider = BrevoEmailProvider(
        prod_settings,
        transport=httpx.MockTransport(lambda _r: httpx.Response(502, json={"message": "bad gateway"})),
    )
    err_res = await err_provider.send(
        TransactionalEmail(
            to_email="student@uni.edu",
            category=TransactionalEmailCategory.PASSWORD_RESET,
            subject="Reset",
            text_body="Link",
        )
    )
    assert err_res.delivered is False
    assert "502" in err_res.detail

    def _brevo_timeout(_r: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out")

    to_provider = BrevoEmailProvider(prod_settings, transport=httpx.MockTransport(_brevo_timeout))
    to_res = await to_provider.send(
        TransactionalEmail(
            to_email="student@uni.edu",
            category=TransactionalEmailCategory.PASSWORD_RESET,
            subject="Reset",
            text_body="Link",
        )
    )
    assert to_res.delivered is False
    assert "timed out" in to_res.detail.lower()

    # Generic anti-enumeration on /auth/forgot-password
    fp_get = await client.get("/auth/forgot-password")
    csrf = extract_csrf(fp_get.text)
    fp_unknown = await client.post(
        "/auth/forgot-password",
        data={"csrf_token": csrf, "email": "unknown.person@uni.edu"},
    )
    assert fp_unknown.status_code == 200
    assert "if an account matches" in fp_unknown.text.lower() or "check your inbox" in fp_unknown.text.lower()


@pytest.mark.asyncio
async def test_signup_preserves_guest_light_or_dark_theme(client: AsyncClient) -> None:
    # 1. Fresh guest on light /auth/signup -> created account stays light on /guide and /chat
    signup_get = await client.get("/auth/signup")
    assert 'data-theme="light"' in signup_get.text
    csrf1 = extract_csrf(signup_get.text)
    after_signup = await client.post(
        "/auth/signup",
        data={
            "csrf_token": csrf1,
            "full_name": "Light Starter",
            "email": "light.starter@uni.edu",
            "password": "StrongPassword1!",
        },
        follow_redirects=True,
    )
    assert after_signup.status_code == 200
    assert 'data-theme="light"' in after_signup.text
    chat_light = await client.get("/chat", follow_redirects=True)
    assert 'data-theme="light"' in chat_light.text

    # Sign out and toggle dark before signing up a second user -> stays dark
    await client.post("/auth/signout", data={"csrf_token": extract_csrf(chat_light.text)})
    s2_get = await client.get("/auth/signup")
    await client.post(
        "/theme",
        data={
            "csrf_token": extract_csrf(s2_get.text),
            "theme": "dark",
            "next_url": "/auth/signup",
        },
    )
    s2_dark = await client.get("/auth/signup")
    assert 'data-theme="dark"' in s2_dark.text
    after_dark = await client.post(
        "/auth/signup",
        data={
            "csrf_token": extract_csrf(s2_dark.text),
            "full_name": "Dark Starter",
            "email": "dark.starter@uni.edu",
            "password": "StrongPassword1!",
        },
        follow_redirects=True,
    )
    assert after_dark.status_code == 200
    assert 'data-theme="dark"' in after_dark.text


@pytest.mark.asyncio
async def test_truthful_email_delivery_status_across_auth_and_profile(
    client: AsyncClient,
    test_settings: Settings,
    db_session: AsyncSession,
) -> None:
    from app.services.auth import request_password_reset
    from app.services.email import get_email_delivery_status

    # Console mode reports local preview honestly on verify-notice?pending=1, forgot-password, and profile
    pending_resp = await client.get("/auth/verify-email?pending=1")
    assert pending_resp.status_code == 200
    assert "local server outbox" in pending_resp.text.lower()
    assert "rather than sent to an external" in pending_resp.text.lower()

    fp_get = await client.get("/auth/forgot-password")
    fp_post = await client.post(
        "/auth/forgot-password",
        data={"csrf_token": extract_csrf(fp_get.text), "email": "nobody@uni.edu"},
    )
    assert fp_post.status_code == 200
    assert "local preview" in fp_post.text.lower()

    await signup_and_login_client(client, email="truthful@uni.edu")
    prof_resp = await client.get("/profile")
    assert prof_resp.status_code == 200
    assert "Email delivery:" in prof_resp.text
    assert "Local preview mode" in prof_resp.text

    # Production without live email provider truthfully reports unavailable without enumeration
    prod_unavailable = Settings(
        app_env="production",
        email_provider="console",
    )
    status_info = get_email_delivery_status(prod_unavailable)
    assert status_info["live_delivery"] is False
    reset_state = await request_password_reset(db_session, prod_unavailable, "truthful@uni.edu")
    assert reset_state == "unavailable"
