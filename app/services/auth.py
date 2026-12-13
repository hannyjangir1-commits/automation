"""Authentication, session management, Google OAuth PKCE, and account export/delete."""

from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlencode

import httpx
from app.config import Settings
from app.models import (
    ChatThread,
    CustomModuleTemplate,
    EmailToken,
    OAuthAccount,
    Project,
    User,
    UserSession,
)
from app.security.passwords import (
    hash_password,
    needs_rehash,
    validate_password_strength,
    verify_password,
)
from app.security.sanitizer import sanitize_plain_text
from app.security.tokens import generate_opaque_token, hash_token
from app.services.email import (
    TransactionalEmail,
    TransactionalEmailCategory,
    get_email_delivery_status,
    get_email_provider,
)
from fastapi import Request
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession


class AuthError(ValueError):
    """Domain error for authentication or authorization failures."""


def _utcnow() -> datetime:
    return datetime.now(UTC)


def _ensure_aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=UTC)


async def create_user_session(
    db: AsyncSession,
    settings: Settings,
    user: User,
    request: Request | None = None,
) -> tuple[str, UserSession]:
    """Create a rotatable server-side session and return (raw_token, UserSession)."""
    raw_token = generate_opaque_token(32)
    ua = ""
    ip = ""
    if request is not None:
        ua = sanitize_plain_text(request.headers.get("user-agent", ""), max_length=250)
        if request.client:
            ip = sanitize_plain_text(request.client.host, max_length=64)

    session = UserSession(
        user_id=user.id,
        token_hash=hash_token(raw_token),
        user_agent=ua,
        ip_address=ip,
        expires_at=_utcnow() + timedelta(hours=settings.session_ttl_hours),
    )
    db.add(session)
    await db.flush()
    return raw_token, session


async def rotate_user_session(
    db: AsyncSession,
    settings: Settings,
    user: User,
    old_raw_token: str | None,
    request: Request | None = None,
) -> tuple[str, UserSession]:
    """Revoke old session token if present and issue a fresh session token."""
    if old_raw_token:
        old_hash = hash_token(old_raw_token)
        result = await db.execute(select(UserSession).where(UserSession.token_hash == old_hash))
        existing = result.scalar_one_or_none()
        if existing and existing.revoked_at is None:
            existing.revoked_at = _utcnow()
    return await create_user_session(db, settings, user, request=request)


async def revoke_session_by_token(db: AsyncSession, raw_token: str) -> None:
    """Revoke a single active session by its raw cookie token."""
    token_hash = hash_token(raw_token)
    result = await db.execute(select(UserSession).where(UserSession.token_hash == token_hash))
    session = result.scalar_one_or_none()
    if session and session.revoked_at is None:
        session.revoked_at = _utcnow()
        await db.commit()


async def revoke_all_user_sessions(db: AsyncSession, user_id: str) -> int:
    """Revoke all active sessions for a user (used on password reset or security logout-all)."""
    result = await db.execute(
        select(UserSession).where(
            UserSession.user_id == user_id,
            UserSession.revoked_at.is_(None),
        )
    )
    sessions = result.scalars().all()
    now = _utcnow()
    for sess in sessions:
        sess.revoked_at = now
    return len(sessions)


async def get_user_from_session_token(db: AsyncSession, raw_token: str | None) -> User | None:
    """Resolve authenticated User from raw session cookie, verifying expiry and revocation."""
    if not raw_token:
        return None
    token_hash = hash_token(raw_token)
    result = await db.execute(select(UserSession).where(UserSession.token_hash == token_hash))
    session = result.scalar_one_or_none()
    if session is None or session.revoked_at is not None:
        return None
    if _ensure_aware(session.expires_at) <= _utcnow():
        return None
    user_result = await db.execute(select(User).where(User.id == session.user_id))
    return user_result.scalar_one_or_none()


async def _issue_email_token(
    db: AsyncSession,
    user: User,
    purpose: str,
    ttl_hours: int = 24,
) -> str:
    raw = generate_opaque_token(32)
    record = EmailToken(
        user_id=user.id,
        purpose=purpose,
        token_hash=hash_token(raw),
        expires_at=_utcnow() + timedelta(hours=ttl_hours),
    )
    db.add(record)
    await db.flush()
    return raw


