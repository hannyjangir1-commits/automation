"""Authentication routes: email/password, verification, reset, and Google OAuth PKCE."""

from fastapi import APIRouter, Depends, Form, Query, Request, status
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.db import get_db
from app.models import User
from app.routes.deps import (
    base_template_context,
    clear_session_cookie,
    enforce_rate_limit,
    get_app_settings,
    get_optional_user,
    set_session_cookie,
    templates,
)
from app.schemas import SigninInput, SignupInput
from app.security.middleware import SESSION_COOKIE_NAME
from app.security.tokens import (
    create_signed_token,
    generate_opaque_token,
    generate_pkce_pair,
    verify_signed_token,
)
from app.services.auth import (
    AuthError,
    authenticate_user,
    build_google_authorize_url,
    complete_google_oauth,
    consume_email_verification,
    register_user,
    request_password_reset,
    reset_password_with_token,
    revoke_session_by_token,
)
from app.services.seed import ensure_sample_project_for_user

router = APIRouter(prefix="/auth")

_OAUTH_COOKIE = "vl_oauth_tx"


@router.get("/signup", response_class=HTMLResponse)
async def signup_page(
    request: Request,
    user: User | None = Depends(get_optional_user),
    settings: Settings = Depends(get_app_settings),
) -> Response:
    if user is not None:
        return RedirectResponse(url="/dashboard", status_code=status.HTTP_303_SEE_OTHER)
    return templates.TemplateResponse(
        request,
        "auth/signup.html",
        base_template_context(request, settings, None, error="", form_name="", form_email=""),
    )


@router.post("/signup", response_class=HTMLResponse)
async def signup_submit(
    request: Request,
    full_name: str = Form(...),
    email: str = Form(...),
    password: str = Form(...),
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_app_settings),
) -> Response:
    await enforce_rate_limit(request, bucket="auth_signup", limit=10, window_seconds=300)
    try:
        validated = SignupInput(full_name=full_name, email=email, password=password)
    except ValidationError as exc:
        msg = "; ".join(err["msg"] for err in exc.errors())
        return templates.TemplateResponse(
            request,
            "auth/signup.html",
            base_template_context(
                request, settings, None, error=msg, form_name=full_name, form_email=email
            ),
            status_code=status.HTTP_400_BAD_REQUEST,
        )

    try:
        user, raw_session = await register_user(
            db,
            settings,
            full_name=validated.full_name,
            email=str(validated.email),
            password=validated.password,
            request=request,
        )
        await ensure_sample_project_for_user(db, user.id)
    except AuthError as exc:
        return templates.TemplateResponse(
            request,
            "auth/signup.html",
            base_template_context(
                request, settings, None, error=str(exc), form_name=full_name, form_email=email
            ),
            status_code=status.HTTP_400_BAD_REQUEST,
        )

    resp = RedirectResponse(url="/guide", status_code=status.HTTP_303_SEE_OTHER)
    set_session_cookie(resp, settings, raw_session)
    return resp


@router.get("/signin", response_class=HTMLResponse)
async def signin_page(
    request: Request,
    notice: str = Query(default=""),
    error: str = Query(default=""),
    user: User | None = Depends(get_optional_user),
    settings: Settings = Depends(get_app_settings),
) -> Response:
    if user is not None:
        return RedirectResponse(url="/dashboard", status_code=status.HTTP_303_SEE_OTHER)
    return templates.TemplateResponse(
        request,
        "auth/signin.html",
        base_template_context(request, settings, None, notice=notice, error=error, form_email=""),
    )


@router.post("/signin", response_class=HTMLResponse)
async def signin_submit(
    request: Request,
    email: str = Form(...),
    password: str = Form(...),
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_app_settings),
) -> Response:
    await enforce_rate_limit(request, bucket="auth_signin", limit=15, window_seconds=300)
    try:
        validated = SigninInput(email=email, password=password)
    except ValidationError:
        return templates.TemplateResponse(
            request,
            "auth/signin.html",
            base_template_context(
                request,
                settings,
                None,
                error="Please provide a valid email and password.",
                notice="",
                form_email=email,
            ),
            status_code=status.HTTP_400_BAD_REQUEST,
        )

    try:
        old_token = request.cookies.get(SESSION_COOKIE_NAME)
        user, raw_session = await authenticate_user(
            db,
            settings,
            email=str(validated.email),
            password=validated.password,
            old_session_token=old_token,
            request=request,
        )
    except AuthError as exc:
        return templates.TemplateResponse(
            request,
            "auth/signin.html",
            base_template_context(
                request,
                settings,
                None,
                error=str(exc),
                notice="",
                form_email=email,
            ),
            status_code=status.HTTP_401_UNAUTHORIZED,
        )

    next_dest = "/dashboard" if user.has_seen_guide else "/guide"
    resp = RedirectResponse(url=next_dest, status_code=status.HTTP_303_SEE_OTHER)
    set_session_cookie(resp, settings, raw_session)
    return resp


@router.post("/signout")
async def signout(
    request: Request,
    db: AsyncSession = Depends(get_db),
) -> RedirectResponse:
    raw_token = request.cookies.get(SESSION_COOKIE_NAME)
    if raw_token:
        await revoke_session_by_token(db, raw_token)
    resp = RedirectResponse(url="/", status_code=status.HTTP_303_SEE_OTHER)
    clear_session_cookie(resp)
    return resp


