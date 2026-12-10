"""Transactional-only email abstraction (no promotional mail allowed)."""

import asyncio
import logging
import smtplib
from dataclasses import dataclass, field
from email.message import EmailMessage
from enum import StrEnum
from typing import Protocol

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


class SupabaseAuthEmailProvider:
    """Free-tier Supabase Auth transactional email integration with SMTP/console fallback."""

    def __init__(self, settings: Settings, fallback: EmailProvider) -> None:
        self._supabase_url = settings.supabase_url.rstrip("/")
        self._anon_key = settings.supabase_anon_key.get_secret_value()
        self._fallback = fallback

    async def send(self, message: TransactionalEmail) -> EmailDeliveryResult:
        if not self._anon_key or message.category not in {
            TransactionalEmailCategory.EMAIL_VERIFICATION,
            TransactionalEmailCategory.PASSWORD_RESET,
        }:
            return await self._fallback.send(message)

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
            logger.warning("Supabase Auth email request failed; using fallback provider.")

        return await self._fallback.send(message)


_console_singleton = ConsoleEmailProvider()


def get_console_outbox() -> list[TransactionalEmail]:
    """Return captured console outbox messages (for tests and local inspection)."""
    return _console_singleton.outbox


def get_email_provider(settings: Settings) -> EmailProvider:
    """Instantiate configured transactional email provider."""
    if settings.email_provider == "smtp" and settings.smtp_host:
        return SMTPEmailProvider(settings)
    if settings.email_provider == "supabase_auth":
        fallback: EmailProvider = (
            SMTPEmailProvider(settings) if settings.smtp_host else _console_singleton
        )
        return SupabaseAuthEmailProvider(settings, fallback=fallback)
    return _console_singleton
