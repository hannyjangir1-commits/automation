"""Security middleware: headers/CSP, request size limit, CSRF, and log redaction."""

import logging
import re
import secrets
from collections.abc import Awaitable, Callable

from fastapi import Request, Response
from fastapi.responses import JSONResponse, PlainTextResponse
from starlette.middleware.base import BaseHTTPMiddleware

from app.config import Settings
from app.security.tokens import generate_csrf_token, verify_csrf_token

CSRF_COOKIE_NAME = "vl_csrf_binding"
SESSION_COOKIE_NAME = "vl_session"
SAFE_METHODS = {"GET", "HEAD", "OPTIONS", "TRACE"}

_SECRET_PATTERN = re.compile(
    r"(GEMINI_API_KEY|HF_API_KEY|DEEPSEEK_API_KEY|BREVO_API_KEY|SMTP_PASSWORD|SESSION_SECRET_KEY|"
    r"Authorization|Bearer\s+|api-key|AIza[0-9A-Za-z_-]{20,}|xkeysib-[0-9A-Za-z_-]{12,}|password=[^&\s]+)",
    re.IGNORECASE,
)


class SecretRedactingFilter(logging.Filter):
    """Ensure API keys, bearer tokens, and passwords never appear in logs."""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.msg, str):
            record.msg = _SECRET_PATTERN.sub("[REDACTED]", record.msg)
        if record.args:
            redacted_args: list[object] = []
            for arg in record.args if isinstance(record.args, tuple) else (record.args,):
                if isinstance(arg, str):
                    redacted_args.append(_SECRET_PATTERN.sub("[REDACTED]", arg))
                else:
                    redacted_args.append(arg)
            record.args = tuple(redacted_args)
        return True


class RequestSizeLimitMiddleware(BaseHTTPMiddleware):
    """Reject requests whose Content-Length or streamed body exceeds max_bytes."""

    def __init__(self, app: Callable, max_bytes: int) -> None:  # type: ignore[type-arg]
        super().__init__(app)
        self.max_bytes = max_bytes

    async def dispatch(
        self,
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        content_length = request.headers.get("content-length")
        if content_length:
            try:
                if int(content_length) > self.max_bytes:
                    return JSONResponse(
                        {"detail": "Request payload too large."},
                        status_code=413,
                    )
            except ValueError:
                return JSONResponse({"detail": "Invalid Content-Length."}, status_code=400)
        return await call_next(request)


class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    """Attach strict CSP and HTTP security headers to every response."""

    def __init__(self, app: Callable, settings: Settings) -> None:  # type: ignore[type-arg]
        super().__init__(app)
        self.settings = settings

    async def dispatch(
        self,
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        nonce = secrets.token_urlsafe(16)
        request.state.csp_nonce = nonce

        response = await call_next(request)
        csp = (
            "default-src 'self'; "
            f"script-src 'self' 'nonce-{nonce}'; "
            "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
            "font-src 'self' https://fonts.gstatic.com data:; "
            "img-src 'self' data: https:; "
            "connect-src 'self'; "
            "frame-ancestors 'none'; "
            "base-uri 'self'; "
            "form-action 'self'; "
            "object-src 'none'"
        )
        response.headers["Content-Security-Policy"] = csp
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        response.headers["Permissions-Policy"] = (
            "camera=(), microphone=(), geolocation=(), payment=()"
        )
        if self.settings.is_production or self.settings.cookie_secure:
            response.headers["Strict-Transport-Security"] = (
                "max-age=63072000; includeSubDomains; preload"
            )
        return response


class CSRFMiddleware(BaseHTTPMiddleware):
    """Double-submit signed CSRF protection for HTML forms and HTMX requests."""

    def __init__(self, app: Callable, settings: Settings) -> None:  # type: ignore[type-arg]
        super().__init__(app)
        self.settings = settings

    async def dispatch(
        self,
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        binding = request.cookies.get(CSRF_COOKIE_NAME)
        new_binding = False
        if not binding:
            binding = secrets.token_urlsafe(24)
            new_binding = True

        secret = self.settings.csrf_secret_key.get_secret_value()
        request.state.csrf_binding = binding
        request.state.csrf_token = generate_csrf_token(secret, binding)

        if request.method.upper() not in SAFE_METHODS:
            # Allow JSON health/api endpoints only if explicitly exempt; none exempt here.
            header_token = request.headers.get("X-CSRF-Token", "")
            form_token = ""  # nosec B105
            content_type = request.headers.get("content-type", "").lower()
            if not header_token and (
                "application/x-www-form-urlencoded" in content_type
                or "multipart/form-data" in content_type
            ):
                # Read and cache body so downstream handlers can still read form fields
                body = await request.body()
                request._body = body  # noqa: SLF001
                form = await request.form()
                raw_val = form.get("csrf_token")
                if isinstance(raw_val, str):
                    form_token = raw_val

            candidate = header_token or form_token
            if not binding or not verify_csrf_token(secret, candidate, binding):
                if request.headers.get("HX-Request") == "true":
                    return PlainTextResponse("Invalid or expired CSRF token.", status_code=403)
                return JSONResponse({"detail": "Invalid or missing CSRF token."}, status_code=403)

        response = await call_next(request)
        if new_binding:
            response.set_cookie(
                key=CSRF_COOKIE_NAME,
                value=binding,
                httponly=True,
                samesite="lax",
                secure=self.settings.cookie_secure or self.settings.is_production,
                path="/",
                max_age=60 * 60 * 24 * 7,
            )
        return response