async def register_user(
    db: AsyncSession,
    settings: Settings,
    *,
    full_name: str,
    email: str,
    password: str,
    initial_theme: str = "dark",
    request: Request | None = None,
    delivery_result_out: dict[str, Any] | None = None,
) -> tuple[User, str]:
    """Register a new email/password account with Argon2id and verification email."""
    normalized_email = email.strip().lower()
    clean_name = sanitize_plain_text(full_name, max_length=120)
    if not clean_name:
        raise AuthError("Please enter your name.")

    pw_errors = validate_password_strength(password)
    if pw_errors:
        raise AuthError(" ".join(pw_errors))

    existing = await db.execute(select(User).where(User.email == normalized_email))
    if existing.scalar_one_or_none() is not None:
        raise AuthError("An account with this email already exists.")

    chosen_theme = initial_theme if initial_theme in {"light", "dark"} else "dark"
    user = User(
        email=normalized_email,
        full_name=clean_name,
        password_hash=hash_password(password),
        is_email_verified=False,
        has_seen_guide=False,
        theme_preference=chosen_theme,
    )
    db.add(user)
    await db.flush()

    verify_token = await _issue_email_token(db, user, purpose="verify_email", ttl_hours=24)
    raw_session, _ = await create_user_session(db, settings, user, request=request)
    await db.commit()
    await db.refresh(user)

    verify_url = f"{settings.app_base_url.rstrip('/')}/auth/verify-email?token={verify_token}"
    provider = get_email_provider(settings)
    delivery = await provider.send(
        TransactionalEmail(
            to_email=user.email,
            category=TransactionalEmailCategory.EMAIL_VERIFICATION,
            subject="Verify your Venturelume email",
            text_body=(
                f"Welcome to Venturelume, {user.full_name}!\n\n"
                f"Verify your email address using this link:\n{verify_url}\n\n"
                "If you did not create this account, you can ignore this message."
            ),
        )
    )
    if delivery_result_out is not None:
        delivery_result_out.update(
            {
                "delivered": delivery.delivered,
                "provider": delivery.provider,
                "detail": delivery.detail,
            }
        )
    if not delivery.delivered:
        import logging

        logging.getLogger(__name__).warning(
            "Verification email not delivered [provider=%s detail=%s]",
            delivery.provider,
            delivery.detail,
        )
    return user, raw_session


async def authenticate_user(
    db: AsyncSession,
    settings: Settings,
    *,
    email: str,
    password: str,
    old_session_token: str | None = None,
    request: Request | None = None,
) -> tuple[User, str]:
    """Authenticate via email/password, rotate session, and send security login notification."""
    normalized_email = email.strip().lower()
    result = await db.execute(select(User).where(User.email == normalized_email))
    user = result.scalar_one_or_none()

    if user is None or not user.password_hash or not verify_password(password, user.password_hash):
        raise AuthError("Invalid email or password.")

    if needs_rehash(user.password_hash):
        user.password_hash = hash_password(password)

    raw_session, _ = await rotate_user_session(
        db, settings, user, old_session_token, request=request
    )
    await db.commit()

    provider = get_email_provider(settings)
    await provider.send(
        TransactionalEmail(
            to_email=user.email,
            category=TransactionalEmailCategory.SECURITY_LOGIN_ALERT,
            subject="New sign-in to your Venturelume account",
            text_body=(
                f"Hi {user.full_name or user.email},\n\n"
                "A new sign-in to your Venturelume account just occurred. "
                "If this wasn't you, reset your password immediately and sign out all devices "
                "from your Profile page."
            ),
        )
    )
    return user, raw_session


async def consume_email_verification(db: AsyncSession, raw_token: str) -> User:
    """Verify user email from single-use token."""
    token_hash = hash_token(raw_token)
    result = await db.execute(
        select(EmailToken).where(
            EmailToken.token_hash == token_hash,
            EmailToken.purpose == "verify_email",
        )
    )
    record = result.scalar_one_or_none()
    if (
        record is None
        or record.used_at is not None
        or _ensure_aware(record.expires_at) <= _utcnow()
    ):
        raise AuthError("This verification link is invalid or has expired.")

    user_res = await db.execute(select(User).where(User.id == record.user_id))
    user = user_res.scalar_one_or_none()
    if user is None:
        raise AuthError("Account not found.")

    record.used_at = _utcnow()
    user.is_email_verified = True
    await db.commit()
    return user


