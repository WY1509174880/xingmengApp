from __future__ import annotations

import logging
import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from redis.asyncio import Redis
from sqlalchemy import text

from app.config import get_settings
from app.db.base import get_engine, get_session_factory, init_db
from app.db.models import SystemConfig
from app.modules.admin.ops_router import admin_ops_router, public_ops_router
from app.modules.admin.router import public_app_router
from app.modules.admin.router import router as admin_router
from app.modules.auth.router import router as auth_router
from app.modules.cards.router import router as cards_router
from app.modules.media.router import router as media_router
from app.modules.social.router import router as social_router
from app.modules.stories.router import router as stories_router
from app.modules.story_v3.router import router as story_v3_router
from app.modules.theater.db import close_theater_db, ensure_theater_schema, init_theater_db
from app.modules.theater.router import router as theater_router
from app.modules.theater.studio_router import studio_router as theater_studio_router
from app.shared.arq_pool import close_arq_pool, init_arq_pool
from app.shared.errors import AppError
from app.shared.security import decode_access_token
from app.shared.storage import UPLOAD_ROOT

logger = logging.getLogger("xingmeng.api")

_MAINT_EXEMPT_PREFIXES = (
    "/health",
    "/ready",
    "/docs",
    "/openapi.json",
    "/uploads/",
    "/api/v1/media/oss/",
    "/api/v1/app/check-update",
    "/api/v1/auth/login",
    "/api/v1/auth/refresh",
    "/api/admin/v1/",
)


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    settings = get_settings()
    if settings.app_env == "production" and (
        "change-in-prod" in settings.jwt_secret or "dev-encryption" in settings.encryption_key
    ):
        raise RuntimeError("Production environment must configure non-default JWT_SECRET and ENCRYPTION_KEY")
    init_db()
    init_theater_db()
    await ensure_theater_schema()
    await init_arq_pool()
    yield
    await close_arq_pool()
    await close_theater_db()


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(
        title="Xingmeng Web Unified Backend",
        version="1.0.0",
        lifespan=lifespan,
    )

    UPLOAD_ROOT.mkdir(parents=True, exist_ok=True)
    app.mount("/uploads", StaticFiles(directory=str(UPLOAD_ROOT)), name="uploads")

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list + [settings.sandbox_origin],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.middleware("http")
    async def request_id_and_maintenance_middleware(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        req_id = request.headers.get("X-Request-Id") or f"req_{uuid.uuid4().hex[:12]}"
        request.state.request_id = req_id
        t0 = time.monotonic()
        request.state.received_at = t0

        # Global maintenance mode gate for non-exempt routes (with 3s in-process TTL cache)
        path = request.url.path
        if request.method != "OPTIONS" and not path.startswith(_MAINT_EXEMPT_PREFIXES):
            val: dict[str, object] = {}
            now_m = time.monotonic()
            cached = getattr(app.state, "_maint_cache", None)
            if cached and (now_m - cached[0]) < 3.0:
                val = cached[1]
            else:
                try:
                    factory = get_session_factory()
                    async with factory() as db:
                        cfg = await db.get(SystemConfig, "maintenance_mode")
                        val = (cfg.value_json if cfg else None) or {}
                        app.state._maint_cache = (now_m, val)
                except Exception:
                    val = {}

            if val.get("enabled"):
                bypass = False
                if val.get("allow_admin_bypass", True):
                    auth_hdr = request.headers.get("Authorization", "")
                    if auth_hdr.startswith("Bearer "):
                        try:
                            claims = decode_access_token(auth_hdr[7:].strip())
                            if claims.get("role") in {"operator", "super_admin", "moderator"}:
                                bypass = True
                        except Exception:
                            pass
                if not bypass:
                    return JSONResponse(
                        status_code=503,
                        headers={"X-Request-Id": req_id},
                        content={
                            "error": {
                                "code": "MAINTENANCE_MODE",
                                "message": str(val.get("message") or "系统维护中，请稍后再试"),
                                "request_id": req_id,
                                "details": {
                                    "title": val.get("title", "系统维护中"),
                                    "eta": val.get("eta", ""),
                                },
                            }
                        },
                    )

        response = await call_next(request)
        response.headers["X-Request-Id"] = req_id
        elapsed_ms = int((time.monotonic() - t0) * 1000)
        logger.info("%s %s -> %s (%dms) [%s]", request.method, path, response.status_code, elapsed_ms, req_id)
        return response

    @app.exception_handler(AppError)
    async def handle_app_error(request: Request, exc: AppError) -> JSONResponse:
        req_id = getattr(request.state, "request_id", f"req_{uuid.uuid4().hex[:12]}")
        return JSONResponse(
            status_code=exc.status_code,
            headers={"X-Request-Id": req_id},
            content={
                "error": {
                    "code": exc.code,
                    "message": exc.message,
                    "request_id": req_id,
                    "details": exc.details,
                }
            },
        )

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok", "service": "xingmeng-web-backend"}

    @app.get("/ready")
    async def ready() -> dict[str, object]:
        db_ok = False
        redis_ok = False
        try:
            async with get_engine().connect() as conn:
                await conn.execute(text("SELECT 1"))
            db_ok = True
        except Exception:
            db_ok = False
        try:
            r = Redis.from_url(settings.redis_url, socket_connect_timeout=2, socket_timeout=2)
            try:
                redis_ok = bool(await r.ping())
            finally:
                await r.aclose()
        except Exception:
            redis_ok = False
        status = "ready" if (db_ok and redis_ok) else "degraded"
        return {"status": status, "postgres": db_ok, "redis": redis_ok}

    app.include_router(auth_router)
    app.include_router(cards_router)
    app.include_router(stories_router)
    app.include_router(theater_router)
    app.include_router(theater_studio_router)
    app.include_router(story_v3_router)
    app.include_router(media_router)
    app.include_router(social_router)
    app.include_router(public_app_router)
    app.include_router(public_ops_router)
    app.include_router(admin_router)
    app.include_router(admin_ops_router)
    return app


app = create_app()
