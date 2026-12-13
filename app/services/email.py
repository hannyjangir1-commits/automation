"""Transactional-only email abstraction (no promotional mail allowed)."""

import asyncio
import logging
import smtplib
from dataclasses import dataclass, field
from email.message import EmailMessage
from enum import StrEnum
from typing import Any, Protocol

import httpx
from app.config import Settings

logger = logging.getLogger(__name__)


class TransactionalEmailCategory(StrEnum):
    """Strictly transactional categories permitted by Venturelume."""

    EMAIL_VERIFICATION = "email_verification"
    PASSWORD_RESET = "password_reset"  # noqa: S105  # nosec B105
    SECURITY_LOGIN_ALERT = "security_login_alert"
    ACCOUNT_NOTIFICATION = "account_notification"


@dataclass(frozen=True)
class TransactionalEmail:
    """Typed transactional email payload."""

    to_email: str
    category: TransactionalEmailCategory
    subject: str
    text_body: str
    html_body: str | None = None


@dataclass(frozen=True)
class EmailDeliveryResult:
    """Outcome of a transactional email dispatch attempt."""

    delivered: bool
    provider: str
    detail: str = ""


class EmailProvider(Protocol):
    """Pluggable provider interface for transactional emails."""

    async def send(self, message: TransactionalEmail) -> EmailDeliveryResult:
        """Dispatch a transactional email."""
        ...


@dataclass
class ConsoleEmailProvider:
    """Safe development/test email provider storing outbox items without leaking secrets."""

    outbox: list[TransactionalEmail] = field(default_factory=list)

    async def send(self, message: TransactionalEmail) -> EmailDeliveryResult:
        self.outbox.append(message)
        logger.info(
            "Transactional email queued [provider=console category=%s subject=%r]",
            message.category.value,
            message.subject,
        )
        return EmailDeliveryResult(delivered=True, provider="console", detail="Recorded in outbox")


class SMTPEmailProvider:
    """Pluggable standard SMTP STARTTLS provider (free with any standard SMTP relay)."""

    def __init__(self, settings: Settings) -> None:
        self._host = settings.smtp_host
        self._port = settings.smtp_port
        self._username = settings.smtp_username
        self._password = settings.smtp_password.get_secret_value()
        self._from_email = settings.email_from

    def _send_sync(self, message: TransactionalEmail) -> None:
        msg = EmailMessage()
        msg["Subject"] = message.subject
        msg["From"] = self._from_email
        msg["To"] = message.to_email
        msg.set_content(message.text_body)
        if message.html_body:
            msg.add_alternative(message.html_body, subtype="html")

        with smtplib.SMTP(self._host, self._port, timeout=10) as smtp:
            smtp.ehlo()
            smtp.starttls()
            smtp.ehlo()
            if self._username and self._password:
                smtp.login(self._username, self._password)
            smtp.send_message(msg)

    async def send(self, message: TransactionalEmail) -> EmailDeliveryResult:
        if not self._host:
            return EmailDeliveryResult(
                delivered=False,
                provider="smtp",
                detail="SMTP_HOST is not configured",
            )
        await asyncio.to_thread(self._send_sync, message)
        logger.info(
            "Transactional email sent [provider=smtp category=%s]",
            message.category.value,
        )
        return EmailDeliveryResult(delivered=True, provider="smtp")