async def is_password_reset_token_valid(db: AsyncSession, raw_token: str) -> bool:
    """Check whether a password-reset token exists, is unused, and has not expired."""
    clean = raw_token.strip()
    if not clean:
        return False
    token_hash = hash_token(clean)
    result = await db.execute(
        select(EmailToken).where(
            EmailToken.token_hash == token_hash,
            EmailToken.purpose == "reset_password",
        )
    )
    record = result.scalar_one_or_none()
    if record is None or record.used_at is not None:
        return False
    return _ensure_aware(record.expires_at) > _utcnow()


async def request_password_reset(db: AsyncSession, settings: Settings, email: str) -> str:
    """Send password reset token if account exists and report truthful provider/delivery status."""
    delivery_status = get_email_delivery_status(settings)
    is_console = delivery_status["provider"] == "console"
    if not delivery_status["live_delivery"] and not is_console:
        return "unavailable"

    normalized_email = email.strip().lower()
    result = await db.execute(select(User).where(User.email == normalized_email))
    user = result.scalar_one_or_none()
    if user is None:
        return "console" if is_console else "sent"

    raw_token = await _issue_email_token(db, user, purpose="reset_password", ttl_hours=2)
    await db.commit()

    reset_url = f"{settings.app_base_url.rstrip('/')}/auth/reset-password?token={raw_token}"
    provider = get_email_provider(settings)
    delivery = await provider.send(
        TransactionalEmail(
            to_email=user.email,
            category=TransactionalEmailCategory.PASSWORD_RESET,
            subject="Reset your Venturelume password",
            text_body=(
                f"Hi {user.full_name or user.email},\n\n"
                f"Reset your password using this link (expires in 2 hours):\n{reset_url}\n\n"
                "If you did not request a password reset, no action is needed."
            ),
        )
    )
    if not delivery.delivered:
        import logging

        logging.getLogger(__name__).warning(
            "Password reset email not delivered [provider=%s detail=%s]",
            delivery.provider,
            delivery.detail,
        )
        return "failed"
    return "console" if delivery.provider == "console" else "sent"


async def reset_password_with_token(db: AsyncSession, raw_token: str, new_password: str) -> User:
    """Validate reset token, update Argon2id hash, and revoke all existing sessions."""
    pw_errors = validate_password_strength(new_password)
    if pw_errors:
        raise AuthError(" ".join(pw_errors))

    token_hash = hash_token(raw_token)
    result = await db.execute(
        select(EmailToken).where(
            EmailToken.token_hash == token_hash,
            EmailToken.purpose == "reset_password",
        )
    )
    record = result.scalar_one_or_none()
    if (
        record is None
        or record.used_at is not None
        or _ensure_aware(record.expires_at) <= _utcnow()
    ):
        raise AuthError("This password reset link is invalid or has expired.")

    user_res = await db.execute(select(User).where(User.id == record.user_id))
    user = user_res.scalar_one_or_none()
    if user is None:
        raise AuthError("Account not found.")

    record.used_at = _utcnow()
    user.password_hash = hash_password(new_password)
    await revoke_all_user_sessions(db, user.id)
    await db.commit()
    return user


def build_google_authorize_url(
    settings: Settings,
    *,
    state: str,
    nonce: str,
    code_challenge: str,
) -> str:
    """Build Google OAuth 2.0 authorization URL with PKCE, state, and nonce."""
    params = {
        "client_id": settings.google_oauth_client_id,
        "redirect_uri": settings.google_oauth_redirect_uri,
        "response_type": "code",
        "scope": "openid email profile",
        "state": state,
        "nonce": nonce,
        "code_challenge": code_challenge,
        "code_challenge_method": "S256",
        "access_type": "online",
        "prompt": "select_account",
    }
    return f"https://accounts.google.com/o/oauth2/v2/auth?{urlencode(params)}"


