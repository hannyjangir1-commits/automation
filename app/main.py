"""FastAPI application factory for Venturelume."""

import logging
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.config import Settings, get_settings
from app.db import Base, engine
from app.routes import auth, chat, dashboard, pages, projects
from app.routes.deps import _RedirectToSignin, base_template_context, templates
from app.security.middleware import (
    CSRFMiddleware,
    RequestSizeLimitMiddleware,
    SecretRedactingFilter,
    SecurityHeadersMiddleware,
)


def _configure_logging() -> None:
    root_logger = logging.getLogger()
    if not any(isinstance(f, SecretRedactingFilter) for f in root_logger.filters):
        root_logger.addFilter(SecretRedactingFilter())


@asynccontextmanager
async def _lifespan(_app: FastAPI) -> AsyncGenerator[None, None]:
    settings = get_settings()
    if settings.app_env in {"development", "test"}:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
    yield


def create_app(custom_settings: Settings | None = None) -> FastAPI:
    """Create and configure the Venturelume FastAPI ASGI application."""
    _configure_logging()
    settings = custom_settings or get_settings()

    app = FastAPI(
        title=settings.app_name,
        description="Light the path from idea to startup.",
        docs_url="/docs" if settings.app_env == "development" else None,
        openapi_url="/openapi.json" if settings.app_env == "development" else None,
        redoc_url=None,
        lifespan=_lifespan,
    )

    # Restrictive CORS (explicit origins only)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST"],
        allow_headers=["Content-Type", "X-CSRF-Token", "HX-Request"],
    )
    app.add_middleware(CSRFMiddleware, settings=settings)
    app.add_middleware(SecurityHeadersMiddleware, settings=settings)
    app.add_middleware(RequestSizeLimitMiddleware, max_bytes=settings.max_request_bytes)

    static_dir = Path(__file__).resolve().parent / "static"
    app.mount("/static", StaticFiles(directory=str(static_dir)), name="static")

    @app.exception_handler(_RedirectToSignin)
    async def _handle_signin_redirect(
        _request: Request,
        _exc: _RedirectToSignin,
    ) -> RedirectResponse:
        return RedirectResponse(url="/auth/signin", status_code=status.HTTP_303_SEE_OTHER)

    @app.exception_handler(StarletteHTTPException)
    async def _handle_http_exception(
        request: Request,
        exc: StarletteHTTPException,
    ) -> RedirectResponse | JSONResponse | object:
        if exc.status_code == status.HTTP_404_NOT_FOUND:
            accept = request.headers.get("accept", "").lower()
            is_json_route = request.url.path.endswith(("/draft", "/chat")) or (
                "application/json" in accept and "text/html" not in accept
            )
            if not is_json_route and request.method.upper() in {"GET", "HEAD"}:
                user = getattr(request.state, "user", None)
                return templates.TemplateResponse(
                    request,
                    "errors/404.html",
                    base_template_context(request, settings, user),
                    status_code=status.HTTP_404_NOT_FOUND,
                )
        return JSONResponse({"detail": exc.detail}, status_code=exc.status_code)

    app.include_router(pages.router)
    app.include_router(auth.router)
    app.include_router(dashboard.router)
    app.include_router(chat.router)
    app.include_router(projects.router)

    return app


app = create_app()