class BrevoEmailProvider:
    """Optional Brevo HTTPS v3 transactional email adapter sending exact app-generated copy."""

    API_URL = "https://api.brevo.com/v3/smtp/email"
    TIMEOUT_SECONDS = 8.0

    def __init__(
        self,
        settings: Settings,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._api_key = settings.brevo_api_key.get_secret_value().strip()
        self._from_email = settings.email_from.strip()
        self._app_name = settings.app_name.strip() or "Venturelume"
        self._transport = transport

    async def send(self, message: TransactionalEmail) -> EmailDeliveryResult:
        if not self._api_key or "@" not in self._from_email:
            logger.warning(
                "Brevo delivery aborted: missing API key or EMAIL_FROM [category=%s]",
                message.category.value,
            )
            return EmailDeliveryResult(
                delivered=False,
                provider="brevo",
                detail="Brevo API key or verified EMAIL_FROM is not configured.",
            )

        payload: dict[str, Any] = {
            "sender": {"name": self._app_name, "email": self._from_email},
            "to": [{"email": message.to_email}],
            "subject": message.subject,
            "textContent": message.text_body,
        }
        if message.html_body:
            payload["htmlContent"] = message.html_body

        try:
            async with httpx.AsyncClient(
                timeout=self.TIMEOUT_SECONDS,
                transport=self._transport,
            ) as client:
                resp = await client.post(
                    self.API_URL,
                    headers={
                        "api-key": self._api_key,
                        "Content-Type": "application/json",
                        "Accept": "application/json",
                    },
                    json=payload,
                )
            if 200 <= resp.status_code < 300:
                logger.info(
                    "Transactional email sent [provider=brevo category=%s]",
                    message.category.value,
                )
                return EmailDeliveryResult(delivered=True, provider="brevo")
            logger.warning(
                "Brevo delivery failed [status=%s category=%s]",
                resp.status_code,
                message.category.value,
            )
            return EmailDeliveryResult(
                delivered=False,
                provider="brevo",
                detail=f"Brevo API returned HTTP {resp.status_code}",
            )
        except httpx.TimeoutException:
            logger.warning("Brevo delivery timed out [category=%s]", message.category.value)
            return EmailDeliveryResult(
                delivered=False,
                provider="brevo",
                detail="Brevo API request timed out",
            )
        except httpx.HTTPError as exc:
            logger.warning(
                "Brevo delivery transport error [type=%s category=%s]",
                type(exc).__name__,
                message.category.value,
            )
            return EmailDeliveryResult(
                delivered=False,
                provider="brevo",
                detail=f"Brevo request failed ({type(exc).__name__})",
            )


class UnavailableEmailProvider:
    """Truthful production failure provider when no real delivery backend is active."""

    def __init__(self, reason: str) -> None:
        self._reason = reason

    async def send(self, message: TransactionalEmail) -> EmailDeliveryResult:
        logger.warning(
            "Email not delivered [provider=unavailable category=%s reason=%s]",
            message.category.value,
            self._reason,
        )
        return EmailDeliveryResult(delivered=False, provider="unavailable", detail=self._reason)


class SupabaseAuthEmailProvider:
    """Legacy Supabase Auth trigger wrapper (note: production paths use Brevo/SMTP for app tokens)."""

    def __init__(self, settings: Settings, fallback: EmailProvider | None) -> None:
        self._supabase_url = settings.supabase_url.rstrip("/")
        self._anon_key = settings.supabase_anon_key.get_secret_value()
        self._fallback = fallback

    async def send(self, message: TransactionalEmail) -> EmailDeliveryResult:
        if not self._anon_key or message.category not in {
            TransactionalEmailCategory.EMAIL_VERIFICATION,
            TransactionalEmailCategory.PASSWORD_RESET,
        }:
            if self._fallback is not None:
                return await self._fallback.send(message)
            return EmailDeliveryResult(
                delivered=False,
                provider="supabase_auth",
                detail="Supabase email fallback unavailable",
            )

        endpoint = (
            f"{self._supabase_url}/auth/v1/recover"
            if message.category == TransactionalEmailCategory.PASSWORD_RESET
            else f"{self._supabase_url}/auth/v1/resend"
        )
        payload: dict[str, str] = {"email": message.to_email}
        if message.category == TransactionalEmailCategory.EMAIL_VERIFICATION:
            payload["type"] = "signup"

        try:
            async with httpx.AsyncClient(timeout=8.0) as client:
                resp = await client.post(
                    endpoint,
                    headers={
                        "apikey": self._anon_key,
                        "Content-Type": "application/json",
                    },
                    json=payload,
                )
            if resp.status_code < 400:
                logger.info(
                    "Transactional email triggered [provider=supabase_auth category=%s]",
                    message.category.value,
                )
                return EmailDeliveryResult(delivered=True, provider="supabase_auth")
        except httpx.HTTPError:
            logger.warning("Supabase Auth email request failed.")

        if self._fallback is not None:
            return await self._fallback.send(message)
        return EmailDeliveryResult(
            delivered=False,
            provider="supabase_auth",
            detail="Supabase Auth email delivery failed",
        )


_console_singleton = ConsoleEmailProvider()


def get_console_outbox() -> list[TransactionalEmail]:
    """Return captured console outbox messages (for tests and local inspection)."""
    return _console_singleton.outbox


def get_email_provider(settings: Settings) -> EmailProvider:
    """Instantiate configured transactional email provider (console-only in development)."""
    if settings.app_env == "development":
        return _console_singleton

    if settings.email_provider == "brevo":
        return BrevoEmailProvider(settings)
    if settings.email_provider == "smtp":
        if settings.smtp_host or settings.is_production:
            return SMTPEmailProvider(settings)
        return _console_singleton
    if settings.email_provider == "supabase_auth":
        if settings.is_production:
            return UnavailableEmailProvider(
                "Use brevo or smtp in production so app-generated tokens are sent directly."
            )
        return _console_singleton
    if settings.is_production:
        return UnavailableEmailProvider("Console email provider cannot deliver in production.")
    return _console_singleton


def get_email_delivery_status(settings: Settings) -> dict[str, Any]:
    """Return truthful summary of whether transactional emails deliver externally or locally."""
    if settings.app_env == "development":
        return {
            "provider": "console",
            "live_delivery": False,
            "label": "Local preview mode (recorded in server outbox; no external inbox delivery)",
        }
    if settings.email_provider == "brevo":
        has_key = bool(settings.brevo_api_key.get_secret_value().strip())
        has_sender = "@" in settings.email_from.strip()
        if has_key and has_sender:
            return {
                "provider": "brevo",
                "live_delivery": True,
                "label": "Live transactional delivery active (Brevo HTTPS)",
            }
        return {
            "provider": "brevo",
            "live_delivery": False,
            "label": "Email delivery unavailable (Brevo API key or verified EMAIL_FROM missing)",
        }
    if settings.email_provider == "smtp":
        if settings.smtp_host.strip():
            return {
                "provider": "smtp",
                "live_delivery": True,
                "label": "Live transactional delivery active (SMTP)",
            }
        return {
            "provider": "smtp",
            "live_delivery": False,
            "label": "Email delivery unavailable (SMTP_HOST is not configured)",
        }
    if settings.is_production:
        return {
            "provider": "unavailable",
            "live_delivery": False,
            "label": "Email delivery unavailable (no transactional provider configured)",
        }
    return {
        "provider": "console",
        "live_delivery": False,
        "label": "Local preview mode (recorded in server outbox; no external inbox delivery)",
    }