@router.get("/verify-email", response_class=HTMLResponse)
async def verify_email_route(
    request: Request,
    token: str = Query(default=""),
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_app_settings),
) -> HTMLResponse:
    if not token:
        return templates.TemplateResponse(
            request,
            "auth/verify_notice.html",
            base_template_context(
                request, settings, None, success=False, message="Verification token missing."
            ),
            status_code=status.HTTP_400_BAD_REQUEST,
        )
    try:
        await consume_email_verification(db, token)
        return templates.TemplateResponse(
            request,
            "auth/verify_notice.html",
            base_template_context(
                request,
                settings,
                None,
                success=True,
                message="Your email is verified! You can continue to your dashboard.",
            ),
        )
    except AuthError as exc:
        return templates.TemplateResponse(
            request,
            "auth/verify_notice.html",
            base_template_context(request, settings, None, success=False, message=str(exc)),
            status_code=status.HTTP_400_BAD_REQUEST,
        )


@router.get("/forgot-password", response_class=HTMLResponse)
async def forgot_password_page(
    request: Request,
    settings: Settings = Depends(get_app_settings),
) -> HTMLResponse:
    return templates.TemplateResponse(
        request,
        "auth/forgot_password.html",
        base_template_context(request, settings, None, sent=False),
    )


@router.post("/forgot-password", response_class=HTMLResponse)
async def forgot_password_submit(
    request: Request,
    email: str = Form(...),
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_app_settings),
) -> HTMLResponse:
    await enforce_rate_limit(request, bucket="auth_reset", limit=8, window_seconds=300)
    await request_password_reset(db, settings, email)
    return templates.TemplateResponse(
        request,
        "auth/forgot_password.html",
        base_template_context(request, settings, None, sent=True),
    )


@router.get("/reset-password", response_class=HTMLResponse)
async def reset_password_page(
    request: Request,
    token: str = Query(default=""),
    settings: Settings = Depends(get_app_settings),
) -> HTMLResponse:
    return templates.TemplateResponse(
        request,
        "auth/reset_password.html",
        base_template_context(request, settings, None, token=token, error=""),
    )


@router.post("/reset-password", response_class=HTMLResponse)
async def reset_password_submit(
    request: Request,
    token: str = Form(...),
    new_password: str = Form(...),
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_app_settings),
) -> Response:
    await enforce_rate_limit(request, bucket="auth_reset_confirm", limit=10, window_seconds=300)
    try:
        await reset_password_with_token(db, token, new_password)
    except AuthError as exc:
        return templates.TemplateResponse(
            request,
            "auth/reset_password.html",
            base_template_context(request, settings, None, token=token, error=str(exc)),
            status_code=status.HTTP_400_BAD_REQUEST,
        )
    return RedirectResponse(
        url="/auth/signin?notice=Password+updated.+Please+sign+in.",
        status_code=status.HTTP_303_SEE_OTHER,
    )


@router.get("/google/login")
async def google_login(
    settings: Settings = Depends(get_app_settings),
) -> RedirectResponse:
    """Start Google OAuth 2.0 flow with state, nonce, and PKCE S256."""
    if not settings.google_oauth_enabled:
        return RedirectResponse(
            url="/auth/signin?error=Google+OAuth+is+not+configured+in+environment",
            status_code=status.HTTP_303_SEE_OTHER,
        )
    state = generate_opaque_token(24)
    nonce = generate_opaque_token(24)
    verifier, challenge = generate_pkce_pair()

    tx_token = create_signed_token(
        settings.session_secret_key.get_secret_value(),
        {"state": state, "nonce": nonce, "verifier": verifier},
        salt="google-oauth-tx",
    )
    auth_url = build_google_authorize_url(
        settings,
        state=state,
        nonce=nonce,
        code_challenge=challenge,
    )
    resp = RedirectResponse(url=auth_url, status_code=status.HTTP_302_FOUND)
    resp.set_cookie(
        key=_OAUTH_COOKIE,
        value=tx_token,
        httponly=True,
        samesite="lax",
        secure=settings.cookie_secure or settings.is_production,
        path="/auth/google",
        max_age=600,
    )
    return resp


@router.get("/google/callback")
async def google_callback(
    request: Request,
    code: str = Query(default=""),
    state: str = Query(default=""),
    error: str = Query(default=""),
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_app_settings),
) -> RedirectResponse:
    """Verify Google OAuth state, nonce, and PKCE code_verifier, then create/rotate session."""
    if error or not code or not state:
        return RedirectResponse(
            url="/auth/signin?error=Google+sign-in+was+cancelled+or+failed",
            status_code=status.HTTP_303_SEE_OTHER,
        )

    tx_cookie = request.cookies.get(_OAUTH_COOKIE, "")
    tx_data = verify_signed_token(
        settings.session_secret_key.get_secret_value(),
        tx_cookie,
        salt="google-oauth-tx",
        max_age_seconds=600,
    )
    if not tx_data or tx_data.get("state") != state:
        return RedirectResponse(
            url="/auth/signin?error=Invalid+or+expired+OAuth+state",
            status_code=status.HTTP_303_SEE_OTHER,
        )

    try:
        old_token = request.cookies.get(SESSION_COOKIE_NAME)
        user, raw_session = await complete_google_oauth(
            db,
            settings,
            code=code,
            code_verifier=tx_data["verifier"],
            expected_nonce=tx_data["nonce"],
            old_session_token=old_token,
            request=request,
        )
        await ensure_sample_project_for_user(db, user.id)
    except AuthError as exc:
        return RedirectResponse(
            url=f"/auth/signin?error={str(exc).replace(' ', '+')}",
            status_code=status.HTTP_303_SEE_OTHER,
        )

    dest = "/dashboard" if user.has_seen_guide else "/guide"
    resp = RedirectResponse(url=dest, status_code=status.HTTP_303_SEE_OTHER)
    resp.delete_cookie(key=_OAUTH_COOKIE, path="/auth/google")
    set_session_cookie(resp, settings, raw_session)
    return resp
