"""Landing page, onboarding guide, profile settings, and health endpoints."""

import json
from typing import Any

from fastapi import APIRouter, Depends, Form, Query, Request, status
from fastapi.responses import (
    HTMLResponse,
    JSONResponse,
    PlainTextResponse,
    RedirectResponse,
    Response,
)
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
from app.services.projects import load_shell_navigation

router = APIRouter()


@router.get("/healthz")
async def healthz() -> JSONResponse:
    """Lightweight health check endpoint for Render/Cloudflare uptime monitoring."""
    return JSONResponse({"status": "ok", "service": "venturelume"})


@router.get("/favicon.ico", include_in_schema=False)
async def favicon_redirect() -> RedirectResponse:
    """Serve the Venturelume SVG favicon cleanly."""
    return RedirectResponse(url="/static/favicon.svg", status_code=status.HTTP_302_FOUND)


@router.get("/robots.txt", response_class=PlainTextResponse, include_in_schema=False)
async def robots_txt(settings: Settings = Depends(get_app_settings)) -> PlainTextResponse:
    """Restrict search indexing to public landing and legal pages."""
    return PlainTextResponse(
        "User-agent: *\n"
        "Allow: /\n"
        "Disallow: /auth/\n"
        "Disallow: /dashboard\n"
        "Disallow: /chat\n"
        "Disallow: /projects\n"
        "Disallow: /templates\n"
        "Disallow: /profile\n"
        "Disallow: /guide\n"
        f"Sitemap: {settings.app_base_url.rstrip('/')}/sitemap.xml\n"
    )


@router.get("/sitemap.xml", include_in_schema=False)
async def sitemap_xml(settings: Settings = Depends(get_app_settings)) -> Response:
    """Serve XML sitemap containing public indexable URLs only."""
    base = settings.app_base_url.rstrip("/")
    urls = [f"{base}/", f"{base}/privacy", f"{base}/terms", f"{base}/contact"]
    body = "".join(f"<url><loc>{u}</loc></url>" for u in urls)
    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
        f"{body}</urlset>"
    )
    return Response(content=xml, media_type="application/xml")


@router.get("/privacy", response_class=HTMLResponse)
async def privacy_page(
    request: Request,
    user: User | None = Depends(get_optional_user),
    settings: Settings = Depends(get_app_settings),
) -> HTMLResponse:
    """Render public privacy overview page."""
    return templates.TemplateResponse(
        request,
        "legal/privacy.html",
        base_template_context(request, settings, user),
    )


@router.get("/terms", response_class=HTMLResponse)
async def terms_page(
    request: Request,
    user: User | None = Depends(get_optional_user),
    settings: Settings = Depends(get_app_settings),
) -> HTMLResponse:
    """Render public terms of use page."""
    return templates.TemplateResponse(
        request,
        "legal/terms.html",
        base_template_context(request, settings, user),
    )


@router.get("/contact", response_class=HTMLResponse)
async def contact_page(
    request: Request,
    user: User | None = Depends(get_optional_user),
    settings: Settings = Depends(get_app_settings),
) -> HTMLResponse:
    """Render public contact and feedback page."""
    return templates.TemplateResponse(
        request,
        "legal/contact.html",
        base_template_context(request, settings, user),
    )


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
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_app_settings),
) -> Response:
    """One-time guide with skip option and reopen-from-Settings/Guide support."""
    if user.has_seen_guide and not reopen:
        return RedirectResponse(url="/dashboard", status_code=status.HTTP_303_SEE_OTHER)
    shell_nav = await load_shell_navigation(db, user.id)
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
            shell_nav=shell_nav,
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
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_app_settings),
) -> HTMLResponse:
    """Render user profile, theme toggle, guide reopen, session invalidation, and account export/delete."""
    shell_nav = await load_shell_navigation(db, user.id)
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
            shell_nav=shell_nav,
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
    resp = RedirectResponse(url="/auth/signin?notice=signed_out_all", status_code=303)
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
