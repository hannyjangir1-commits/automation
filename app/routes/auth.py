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
    is_password_reset_token_valid,
    register_user,
    request_password_reset,
    reset_password_with_token,
    revoke_session_by_token,
)
from app.services.email import get_email_delivery_status
from app.services.seed import ensure_sample_project_for_user

router = APIRouter(prefix="/auth")

_OAUTH_COOKIE = "vl_oauth_tx"

_SIGNIN_ERROR_CODES: dict[str, str] = {
    "oauth_unconfigured": "That sign-in method is not available right now.",
    "oauth_cancelled": "Sign-in was cancelled or could not be completed.",
    "oauth_state": "Your sign-in state expired or was invalid. Please try again.",
    "oauth_failed": "Unable to complete sign-in. Please use your email and password.",
    "session_expired": "Your session expired. Please sign in again.",
}

_SIGNIN_NOTICE_CODES: dict[str, str] = {
    "password_updated": "Password updated. Please sign in.",  # nosec B105
    "signed_out_all": "Signed out of all devices.",
}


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


def _guest_selected_theme(request: Request) -> str:
    cookie_theme = request.cookies.get("vl_theme", "")
    return cookie_theme if cookie_theme in {"light", "dark"} else "light"


def _sync_theme_cookie(response: RedirectResponse, settings: Settings, theme: str) -> None:
    response.set_cookie(
        key="vl_theme",
        value=theme if theme in {"light", "dark"} else "light",
        httponly=False,
        samesite="lax",
        secure=settings.cookie_secure or settings.is_production,
        path="/",
        max_age=60 * 60 * 24 * 365,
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

    delivery_info: dict[str, object] = {}
    try:
        initial_theme = _guest_selected_theme(request)
        user, raw_session = await register_user(
            db,
            settings,
            full_name=validated.full_name,
            email=str(validated.email),
            password=validated.password,
            initial_theme=initial_theme,
            request=request,
            delivery_result_out=delivery_info,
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

    if not delivery_info.get("delivered"):
        email_info = get_email_delivery_status(settings)
        guide_url = (
            "/guide"
            if (not email_info["live_delivery"] and email_info["provider"] != "console")
            else "/guide?email_status=failed"
        )
    elif delivery_info.get("provider") == "console":
        guide_url = "/guide?email_status=console"
    else:
        guide_url = "/guide?email_status=sent"

    resp = RedirectResponse(url=guide_url, status_code=status.HTTP_303_SEE_OTHER)
    set_session_cookie(resp, settings, raw_session)
    _sync_theme_cookie(resp, settings, user.theme_preference)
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
    safe_error = _SIGNIN_ERROR_CODES.get(error.strip(), "")
    safe_notice = _SIGNIN_NOTICE_CODES.get(notice.strip(), "")
    return templates.TemplateResponse(
        request,
        "auth/signin.html",
        base_template_context(
            request, settings, None, notice=safe_notice, error=safe_error, form_email=""
        ),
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
    _sync_theme_cookie(resp, settings, user.theme_preference)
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
    pending: int = Query(default=0),
    user: User | None = Depends(get_optional_user),
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_app_settings),
) -> HTMLResponse:
    if pending and not token:
        email_status = get_email_delivery_status(settings)
        if email_status["provider"] == "console":
            pending_msg = (
                "Local preview mode is active: your 24-hour verification link was stored in the local "
                "server outbox rather than sent to an external email inbox."
            )
            pending_heading = "Verification link recorded (local preview)"
        elif not email_status["live_delivery"]:
            pending_msg = (
                "Email delivery is currently unavailable on this server, so the verification email could "
                "not be sent to your inbox."
            )
            pending_heading = "Verification email not delivered"
        else:
            pending_msg = "Check your inbox for your 24-hour verification link."
            pending_heading = "Check your inbox."
        return templates.TemplateResponse(
            request,
            "auth/verify_notice.html",
            base_template_context(
                request,
                settings,
                user,
                state="pending",
                success=False,
                pending_heading=pending_heading,
                pending_unavailable=(not email_status["live_delivery"] and email_status["provider"] != "console"),
                message=pending_msg,
            ),
        )
    if not token:
        return templates.TemplateResponse(
            request,
            "auth/verify_notice.html",
            base_template_context(
                request,
                settings,
                user,
                state="invalid",
                success=False,
                message="Verification token missing.",
            ),
            status_code=status.HTTP_400_BAD_REQUEST,
        )
    await enforce_rate_limit(request, bucket="auth_verify", limit=15, window_seconds=300)
    try:
        verified_user = await consume_email_verification(db, token)
        active_user = user or verified_user
        next_href = (
            ("/guide" if not active_user.has_seen_guide else "/dashboard")
            if user is not None
            else "/auth/signin"
        )
        next_label = "Continue to workspace" if user is not None else "Sign in to continue"
        return templates.TemplateResponse(
            request,
            "auth/verify_notice.html",
            base_template_context(
                request,
                settings,
                user,
                state="verified",
                success=True,
                next_href=next_href,
                next_label=next_label,
                message="Your email is verified! You can continue to your Venturelume workspace.",
            ),
        )
    except AuthError as exc:
        return templates.TemplateResponse(
            request,
            "auth/verify_notice.html",
            base_template_context(
                request,
                settings,
                user,
                state="invalid",
                success=False,
                message=str(exc),
            ),
            status_code=status.HTTP_400_BAD_REQUEST,
        )


@router.get("/forgot-password", response_class=HTMLResponse)
async def forgot_password_page(
    request: Request,
    settings: Settings = Depends(get_app_settings),
) -> HTMLResponse:
    email_status = get_email_delivery_status(settings)
    can_deliver = bool(email_status["live_delivery"] or email_status["provider"] == "console")
    return templates.TemplateResponse(
        request,
        "auth/forgot_password.html",
        base_template_context(
            request,
            settings,
            None,
            sent=False,
            delivery_state="" if can_deliver else "unavailable",
        ),
    )


@router.post("/forgot-password", response_class=HTMLResponse)
async def forgot_password_submit(
    request: Request,
    email: str = Form(""),
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_app_settings),
) -> HTMLResponse:
    await enforce_rate_limit(request, bucket="auth_reset", limit=8, window_seconds=300)
    if not email.strip():
        email_status = get_email_delivery_status(settings)
        can_deliver = bool(email_status["live_delivery"] or email_status["provider"] == "console")
        return templates.TemplateResponse(
            request,
            "auth/forgot_password.html",
            base_template_context(
                request,
                settings,
                None,
                sent=False,
                delivery_state="" if can_deliver else "unavailable",
            ),
        )
    delivery_state = await request_password_reset(db, settings, email)
    return templates.TemplateResponse(
        request,
        "auth/forgot_password.html",
        base_template_context(
            request,
            settings,
            None,
            sent=delivery_state in {"sent", "console"},
            delivery_state=delivery_state,
        ),
    )


