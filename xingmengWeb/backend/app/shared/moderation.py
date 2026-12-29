"""Content moderation (sensitive words), Redis/in-memory rate limiter, chat lock & DNS-checked SSRF guard."""
from __future__ import annotations

import asyncio
import ipaddress
import re
import socket
import time
from collections import defaultdict, deque
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from urllib.parse import urlparse

from redis.asyncio import Redis
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db.models import SensitiveWord
from app.shared.errors import AppError

_RATE_BUCKETS: dict[str, deque[float]] = defaultdict(deque)
_USER_CHAT_LOCKS: dict[str, asyncio.Lock] = {}
_REDIS_CLIENT: Redis | None = None


def _get_redis() -> Redis | None:
    global _REDIS_CLIENT
    if _REDIS_CLIENT is None:
        try:
            _REDIS_CLIENT = Redis.from_url(
                get_settings().redis_url, socket_connect_timeout=0.5, socket_timeout=0.5
            )
        except Exception:
            _REDIS_CLIENT = None
    return _REDIS_CLIENT


async def check_rate_limit(key: str, *, max_hits: int, window_sec: int = 60) -> None:
    """Enforce sliding-window rate limit via Redis with in-memory fallback; raises HTTP 429."""
    r = _get_redis()
    if r is not None:
        try:
            rk = f"xm:rl:{key}"
            now_ms = int(time.time() * 1000)
            cutoff = now_ms - window_sec * 1000
            pipe = r.pipeline()
            pipe.zremrangebyscore(rk, 0, cutoff)
            pipe.zcard(rk)
            pipe.zadd(rk, {f"{now_ms}:{time.monotonic_ns()}": now_ms})
            pipe.expire(rk, window_sec + 5)
            res = await pipe.execute()
            count = int(res[1] or 0)
            if count >= max_hits:
                raise AppError("RATE_LIMITED", "请求过于频繁，请稍后再试", 429)
            return
        except AppError:
            raise
        except Exception:
            pass

    now = time.monotonic()
    q = _RATE_BUCKETS[key]
    cutoff_m = now - window_sec
    while q and q[0] < cutoff_m:
        q.popleft()
    if len(q) >= max_hits:
        raise AppError("RATE_LIMITED", "请求过于频繁，请稍后再试", 429)
    q.append(now)


def reset_rate_limits() -> None:
    _RATE_BUCKETS.clear()


@asynccontextmanager
async def acquire_user_chat_lock(user_id: str) -> AsyncIterator[None]:
    """Single-user concurrent chat guard to prevent parallel negative-balance drainage."""
    lock = _USER_CHAT_LOCKS.setdefault(user_id, asyncio.Lock())
    if lock.locked():
        raise AppError("CHAT_IN_PROGRESS", "上一轮回复仍在生成中，请稍候", 429)
    async with lock:
        yield


async def check_text_safety(db: AsyncSession, text: str, *, field_name: str = "内容") -> str:
    """Check text against enabled sensitive_words (case-insensitive block or mask)."""
    if not text:
        return text
    words = (
        await db.scalars(select(SensitiveWord).where(SensitiveWord.is_enabled.is_(True)))
    ).all()
    if not words:
        return text
    cleaned = text
    lower_text = text.lower()
    for sw in words:
        w = sw.word.strip()
        if not w:
            continue
        if w.lower() in lower_text:
            if sw.level == "block":
                raise AppError("CONTENT_BLOCKED", f"{field_name}包含违规敏感词，请修改后重试", 400)
            if sw.level == "mask":
                cleaned = re.sub(re.escape(w), "***", cleaned, flags=re.IGNORECASE)
    return cleaned


def _is_forbidden_ip(ip_str: str) -> bool:
    ip = ipaddress.ip_address(ip_str)
    return bool(
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_reserved
        or ip.is_multicast
        or ip.is_unspecified
    )


def validate_public_http_url(url: str, *, allow_localhost: bool = False) -> str:
    """SSRF guard for user-supplied BYOK base URLs (literal IP + DNS resolution check)."""
    parsed = urlparse(url.strip())
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise AppError("VALIDATION_ERROR", "请输入有效的 HTTP/HTTPS 地址", 400)
    host = parsed.hostname.lower()
    if not allow_localhost and (
        host in {"localhost", "127.0.0.1", "0.0.0.0", "::1"} or host.endswith(".local") or host.endswith(".internal")
    ):
        raise AppError("VALIDATION_ERROR", "BYOK 地址不允许指向本地回环或内网地址", 400)
    try:
        if not allow_localhost and _is_forbidden_ip(host):
            raise AppError("VALIDATION_ERROR", "BYOK 地址不允许指向内网或保留 IP", 400)
    except ValueError:
        # Hostname -> verify resolved IPs via DNS
        if not allow_localhost:
            try:
                infos = socket.getaddrinfo(host, parsed.port or (443 if parsed.scheme == "https" else 80))
                for info in infos:
                    resolved_ip = str(info[4][0])
                    if _is_forbidden_ip(resolved_ip):
                        raise AppError("VALIDATION_ERROR", "BYOK 域名解析到了内网或保留 IP，已拦截", 400)
            except AppError:
                raise
            except socket.gaierror:
                # Allow offline dev/test domains that don't resolve locally, while blocking known private patterns
                if any(tok in host for tok in ("127.0.0.1", "169.254.", "10.0.", "192.168.", "localhost")):
                    raise AppError("VALIDATION_ERROR", "BYOK 域名包含内网地址特征，已拦截", 400) from None
    return url.strip().rstrip("/")
