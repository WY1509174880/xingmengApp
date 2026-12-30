"""Dedicated, physically isolated database engine for Xingmeng Theater V3.

Uses `settings.theater_database_url` (default: PostgreSQL database `xingmeng_theater_v3`)
so Theater V3 tables never share or touch the main `xingmeng_web` database.
"""

from __future__ import annotations

from collections.abc import AsyncGenerator

from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase

from app.config import get_settings


class TheaterBase(DeclarativeBase):
    pass


_theater_engine: AsyncEngine | None = None
_theater_session_factory: async_sessionmaker[AsyncSession] | None = None


def init_theater_db(database_url: str | None = None) -> tuple[AsyncEngine, async_sessionmaker[AsyncSession]]:
    global _theater_engine, _theater_session_factory
    url = database_url or get_settings().theater_database_url
    kwargs: dict[str, object] = {"echo": False, "future": True}
    if url.startswith("postgresql"):
        kwargs["pool_pre_ping"] = True
        kwargs["pool_size"] = 8
        kwargs["max_overflow"] = 16
    _theater_engine = create_async_engine(url, **kwargs)
    _theater_session_factory = async_sessionmaker(_theater_engine, class_=AsyncSession, expire_on_commit=False)
    return _theater_engine, _theater_session_factory


def get_theater_engine() -> AsyncEngine:
    if _theater_engine is None:
        init_theater_db()
    assert _theater_engine is not None
    return _theater_engine


def get_theater_session_factory() -> async_sessionmaker[AsyncSession]:
    if _theater_session_factory is None:
        init_theater_db()
    assert _theater_session_factory is not None
    return _theater_session_factory


async def ensure_theater_schema(engine: AsyncEngine | None = None) -> None:
    """Idempotently create all Theater V3 & Story Core V3 tables in the isolated `xingmeng_theater_v3` database."""
    from app.modules.theater import models as _models  # noqa: F401
    from app.modules.theater import studio_models as _studio_models  # noqa: F401
    from app.modules.story_v3 import models as _story_v3_models  # noqa: F401

    eng = engine or get_theater_engine()
    async with eng.begin() as conn:
        await conn.run_sync(TheaterBase.metadata.create_all)


async def close_theater_db() -> None:
    global _theater_engine, _theater_session_factory
    if _theater_engine is not None:
        await _theater_engine.dispose()
        _theater_engine = None
        _theater_session_factory = None


async def get_theater_db() -> AsyncGenerator[AsyncSession, None]:
    factory = get_theater_session_factory()
    async with factory() as session:
        yield session