@router.get("/reset-password", response_class=HTMLResponse)
async def reset_password_page(
    request: Request,
    token: str = Query(default=""),
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_app_settings),
) -> HTMLResponse:
    token_valid = await is_password_reset_token_valid(db, token)
    if not token_valid:
        return templates.TemplateResponse(
            request,
            "auth/reset_password.html",
            base_template_context(
                request,
                settings,
                None,
                token="",
                token_valid=False,
                error="This password reset link is invalid or has expired.",
            ),
            status_code=status.HTTP_400_BAD_REQUEST,
        )
    return templates.TemplateResponse(
        request,
        "auth/reset_password.html",
        base_template_context(
            request, settings, None, token=token, token_valid=True, error=""
        ),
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
        token_still_valid = await is_password_reset_token_valid(db, token)
        return templates.TemplateResponse(
            request,
            "auth/reset_password.html",
            base_template_context(
                request,
                settings,
                None,
                token=token if token_still_valid else "",
                token_valid=token_still_valid,
                error=str(exc),
            ),
            status_code=status.HTTP_400_BAD_REQUEST,
        )
    return RedirectResponse(
        url="/auth/signin?notice=password_updated",
        status_code=status.HTTP_303_SEE_OTHER,
    )


@router.get("/google/login")
async def google_login(
    settings: Settings = Depends(get_app_settings),
) -> RedirectResponse:
    """Start Google OAuth 2.0 flow with state, nonce, and PKCE S256."""
    if not settings.google_oauth_enabled:
        return RedirectResponse(
            url="/auth/signin?error=oauth_unconfigured",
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
            url="/auth/signin?error=oauth_cancelled",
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
            url="/auth/signin?error=oauth_state",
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
            initial_theme=_guest_selected_theme(request),
            request=request,
        )
        await ensure_sample_project_for_user(db, user.id)
    except AuthError:
        return RedirectResponse(
            url="/auth/signin?error=oauth_failed",
            status_code=status.HTTP_303_SEE_OTHER,
        )

    dest = "/dashboard" if user.has_seen_guide else "/guide"
    resp = RedirectResponse(url=dest, status_code=status.HTTP_303_SEE_OTHER)
    resp.delete_cookie(key=_OAUTH_COOKIE, path="/auth/google")
    set_session_cookie(resp, settings, raw_session)
    _sync_theme_cookie(resp, settings, user.theme_preference)
    return resp