async def complete_google_oauth(
    db: AsyncSession,
    settings: Settings,
    *,
    code: str,
    code_verifier: str,
    expected_nonce: str,
    old_session_token: str | None = None,
    initial_theme: str = "dark",
    request: Request | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> tuple[User, str]:
    """Exchange Google OAuth code with PKCE verifier, verify ID token claims, and sign in."""
    if not settings.google_oauth_enabled:
        raise AuthError("Google OAuth is not configured.")

    async with httpx.AsyncClient(timeout=12.0, transport=transport) as client:
        token_resp = await client.post(
            "https://oauth2.googleapis.com/token",
            data={
                "client_id": settings.google_oauth_client_id,
                "client_secret": settings.google_oauth_client_secret.get_secret_value(),
                "code": code,
                "code_verifier": code_verifier,
                "grant_type": "authorization_code",
                "redirect_uri": settings.google_oauth_redirect_uri,
            },
        )
        if token_resp.status_code >= 400:
            raise AuthError("Google sign-in failed during token exchange.")
        token_data = token_resp.json()
        access_token = token_data.get("access_token")
        id_token = token_data.get("id_token")
        if not access_token or not id_token:
            raise AuthError("Google response missing required OAuth tokens.")

        # Validate token claims via Google tokeninfo + userinfo
        info_resp = await client.get(
            "https://oauth2.googleapis.com/tokeninfo",
            params={"id_token": id_token},
        )
        if info_resp.status_code >= 400:
            raise AuthError("Could not verify Google identity token.")
        claims = info_resp.json()
        if claims.get("aud") != settings.google_oauth_client_id:
            raise AuthError("Google token audience mismatch.")
        if claims.get("nonce") != expected_nonce:
            raise AuthError("Google token nonce mismatch.")

        sub = str(claims.get("sub", ""))
        email = str(claims.get("email", "")).strip().lower()
        email_verified = str(claims.get("email_verified", "")).lower() in {"true", "1"}
        name = (
            sanitize_plain_text(str(claims.get("name", "")), max_length=120) or email.split("@")[0]
        )

        if not sub or not email or not email_verified:
            raise AuthError("Google account must have a verified email address.")

    oauth_res = await db.execute(
        select(OAuthAccount).where(
            OAuthAccount.provider == "google",
            OAuthAccount.provider_subject == sub,
        )
    )
    oauth_link = oauth_res.scalar_one_or_none()
    user: User | None = None
    if oauth_link is not None:
        u_res = await db.execute(select(User).where(User.id == oauth_link.user_id))
        user = u_res.scalar_one_or_none()
    else:
        u_res = await db.execute(select(User).where(User.email == email))
        user = u_res.scalar_one_or_none()
        if user is None:
            chosen_theme = initial_theme if initial_theme in {"light", "dark"} else "dark"
            user = User(
                email=email,
                full_name=name,
                password_hash=None,
                is_email_verified=True,
                has_seen_guide=False,
                theme_preference=chosen_theme,
            )
            db.add(user)
            await db.flush()
        else:
            user.is_email_verified = True
        db.add(OAuthAccount(user_id=user.id, provider="google", provider_subject=sub))

    assert user is not None
    raw_session, _ = await rotate_user_session(
        db, settings, user, old_session_token, request=request
    )
    await db.commit()
    return user, raw_session


async def export_user_account_data(db: AsyncSession, user: User) -> dict[str, Any]:
    """Export all user-owned profile, projects, modules, templates, and chats as portable JSON."""
    proj_res = await db.execute(select(Project).where(Project.user_id == user.id))
    projects = proj_res.scalars().all()

    thread_res = await db.execute(select(ChatThread).where(ChatThread.user_id == user.id))
    threads = thread_res.scalars().all()

    tmpl_res = await db.execute(
        select(CustomModuleTemplate).where(CustomModuleTemplate.user_id == user.id)
    )
    templates = tmpl_res.scalars().all()

    return {
        "exported_at": _utcnow().isoformat(),
        "account": {
            "id": user.id,
            "email": user.email,
            "full_name": user.full_name,
            "is_email_verified": user.is_email_verified,
            "theme_preference": user.theme_preference,
            "created_at": user.created_at.isoformat(),
        },
        "projects": [
            {
                "id": p.id,
                "title": p.title,
                "one_liner": p.one_liner,
                "summary": p.summary,
                "status": p.status,
                "is_pinned": p.is_pinned,
                "created_at": p.created_at.isoformat(),
                "updated_at": p.updated_at.isoformat(),
            }
            for p in projects
        ],
        "custom_module_templates": [
            {"id": t.id, "title": t.title, "prompt_instruction": t.prompt_instruction}
            for t in templates
        ],
        "chat_threads": [
            {
                "id": c.id,
                "title": c.title,
                "stage": c.stage,
                "collected_facts": c.collected_facts_json,
                "created_at": c.created_at.isoformat(),
            }
            for c in threads
        ],
    }


async def delete_user_account(db: AsyncSession, user_id: str) -> None:
    """Permanently delete a user and cascade-delete all owned projects, modules, and sessions."""
    await db.execute(delete(User).where(User.id == user_id))
    await db.commit()
