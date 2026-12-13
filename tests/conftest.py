"""Pytest fixtures for Venturelume."""

import re
from collections.abc import AsyncGenerator
from pathlib import Path

import pytest
import pytest_asyncio
from app.config import Settings
from app.db import Base, get_db
from app.main import create_app
from app.security.rate_limit import rate_limiter
from app.services.ai import ai_quota_guard
from app.services.email import get_console_outbox
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

_CSRF_META_RE = re.compile(r'<meta name="csrf-token" content="([^"]+)"')


def extract_csrf(html_text: str) -> str:
    """Extract CSRF token from rendered HTML meta tag."""
    match = _CSRF_META_RE.search(html_text)
    assert match is not None, "CSRF meta tag not found in HTML response"
    return match.group(1)


@pytest.fixture
def test_settings(tmp_path: Path) -> Settings:
    db_file = tmp_path / "test_venturelume.db"
    return Settings(
        app_env="test",
        app_base_url="http://testserver",
        database_url=f"sqlite+aiosqlite:///{db_file}",
        session_secret_key="test-session-secret-key-32-bytes-minimum",  # type: ignore[arg-type]
        csrf_secret_key="test-csrf-secret-key-32-bytes-minimum",  # type: ignore[arg-type]
        cookie_secure=False,
        allowed_origins="http://testserver",
        gemini_api_key="",  # type: ignore[arg-type]
        google_oauth_client_id="test-google-client-id",
        google_oauth_client_secret="test-google-secret",  # type: ignore[arg-type]
        google_oauth_redirect_uri="http://testserver/auth/google/callback",
        email_provider="console",
    )


@pytest_asyncio.fixture
async def db_session(test_settings: Settings) -> AsyncGenerator[AsyncSession, None]:
    engine = create_async_engine(test_settings.database_url, echo=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    session_factory = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
    async with session_factory() as session:
        yield session

    await engine.dispose()


@pytest_asyncio.fixture
async def app_instance(
    test_settings: Settings,
    db_session: AsyncSession,
) -> AsyncGenerator[FastAPI, None]:
    await rate_limiter.reset()
    await ai_quota_guard.reset()
    get_console_outbox().clear()
    application = create_app(custom_settings=test_settings)

    async def _override_db() -> AsyncGenerator[AsyncSession, None]:
        yield db_session

    from app.routes.deps import get_app_settings

    application.dependency_overrides[get_db] = _override_db
    application.dependency_overrides[get_app_settings] = lambda: test_settings
    yield application


@pytest_asyncio.fixture
async def client(app_instance: FastAPI) -> AsyncGenerator[AsyncClient, None]:
    transport = ASGITransport(app=app_instance)
    async with AsyncClient(transport=transport, base_url="http://testserver") as ac:
        yield ac


async def signup_and_login_client(
    client: AsyncClient,
    *,
    name: str = "Ada Lovelace",
    email: str = "ada@student.edu",
    password: str = "StrongPass1!",
) -> None:
    """Helper to sign up a verified-flow user in tests."""
    page = await client.get("/auth/signup")
    csrf = extract_csrf(page.text)
    resp = await client.post(
        "/auth/signup",
        data={
            "csrf_token": csrf,
            "full_name": name,
            "email": email,
            "password": password,
        },
        follow_redirects=False,
    )
    assert resp.status_code == 303
