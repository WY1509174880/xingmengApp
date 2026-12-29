"""Real ARQ Redis pool manager with graceful fallback when Redis is unreachable in tests."""
from __future__ import annotations

from typing import Any

from arq import create_pool
from arq.connections import ArqRedis, RedisSettings

from app.config import get_settings

_ARQ_POOL: ArqRedis | None = None


async def init_arq_pool() -> ArqRedis | None:
    global _ARQ_POOL
    if _ARQ_POOL is not None:
        return _ARQ_POOL
    try:
        settings = get_settings()
        _ARQ_POOL = await create_pool(RedisSettings.from_dsn(settings.redis_url))
    except Exception:
        _ARQ_POOL = None
    return _ARQ_POOL


async def close_arq_pool() -> None:
    global _ARQ_POOL
    if _ARQ_POOL is not None:
        await _ARQ_POOL.aclose()
        _ARQ_POOL = None


async def enqueue_arq_job(func_name: str, **kwargs: Any) -> bool:
    """Enqueue a background task into ARQ Redis; returns True if enqueued."""
    pool = _ARQ_POOL
    if pool is None:
        pool = await init_arq_pool()
    if pool is None:
        return False
    try:
        await pool.enqueue_job(func_name, **kwargs)
        return True
    except Exception:
        return False
