"""Shared FastAPI dependencies, Jinja2 templates, and request helpers."""

from pathlib import Path
from typing import Any

from fastapi import Depends, HTTPException, Request, status
from fastapi.responses import RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings, get_settings
from app.db import get_db
from app.models import User
from app.security.middleware import SESSION_COOKIE_NAME
from app.security.rate_limit import rate_limiter
from app.security.sanitizer import render_safe_markdown
from app.services.auth import get_user_from_session_token
from app.services.email import get_email_delivery_status

TEMPLATES_DIR = Path(__file__).resolve().parent.parent / "templates"
templates = Jinja2Templates(directory=str(TEMPLATES_DIR))
templates.env.filters["markdown"] = render_safe_markdown


def get_client_ip(request: Request) -> str:
    """Return best-effort client IP for rate limiting."""
    forwarded = request.headers.get("x-forwarded-for", "").split(",")[0].strip()
    if forwarded:
        return forwarded
    return request.client.host if request.client else "unknown"


async def enforce_rate_limit(
    request: Request,
    *,
    bucket: str,
    limit: int,
    window_seconds: int,
) -> None:
    """Raise HTTP 429 when rate limit is exceeded."""
    key = f"{bucket}:{get_client_ip(request)}"
    allowed, retry_after = await rate_limiter.check(key, limit=limit, window_seconds=window_seconds)
    if not allowed:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many requests. Please wait a moment and try again.",
            headers={"Retry-After": str(retry_after)},
        )


async def get_optional_user(
    request: Request,
    db: AsyncSession = Depends(get_db),
) -> User | None:
    """Return currently authenticated user or None."""
    raw_token = request.cookies.get(SESSION_COOKIE_NAME)
    user = await get_user_from_session_token(db, raw_token)
    request.state.user = user
    return user


class _RedirectToSignin(Exception):
    """Internal control flow exception redirected to /auth/signin."""


async def require_user(
    request: Request,
    user: User | None = Depends(get_optional_user),
) -> User:
    """Require an authenticated user or redirect browser requests to sign-in."""
    if user is None:
        if request.headers.get("HX-Request") == "true":
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED, detail="Sign in required."
            )
        raise _RedirectToSignin()
    return user


def base_template_context(
    request: Request,
    settings: Settings,
    user: User | None = None,
    **extra: Any,
) -> dict[str, Any]:
    """Build standard template context including CSRF token, CSP nonce, theme, and shell state."""
    path = request.url.path
    is_landing = path == "/"
    is_auth = path.startswith("/auth")
    is_public_legal = path in {"/privacy", "/terms", "/contact"}
    is_app_shell = bool(
        user is not None and not is_landing and not is_auth and not is_public_legal
    )
    default_theme = "light" if (is_landing or is_auth or is_public_legal) else "dark"
    theme = user.theme_preference if user else request.cookies.get("vl_theme", default_theme)
    if theme not in {"dark", "light"}:
        theme = default_theme
    email_info = get_email_delivery_status(settings)
    can_deliver_email = bool(email_info["live_delivery"] or email_info["provider"] == "console")
    ctx: dict[str, Any] = {
        "request": request,
        "settings": settings,
        "user": user,
        "theme": theme,
        "is_landing": is_landing,
        "is_auth": is_auth,
        "is_public_legal": is_public_legal,
        "is_app_shell": is_app_shell,
        "shell_nav": {"projects": [], "threads": []},
        "csrf_token": getattr(request.state, "csrf_token", ""),
        "csp_nonce": getattr(request.state, "csp_nonce", ""),
        "email_delivery_available": can_deliver_email,
        "email_delivery_info": email_info,
    }
    ctx.update(extra)
    return ctx


def set_session_cookie(response: RedirectResponse, settings: Settings, raw_token: str) -> None:
    """Set HttpOnly, SameSite=Lax session cookie."""
    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=raw_token,
        httponly=True,
        samesite="lax",
        secure=settings.cookie_secure or settings.is_production,
        path="/",
        max_age=settings.session_ttl_hours * 3600,
    )


def clear_session_cookie(response: RedirectResponse) -> None:
    """Clear the authentication session cookie."""
    response.delete_cookie(key=SESSION_COOKIE_NAME, path="/")


def get_app_settings() -> Settings:
    """FastAPI dependency returning Settings."""
    return get_settings()
