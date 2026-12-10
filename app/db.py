"""Async SQLAlchemy 2 engine, session factory, and database helpers."""

from collections.abc import AsyncGenerator

from sqlalchemy import event
from sqlalchemy.engine import Engine
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase

from app.config import get_settings


class Base(DeclarativeBase):
    """Declarative base for all Venturelume ORM models."""


def _is_sqlite(url: str) -> bool:
    return url.startswith("sqlite")


def create_engine_from_url(database_url: str) -> AsyncEngine:
    """Create an async SQLAlchemy engine configured for SQLite or PostgreSQL."""
    kwargs: dict[str, object] = {
        "echo": False,
        "pool_pre_ping": True,
    }
    if not _is_sqlite(database_url):
        kwargs["pool_size"] = 5
        kwargs["max_overflow"] = 10
        # Supabase's transaction pooler can reuse a connection with a different
        # asyncpg session. Disable asyncpg's named statement cache so restarts
        # and pooled connections never collide on prepared statement names.
        kwargs["connect_args"] = {
            "statement_cache_size": 0,
            "prepared_statement_cache_size": 0,
        }
    engine = create_async_engine(database_url, **kwargs)
    return engine


@event.listens_for(Engine, "connect")
def _enable_sqlite_foreign_keys(dbapi_connection: object, _record: object) -> None:
    """Ensure SQLite enforces ON DELETE CASCADE and foreign keys."""
    cursor_fn = getattr(dbapi_connection, "cursor", None)
    if cursor_fn is None:
        return
    module_name = type(dbapi_connection).__module__
    if "sqlite" in module_name:
        cursor = dbapi_connection.cursor()  # type: ignore[attr-defined]
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()


_settings = get_settings()
engine: AsyncEngine = create_engine_from_url(_settings.database_url)
async_session_factory: async_sessionmaker[AsyncSession] = async_sessionmaker(
    bind=engine,
    class_=AsyncSession,
    expire_on_commit=False,
)


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    """FastAPI dependency yielding an async database session."""
    async with async_session_factory() as session:
        yield session
