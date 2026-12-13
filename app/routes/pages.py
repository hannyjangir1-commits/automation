"""Landing page, onboarding guide, profile settings, and health endpoints."""

import json
from typing import Any

from fastapi import APIRouter, Depends, Form, Query, Request, status
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.db import get_db
from app.models import User
from app.routes.deps import (
    base_template_context,
    clear_session_cookie,
    get_app_settings,
    get_optional_user,
    require_user,
    templates,
)
from app.security.sanitizer import sanitize_plain_text
from app.services.auth import (
    delete_user_account,
    export_user_account_data,
    revoke_all_user_sessions,
)
from app.services.email import get_email_delivery_status

router = APIRouter()


@router.get("/healthz")
async def healthz() -> JSONResponse:
    """Lightweight health check endpoint for Render/Cloudflare uptime monitoring."""
    return JSONResponse({"status": "ok", "service": "venturelume"})


@router.get("/", response_class=HTMLResponse)
async def landing_page(
    request: Request,
    user: User | None = Depends(get_optional_user),
    settings: Settings = Depends(get_app_settings),
) -> HTMLResponse:
    """Render the Venturelume animated dark-first landing page."""
    return templates.TemplateResponse(
        request,
        "landing.html",
        base_template_context(request, settings, user),
    )


@router.post("/theme")
async def toggle_theme_cookie(
    request: Request,
    theme: str = Form("dark"),
    next_url: str = Form("/"),
    user: User | None = Depends(get_optional_user),
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_app_settings),
) -> RedirectResponse:
    """Persist dark/light theme preference for guests and signed-in users."""
    selected = "light" if theme == "light" else "dark"
    if user is not None:
        user.theme_preference = selected
        await db.commit()

    safe_next = next_url if next_url.startswith("/") and not next_url.startswith("//") else "/"
    resp = RedirectResponse(url=safe_next, status_code=status.HTTP_303_SEE_OTHER)
    resp.set_cookie(
        key="vl_theme",
        value=selected,
        httponly=False,
        samesite="lax",
        secure=settings.cookie_secure or settings.is_production,
        path="/",
        max_age=60 * 60 * 24 * 365,
    )
    return resp


@router.get("/guide", response_class=HTMLResponse)
async def onboarding_guide(
    request: Request,
    reopen: int = Query(default=0),
    email_status: str = Query(default=""),
    user: User = Depends(require_user),
    settings: Settings = Depends(get_app_settings),
) -> Response:
    """One-time guide with skip option and reopen-from-Profile support."""
    if user.has_seen_guide and not reopen:
        return RedirectResponse(url="/dashboard", status_code=status.HTTP_303_SEE_OTHER)
    return templates.TemplateResponse(
        request,
        "guide.html",
        base_template_context(
            request,
            settings,
            user,
            reopened=bool(reopen),
            email_status=email_status,
            email_delivery_info=get_email_delivery_status(settings),
        ),
    )


@router.post("/guide/complete")
async def complete_or_skip_guide(
    destination: str = Form("/dashboard"),
    user: User = Depends(require_user),
    db: AsyncSession = Depends(get_db),
) -> RedirectResponse:
    """Mark one-time guide as seen (skipped or completed) and proceed to dashboard or chat."""
    user.has_seen_guide = True
    await db.commit()
    target = "/chat" if destination == "/chat" else "/dashboard"
    return RedirectResponse(url=target, status_code=status.HTTP_303_SEE_OTHER)


@router.get("/profile", response_class=HTMLResponse)
async def profile_page(
    request: Request,
    notice: str = Query(default=""),
    error: str = Query(default=""),
    user: User = Depends(require_user),
    settings: Settings = Depends(get_app_settings),
) -> HTMLResponse:
    """Render user profile, theme toggle, guide reopen, session invalidation, and account export/delete."""
    return templates.TemplateResponse(
        request,
        "profile.html",
        base_template_context(
            request,
            settings,
            user,
            notice=notice,
            error=error,
            email_delivery_info=get_email_delivery_status(settings),
        ),
    )


@router.post("/profile/update")
async def update_profile(
    full_name: str = Form(...),
    theme_preference: str = Form("dark"),
    user: User = Depends(require_user),
    db: AsyncSession = Depends(get_db),
) -> RedirectResponse:
    """Update display name and theme preference."""
    clean_name = sanitize_plain_text(full_name, max_length=120)
    if clean_name:
        user.full_name = clean_name
    user.theme_preference = "light" if theme_preference == "light" else "dark"
    await db.commit()
    return RedirectResponse(
        url="/profile?notice=Profile+updated",
        status_code=status.HTTP_303_SEE_OTHER,
    )


@router.post("/profile/logout-all")
async def logout_all_devices(
    user: User = Depends(require_user),
    db: AsyncSession = Depends(get_db),
) -> RedirectResponse:
    """Invalidate all active sessions across devices."""
    await revoke_all_user_sessions(db, user.id)
    await db.commit()
    resp = RedirectResponse(url="/auth/signin?notice=Signed+out+of+all+devices", status_code=303)
    clear_session_cookie(resp)
    return resp


@router.get("/profile/export")
async def export_account(
    user: User = Depends(require_user),
    db: AsyncSession = Depends(get_db),
) -> Response:
    """Export all user-owned data as a downloadable JSON file."""
    data: dict[str, Any] = await export_user_account_data(db, user)
    content = json.dumps(data, indent=2)
    return Response(
        content=content,
        media_type="application/json",
        headers={
            "Content-Disposition": 'attachment; filename="venturelume-account-export.json"',
        },
    )


@router.post("/profile/delete")
async def delete_account(
    confirm_email: str = Form(...),
    user: User = Depends(require_user),
    db: AsyncSession = Depends(get_db),
) -> RedirectResponse:
    """Delete user account permanently after confirming exact email."""
    if confirm_email.strip().lower() != user.email.lower():
        return RedirectResponse(
            url="/profile?error=Please+type+your+exact+email+to+delete+your+account",
            status_code=status.HTTP_303_SEE_OTHER,
        )
    await delete_user_account(db, user.id)
    resp = RedirectResponse(url="/?notice=Account+deleted", status_code=status.HTTP_303_SEE_OTHER)
    clear_session_cookie(resp)
    return resp
