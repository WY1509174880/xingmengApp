from __future__ import annotations

import hashlib
import time
import uuid
from decimal import Decimal
from typing import Any

import httpx
from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import delete, desc, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.base import get_db, utcnow
from app.db.models import (
    AdminAuditLog,
    AppRelease,
    Card,
    ImageJob,
    ImageProvider,
    ImageWorkflow,
    LlmModel,
    LlmProvider,
    MemoryFact,
    MemoryThread,
    Notification,
    StorySession,
    StoryTurn,
    SystemConfig,
    TurnUsageRecord,
    User,
    UserSession,
    Wallet,
    WalletHold,
    WalletLedger,
)
from app.modules.auth.deps import require_admin
from app.modules.billing.service import credit_or_debit, release_hold
from app.shared.errors import not_found
from app.shared.security import decrypt_secret, encrypt_provider_secret, encrypt_secret

router = APIRouter(prefix="/api/admin/v1", tags=["admin"])
public_app_router = APIRouter(prefix="/api/v1", tags=["app-release"])


class LlmProviderCreateReq(BaseModel):
    code: str = Field(min_length=2, max_length=64)
    name: str = Field(min_length=1, max_length=100)
    provider_type: str = Field(
        pattern="^(openai_compat|local_openai|gemini_native|anthropic_native|deepseek_native|qwen_native|xai_native|mock)$"
    )
    base_url: str
    api_key: str = ""
    max_concurrency: int = Field(default=20, ge=1, le=500)
    timeout_sec: int = Field(default=120, ge=5, le=600)
    is_enabled: bool = True


class LlmProviderUpdateReq(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=100)
    base_url: str | None = None
    api_key: str | None = None
    max_concurrency: int | None = Field(default=None, ge=1, le=500)
    timeout_sec: int | None = Field(default=None, ge=5, le=600)
    is_enabled: bool | None = None
    reason: str = Field(default="运营更新 LLM 通道配置", min_length=2, max_length=300)


class ImageProviderUpdateReq(BaseModel):
    endpoint: str | None = None
    api_token: str | None = None
    priority: int | None = Field(default=None, ge=1, le=1000)
    max_concurrency: int | None = Field(default=None, ge=1, le=16)
    timeout_sec: int | None = Field(default=None, ge=30, le=3600)
    is_enabled: bool | None = None
    health_status: str | None = Field(default=None, pattern="^(healthy|degraded|circuit_open)$")
    reason: str = Field(default="运营更新生图通道配置", min_length=2, max_length=300)


class LlmModelCreateReq(BaseModel):
    provider_id: uuid.UUID
    model_key: str = Field(min_length=2, max_length=100)
    upstream_model: str = Field(min_length=1, max_length=128)
    display_name: str = Field(min_length=1, max_length=100)
    purpose: str = Field(default="chat", pattern="^(chat|memory_extract|preflight|embedding)$")
    context_window: int = Field(default=65536, ge=2048)
    supports_reasoning: bool = False
    supports_prefix_cache: bool = True
    price_input_per_1k: Decimal = Decimal("0.1000")
    price_cached_input_per_1k: Decimal = Decimal("0.0250")
    price_output_per_1k: Decimal = Decimal("0.3000")
    is_pro_only: bool = False


class ImageProviderCreateReq(BaseModel):
    code: str = Field(min_length=2, max_length=64)
    protocol: str = Field(pattern="^(ai-stack-jobs-v1|comfy-workflow-png|openai-compatible-png|mock)$")
    endpoint: str
    api_token: str = ""
    priority: int = Field(default=10, ge=1, le=1000)
    max_concurrency: int = Field(default=1, ge=1, le=16)
    timeout_sec: int = Field(default=900, ge=30, le=3600)
    is_enabled: bool = True


class ImageWorkflowCreateReq(BaseModel):
    provider_id: uuid.UUID
    workflow_key: str = Field(min_length=2, max_length=64)
    upstream_model: str
    operation: str = Field(default="generate", pattern="^(generate|edit|img2img|identity)$")
    reference_count: int = Field(default=0, ge=0, le=3)
    size: str = Field(default="1024x1536", pattern="^(1024x1024|1536x1024|1024x1536)$")
    spec_json: dict[str, Any] = Field(default_factory=dict)


class LlmModelUpdateReq(BaseModel):
    display_name: str | None = None
    context_window: int | None = Field(default=None, ge=2048)
    price_input_per_1k: Decimal | None = None
    price_cached_input_per_1k: Decimal | None = None
    price_output_per_1k: Decimal | None = None
    is_pro_only: bool | None = None
    is_enabled: bool | None = None
    reason: str = Field(default="运营调整模型星尘倍率", min_length=2, max_length=300)


class CardReviewReq(BaseModel):
    visibility: str = Field(pattern="^(public|rejected|unlisted|draft)$")
    recommend_weight: int | None = None
    memory_policy: str | None = Field(
        default=None, pattern="^(native_card_first|hybrid_augment|xingmeng_native)$"
    )
    reason: str = Field(min_length=2, max_length=500)


class UserAdminPatchReq(BaseModel):
    status: str | None = Field(default=None, pattern="^(active|suspended)$")
    pro_tier: str | None = Field(default=None, pattern="^(free|pro|pro_max)$")
    reason: str = Field(min_length=2, max_length=500)


class BroadcastAnnouncementReq(BaseModel):
    title: str = Field(min_length=2, max_length=160)
    body_preview: str = Field(min_length=2, max_length=280)
    target_id: str = "system_announcement"


class WalletAdjustReq(BaseModel):
    delta_stardust: Decimal
    reason: str = Field(min_length=2, max_length=500)


async def _audit(
    db: AsyncSession,
    admin: User,
    *,
    action: str,
    target_type: str,
    target_id: str,
    reason: str,
    before: dict[str, Any] | None = None,
    after: dict[str, Any] | None = None,
) -> None:
    db.add(
        AdminAuditLog(
            admin_user_id=admin.id,
            action=action,
            target_type=target_type,
            target_id=target_id,
            before_json=before,
            after_json=after,
            reason=reason,
        )
    )


@router.get("/llm/providers")
async def list_llm_providers(
    _admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    provs = (await db.scalars(select(LlmProvider).order_by(LlmProvider.created_at))).all()
    models = (await db.scalars(select(LlmModel).order_by(LlmModel.sort_order))).all()
    return {
        "providers": [
            {
                "id": str(p.id),
                "code": p.code,
                "name": p.name,
                "provider_type": p.provider_type,
                "base_url": p.base_url,
                "max_concurrency": p.max_concurrency,
                "timeout_sec": p.timeout_sec,
                "is_enabled": p.is_enabled,
            }
            for p in provs
        ],
        "models": [
            {
                "id": str(m.id),
                "provider_id": str(m.provider_id),
                "model_key": m.model_key,
                "upstream_model": m.upstream_model,
                "display_name": m.display_name,
                "purpose": m.purpose,
                "context_window": m.context_window,
                "price_input_per_1k": float(m.price_input_per_1k),
                "price_cached_input_per_1k": float(m.price_cached_input_per_1k),
                "price_output_per_1k": float(m.price_output_per_1k),
                "is_enabled": m.is_enabled,
            }
            for m in models
        ],
    }


@router.get("/images/providers")
async def list_image_providers(
    _admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    provs = (await db.scalars(select(ImageProvider).order_by(ImageProvider.priority))).all()
    wfs = (await db.scalars(select(ImageWorkflow).order_by(ImageWorkflow.workflow_key))).all()
    return {
        "providers": [
            {
                "id": str(p.id),
                "code": p.code,
                "protocol": p.protocol,
                "endpoint": p.endpoint,
                "priority": p.priority,
                "max_concurrency": p.max_concurrency,
                "is_enabled": p.is_enabled,
                "health_status": p.health_status,
            }
            for p in provs
        ],
        "workflows": [
            {
                "id": str(w.id),
                "provider_id": str(w.provider_id),
                "workflow_key": w.workflow_key,
                "upstream_model": w.upstream_model,
                "operation": w.operation,
                "reference_count": w.reference_count,
                "size": w.size,
                "is_enabled": w.is_enabled,
            }
            for w in wfs
        ],
    }


@router.get("/cards")
async def admin_list_cards(
    q: str | None = Query(default=None),
    visibility: str | None = Query(default=None),
    card_mode: str | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    limit: int = Query(default=50, ge=1, le=200),
    _admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    stmt = select(Card)
    if q and q.strip():
        kw = f"%{q.strip()}%"
        stmt = stmt.where(Card.title.ilike(kw) | Card.slug.ilike(kw))
    if visibility and visibility != "all":
        stmt = stmt.where(Card.visibility == visibility)
    if card_mode and card_mode != "all":
        stmt = stmt.where(Card.card_mode == card_mode)
    total = int((await db.scalar(select(func.count()).select_from(stmt.subquery()))) or 0)
    rows = (
        await db.scalars(
            stmt.order_by(desc(Card.recommend_weight), desc(Card.created_at))
            .offset((page - 1) * limit)
            .limit(limit)
        )
    ).all()
    return {
        "total": total,
        "page": page,
        "limit": limit,
        "items": [
            {
                "id": str(c.id),
                "slug": c.slug,
                "title": c.title,
                "card_mode": c.card_mode,
                "card_genre": c.card_genre,
                "memory_policy": c.memory_policy,
                "visibility": c.visibility,
                "recommend_weight": c.recommend_weight,
                "stats_plays": c.stats_plays,
                "stats_likes": c.stats_likes,
                "has_opening_html": bool(c.opening_html),
            }
            for c in rows
        ]
    }


@router.get("/users")
async def admin_list_users(
    q: str | None = Query(default=None),
    status: str | None = Query(default=None),
    pro_tier: str | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    limit: int = Query(default=50, ge=1, le=200),
    _admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    stmt = select(User)
    if q and q.strip():
        kw = f"%{q.strip()}%"
        stmt = stmt.where(User.username.ilike(kw) | User.nickname.ilike(kw))
    if status and status != "all":
        stmt = stmt.where(User.status == status)
    if pro_tier and pro_tier != "all":
        stmt = stmt.where(User.pro_tier == pro_tier)
    total = int((await db.scalar(select(func.count()).select_from(stmt.subquery()))) or 0)
    users = (
        await db.scalars(stmt.order_by(desc(User.created_at)).offset((page - 1) * limit).limit(limit))
    ).all()
    wallets = {w.user_id: w for w in (await db.scalars(select(Wallet))).all()}
    return {
        "total": total,
        "page": page,
        "limit": limit,
        "items": [
            {
                "id": str(u.id),
                "username": u.username,
                "nickname": u.nickname,
                "role": u.role,
                "pro_tier": u.pro_tier,
                "status": u.status,
                "available_stardust": float(wallets[u.id].available_stardust) if u.id in wallets else 0.0,
                "frozen_stardust": float(wallets[u.id].frozen_stardust) if u.id in wallets else 0.0,
                "created_at": u.created_at.isoformat(),
            }
            for u in users
        ]
    }


@router.post("/llm/providers", status_code=201)
async def create_llm_provider(
    body: LlmProviderCreateReq,
    admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    prov = LlmProvider(
        code=body.code,
        name=body.name,
        provider_type=body.provider_type,
        base_url=body.base_url,
        api_key_encrypted=encrypt_provider_secret(body.api_key),
        max_concurrency=body.max_concurrency,
        timeout_sec=body.timeout_sec,
        is_enabled=body.is_enabled,
    )
    db.add(prov)
    await db.flush()
    await _audit(
        db,
        admin,
        action="llm_provider.create",
        target_type="llm_provider",
        target_id=str(prov.id),
        reason=f"新增 LLM 通道 {body.code} ({body.provider_type})",
        after={"code": body.code, "provider_type": body.provider_type, "base_url": body.base_url},
    )
    await db.commit()
    return {"id": str(prov.id), "code": prov.code, "provider_type": prov.provider_type}


@router.patch("/llm/providers/{provider_id}")
async def update_llm_provider(
    provider_id: uuid.UUID,
    body: LlmProviderUpdateReq,
    admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    prov = await db.get(LlmProvider, provider_id)
    if prov is None:
        raise not_found("LLM 通道不存在")
    before = {
        "code": prov.code,
        "base_url": prov.base_url,
        "is_enabled": prov.is_enabled,
        "max_concurrency": prov.max_concurrency,
    }
    if body.name is not None:
        prov.name = body.name
    if body.base_url is not None:
        prov.base_url = body.base_url.strip()
    if body.api_key is not None and body.api_key.strip():
        prov.api_key_encrypted = encrypt_provider_secret(body.api_key.strip())
    if body.max_concurrency is not None:
        prov.max_concurrency = body.max_concurrency
    if body.timeout_sec is not None:
        prov.timeout_sec = body.timeout_sec
    if body.is_enabled is not None:
        prov.is_enabled = body.is_enabled

    after = {
        "code": prov.code,
        "base_url": prov.base_url,
        "is_enabled": prov.is_enabled,
        "max_concurrency": prov.max_concurrency,
        "has_key": bool(prov.api_key_encrypted),
    }
    await _audit(
        db,
        admin,
        action="llm_provider.update",
        target_type="llm_provider",
        target_id=str(prov.id),
        reason=body.reason,
        before=before,
        after=after,
    )
    await db.commit()
    return {"id": str(prov.id), **after}


def _is_loopback_url(url: str) -> bool:
    u = url.lower()
    return any(
        p in u
        for p in (
            "://127.0.0.1",
            "://localhost",
            "://[::1]",
            "://100.",
            "://10.",
            "://192.168.",
            "://106.53.199.101",
        )
    )


@router.post("/llm/providers/{provider_id}/health-check")
async def health_check_llm_provider(
    provider_id: uuid.UUID,
    _admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    prov = await db.get(LlmProvider, provider_id)
    if prov is None:
        raise not_found("LLM 通道不存在")
    url = f"{prov.base_url.rstrip('/')}/models"
    key = decrypt_secret(prov.api_key_encrypted)
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    if key and prov.provider_type == "gemini_native":
        headers = {"x-goog-api-key": key}
    t0 = time.perf_counter()
    try:
        async with httpx.AsyncClient(timeout=5.0, trust_env=not _is_loopback_url(url)) as client:
            resp = await client.get(url, headers=headers)
        ms = int((time.perf_counter() - t0) * 1000)
        return {
            "ok": resp.status_code < 400,
            "status_code": resp.status_code,
            "latency_ms": ms,
            "detail": f"HTTP {resp.status_code} ({ms}ms)",
        }
    except Exception as exc:
        ms = int((time.perf_counter() - t0) * 1000)
        return {"ok": False, "status_code": 0, "latency_ms": ms, "detail": str(exc)[:180]}


@router.patch("/images/providers/{provider_id}")
async def update_image_provider(
    provider_id: uuid.UUID,
    body: ImageProviderUpdateReq,
    admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    prov = await db.get(ImageProvider, provider_id)
    if prov is None:
        raise not_found("生图通道不存在")
    before = {
        "code": prov.code,
        "endpoint": prov.endpoint,
        "priority": prov.priority,
        "is_enabled": prov.is_enabled,
        "health_status": prov.health_status,
    }
    if body.endpoint is not None:
        prov.endpoint = body.endpoint.strip()
    if body.api_token is not None and body.api_token.strip():
        prov.api_token_encrypted = encrypt_secret(body.api_token.strip())
    if body.priority is not None:
        prov.priority = body.priority
    if body.max_concurrency is not None:
        prov.max_concurrency = body.max_concurrency
    if body.timeout_sec is not None:
        prov.timeout_sec = body.timeout_sec
    if body.is_enabled is not None:
        prov.is_enabled = body.is_enabled
    if body.health_status is not None:
        prov.health_status = body.health_status

    after = {
        "code": prov.code,
        "endpoint": prov.endpoint,
        "priority": prov.priority,
        "is_enabled": prov.is_enabled,
        "health_status": prov.health_status,
    }
    await _audit(
        db,
        admin,
        action="image_provider.update",
        target_type="image_provider",
        target_id=str(prov.id),
        reason=body.reason,
        before=before,
        after=after,
    )
    await db.commit()
    return {"id": str(prov.id), **after}


@router.post("/images/providers/{provider_id}/health-check")
async def health_check_image_provider(
    provider_id: uuid.UUID,
    _admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    prov = await db.get(ImageProvider, provider_id)
    if prov is None:
        raise not_found("生图通道不存在")
    token = decrypt_secret(prov.api_token_encrypted)
    headers = {"X-API-Token": token} if (prov.protocol == "ai-stack-jobs-v1" and token) else {}
    t0 = time.perf_counter()
    try:
        async with httpx.AsyncClient(timeout=5.0, trust_env=not _is_loopback_url(prov.endpoint)) as client:
            resp = await client.get(prov.endpoint, headers=headers)
        ms = int((time.perf_counter() - t0) * 1000)
        ok = resp.status_code < 500
        prov.health_status = "healthy" if ok else "degraded"
        prov.last_health_at = utcnow()
        await db.commit()
        return {
            "ok": ok,
            "status_code": resp.status_code,
            "latency_ms": ms,
            "health_status": prov.health_status,
            "detail": f"HTTP {resp.status_code} ({ms}ms)",
        }
    except Exception as exc:
        ms = int((time.perf_counter() - t0) * 1000)
        prov.health_status = "degraded"
        prov.last_health_at = utcnow()
        await db.commit()
        return {
            "ok": False,
            "status_code": 0,
            "latency_ms": ms,
            "health_status": prov.health_status,
            "detail": str(exc)[:180],
        }


@router.post("/llm/models", status_code=201)
async def create_llm_model(
    body: LlmModelCreateReq,
    admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    model = LlmModel(**body.model_dump())
    db.add(model)
    await db.flush()
    await _audit(
        db,
        admin,
        action="llm_model.create",
        target_type="llm_model",
        target_id=str(model.id),
        reason=f"新增模型 {body.model_key}",
        after={"model_key": body.model_key, "upstream_model": body.upstream_model},
    )
    await db.commit()
    return {"id": str(model.id), "model_key": model.model_key}


@router.patch("/llm/models/{model_id}")
async def update_llm_model(
    model_id: uuid.UUID,
    body: LlmModelUpdateReq,
    admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    model = await db.get(LlmModel, model_id)
    if model is None:
        raise not_found("模型配置不存在")
    before = {
        "model_key": model.model_key,
        "price_input_per_1k": float(model.price_input_per_1k),
        "price_cached_input_per_1k": float(model.price_cached_input_per_1k),
        "price_output_per_1k": float(model.price_output_per_1k),
        "is_enabled": model.is_enabled,
    }
    for k, v in body.model_dump(exclude_unset=True, exclude={"reason"}).items():
        setattr(model, k, v)
    after = {
        "model_key": model.model_key,
        "price_input_per_1k": float(model.price_input_per_1k),
        "price_cached_input_per_1k": float(model.price_cached_input_per_1k),
        "price_output_per_1k": float(model.price_output_per_1k),
        "is_enabled": model.is_enabled,
    }
    await _audit(
        db,
        admin,
        action="llm_model.update",
        target_type="llm_model",
        target_id=str(model.id),
        reason=body.reason,
        before=before,
        after=after,
    )
    await db.commit()
    return {"id": str(model.id), **after}


@router.post("/images/providers", status_code=201)
async def create_image_provider(
    body: ImageProviderCreateReq,
    admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    prov = ImageProvider(
        code=body.code,
        protocol=body.protocol,
        endpoint=body.endpoint,
        api_token_encrypted=encrypt_secret(body.api_token),
        priority=body.priority,
        max_concurrency=body.max_concurrency,
        timeout_sec=body.timeout_sec,
        is_enabled=body.is_enabled,
    )
    db.add(prov)
    await db.flush()
    await _audit(
        db,
        admin,
        action="image_provider.create",
        target_type="image_provider",
        target_id=str(prov.id),
        reason=f"新增生图通道 {body.code} ({body.protocol})",
        after={"code": body.code, "protocol": body.protocol, "priority": body.priority},
    )
    await db.commit()
    return {"id": str(prov.id), "code": prov.code, "protocol": prov.protocol, "priority": prov.priority}


@router.post("/images/workflows", status_code=201)
async def create_image_workflow(
    body: ImageWorkflowCreateReq,
    admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    wf = ImageWorkflow(**body.model_dump())
    db.add(wf)
    await db.commit()
    return {"id": str(wf.id), "workflow_key": wf.workflow_key}


@router.post("/cards/{card_id}/review")
async def review_card(
    card_id: uuid.UUID,
    body: CardReviewReq,
    admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    card = await db.get(Card, card_id)
    if card is None:
        raise not_found("角色卡不存在")
    before = {
        "visibility": card.visibility,
        "recommend_weight": card.recommend_weight,
        "memory_policy": card.memory_policy,
    }
    card.visibility = body.visibility
    if body.recommend_weight is not None:
        card.recommend_weight = body.recommend_weight
    if body.memory_policy is not None:
        card.memory_policy = body.memory_policy
    await _audit(
        db,
        admin,
        action="card.review",
        target_type="card",
        target_id=str(card.id),
        reason=body.reason,
        before=before,
        after={
            "visibility": card.visibility,
            "recommend_weight": card.recommend_weight,
            "memory_policy": card.memory_policy,
        },
    )
    await db.commit()
    return {
        "id": str(card.id),
        "visibility": card.visibility,
        "recommend_weight": card.recommend_weight,
        "memory_policy": card.memory_policy,
    }


@router.patch("/users/{user_id}")
async def admin_patch_user(
    user_id: uuid.UUID,
    body: UserAdminPatchReq,
    admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Ban/unban user (revokes active refresh sessions) or grant/revoke Pro tier."""
    target = await db.get(User, user_id)
    if target is None:
        raise not_found("用户不存在")
    before = {"status": target.status, "pro_tier": target.pro_tier}
    if body.status is not None:
        target.status = body.status
        if body.status == "suspended":
            sessions = (
                await db.scalars(
                    select(UserSession).where(
                        UserSession.user_id == target.id, UserSession.revoked_at.is_(None)
                    )
                )
            ).all()
            now = utcnow()
            for s in sessions:
                s.revoked_at = now
    if body.pro_tier is not None:
        target.pro_tier = body.pro_tier
    after = {"status": target.status, "pro_tier": target.pro_tier}
    await _audit(
        db,
        admin,
        action="user.update",
        target_type="user",
        target_id=str(target.id),
        reason=body.reason,
        before=before,
        after=after,
    )
    await db.commit()
    return {"id": str(target.id), **after}


@router.post("/announcements/broadcast", status_code=201)
async def broadcast_announcement(
    body: BroadcastAnnouncementReq,
    admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Push a system announcement to all active Web & APP users' notification center."""
    users = (await db.scalars(select(User).where(User.status == "active"))).all()
    for u in users:
        db.add(
            Notification(
                recipient_id=u.id,
                category="creator_system",
                actor_id=admin.id,
                target_type="system",
                target_id=body.target_id,
                title=body.title,
                body_preview=body.body_preview,
            )
        )
    await _audit(
        db,
        admin,
        action="system.broadcast",
        target_type="system",
        target_id=body.target_id,
        reason=body.title,
        after={"recipients": len(users), "title": body.title},
    )
    await db.commit()
    return {"recipients": len(users), "title": body.title}


@router.get("/jobs/ops")
async def list_ops_queue(
    _admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Inspect open stardust holds & failed image jobs for one-click ops recovery."""
    holds = (
        await db.scalars(
            select(WalletHold).where(WalletHold.status == "held").order_by(desc(WalletHold.created_at)).limit(30)
        )
    ).all()
    failed_jobs = (
        await db.scalars(
            select(ImageJob).where(ImageJob.status == "failed").order_by(desc(ImageJob.created_at)).limit(30)
        )
    ).all()
    return {
        "open_holds": [
            {
                "id": str(h.id),
                "user_id": str(h.user_id),
                "amount": float(h.amount),
                "reason": h.reason,
                "created_at": h.created_at.isoformat(),
            }
            for h in holds
        ],
        "failed_image_jobs": [
            {
                "id": str(j.id),
                "job_kind": j.job_kind,
                "error_code": j.error_code,
                "error_message": j.error_message,
                "created_at": j.created_at.isoformat(),
            }
            for j in failed_jobs
        ],
    }


@router.post("/users/{user_id}/wallet-adjust")
async def adjust_user_wallet(
    user_id: uuid.UUID,
    body: WalletAdjustReq,
    admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    target = await db.get(User, user_id)
    if target is None:
        raise not_found("用户不存在")
    idem = f"admin_adjust:{user_id}:{uuid.uuid4().hex}"
    entry = await credit_or_debit(
        db,
        user_id=user_id,
        idempotency_key=idem,
        entry_type="admin_adjust",
        delta=body.delta_stardust,
        ref_type="admin_user",
        ref_id=str(admin.id),
        meta={"reason": body.reason},
        allow_negative=True,
    )
    await _audit(
        db,
        admin,
        action="wallet.adjust",
        target_type="user",
        target_id=str(user_id),
        reason=body.reason,
        after={"delta_stardust": float(body.delta_stardust), "balance_after": float(entry.balance_after)},
    )
    await db.commit()
    return {"ledger_id": str(entry.id), "balance_after": float(entry.balance_after)}


@router.post("/holds/{hold_id}/release")
async def admin_release_hold(
    hold_id: uuid.UUID,
    reason: str = Query(default="admin_manual_release"),
    admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    hold = await release_hold(db, hold_id=hold_id, reason=reason)
    await _audit(
        db,
        admin,
        action="wallet_hold.release",
        target_type="wallet_hold",
        target_id=str(hold.id),
        reason=reason,
    )
    await db.commit()
    return {"id": str(hold.id), "status": hold.status}


@router.get("/metrics/overview")
async def admin_metrics_overview(
    _admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    total_users = int((await db.scalar(select(func.count()).select_from(User))) or 0)
    total_cards = int((await db.scalar(select(func.count()).select_from(Card))) or 0)
    in_sum = int((await db.scalar(select(func.coalesce(func.sum(TurnUsageRecord.input_tokens), 0)))) or 0)
    cached_sum = int(
        (await db.scalar(select(func.coalesce(func.sum(TurnUsageRecord.cached_input_tokens), 0)))) or 0
    )
    failed_jobs = int(
        (
            await db.scalar(
                select(func.count()).select_from(ImageJob).where(ImageJob.status == "failed")
            )
        )
        or 0
    )
    open_holds = int(
        (
            await db.scalar(
                select(func.count()).select_from(WalletHold).where(WalletHold.status == "held")
            )
        )
        or 0
    )
    return {
        "total_users": total_users,
        "total_cards": total_cards,
        "total_input_tokens": in_sum,
        "total_cached_input_tokens": cached_sum,
        "prefix_cache_hit_ratio": round(cached_sum / in_sum, 4) if in_sum > 0 else 0.0,
        "failed_image_jobs": failed_jobs,
        "open_wallet_holds": open_holds,
    }


@router.get("/audit-logs")
async def list_audit_logs(
    action: str | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    limit: int = Query(default=50, ge=1, le=200),
    _admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    stmt = select(AdminAuditLog)
    if action and action != "all":
        stmt = stmt.where(AdminAuditLog.action.ilike(f"%{action}%"))
    total = int((await db.scalar(select(func.count()).select_from(stmt.subquery()))) or 0)
    rows = (
        await db.scalars(
            stmt.order_by(desc(AdminAuditLog.created_at)).offset((page - 1) * limit).limit(limit)
        )
    ).all()
    return {
        "total": total,
        "page": page,
        "limit": limit,
        "items": [
            {
                "id": str(a.id),
                "admin_user_id": str(a.admin_user_id),
                "action": a.action,
                "target_type": a.target_type,
                "target_id": a.target_id,
                "reason": a.reason,
                "before": a.before_json,
                "after": a.after_json,
                "created_at": a.created_at.isoformat(),
            }
            for a in rows
        ]
    }


# ============================================================
# APP Releases (Full / Gray Rollout) & Maintenance Switch
# ============================================================


class MaintenanceConfigReq(BaseModel):
    enabled: bool = False
    title: str = Field(default="系统例行维护中", max_length=120)
    message: str = Field(default="星梦正在升级核心算力与记忆引擎，请稍后重试。", max_length=500)
    eta: str = Field(default="", max_length=80)
    allow_admin_bypass: bool = True
    reason: str = Field(default="运营更新维护开关", min_length=2, max_length=300)


class AppReleaseCreateReq(BaseModel):
    platform: str = Field(pattern="^(android|ios|web)$")
    version_name: str = Field(min_length=1, max_length=32)
    version_code: int = Field(ge=1)
    min_supported_version_code: int = Field(default=1, ge=1)
    rollout_mode: str = Field(default="gray", pattern="^(full|gray|paused)$")
    gray_percent: int = Field(default=10, ge=0, le=100)
    gray_whitelist: list[str] = Field(default_factory=list)
    download_url: str = ""
    sha256: str = ""
    release_notes: str = ""
    is_force_update: bool = False
    status: str = Field(default="published", pattern="^(draft|published|rolled_back)$")


class AppReleaseUpdateReq(BaseModel):
    min_supported_version_code: int | None = Field(default=None, ge=1)
    rollout_mode: str | None = Field(default=None, pattern="^(full|gray|paused)$")
    gray_percent: int | None = Field(default=None, ge=0, le=100)
    gray_whitelist: list[str] | None = None
    download_url: str | None = None
    release_notes: str | None = None
    is_force_update: bool | None = None
    status: str | None = Field(default=None, pattern="^(draft|published|rolled_back)$")
    reason: str = Field(default="运营调整发版/灰度策略", min_length=2, max_length=300)


async def _get_maintenance_config(db: AsyncSession) -> dict[str, Any]:
    row = await db.get(SystemConfig, "maintenance_mode")
    if row is None:
        return {
            "enabled": False,
            "title": "系统例行维护中",
            "message": "星梦正在升级核心算力与记忆引擎，请稍后重试。",
            "eta": "",
            "allow_admin_bypass": True,
        }
    return dict(row.value_json or {})


@router.get("/system/maintenance")
async def get_maintenance(
    _admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    return await _get_maintenance_config(db)


@router.put("/system/maintenance")
async def set_maintenance(
    body: MaintenanceConfigReq,
    admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    before = await _get_maintenance_config(db)
    val = body.model_dump(exclude={"reason"})
    row = await db.get(SystemConfig, "maintenance_mode")
    if row is None:
        db.add(SystemConfig(config_key="maintenance_mode", value_json=val))
    else:
        row.value_json = val
    await _audit(
        db,
        admin,
        action="system.maintenance",
        target_type="system",
        target_id="maintenance_mode",
        reason=body.reason,
        before=before,
        after=val,
    )
    await db.commit()
    return val


@router.get("/app/releases")
async def list_app_releases(
    platform: str | None = Query(default=None),
    _admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    stmt = select(AppRelease)
    if platform and platform != "all":
        stmt = stmt.where(AppRelease.platform == platform)
    rows = (await db.scalars(stmt.order_by(desc(AppRelease.version_code), desc(AppRelease.created_at)))).all()
    return {
        "items": [
            {
                "id": str(r.id),
                "platform": r.platform,
                "version_name": r.version_name,
                "version_code": r.version_code,
                "min_supported_version_code": r.min_supported_version_code,
                "rollout_mode": r.rollout_mode,
                "gray_percent": r.gray_percent,
                "gray_whitelist": r.gray_whitelist,
                "download_url": r.download_url,
                "sha256": r.sha256,
                "release_notes": r.release_notes,
                "is_force_update": r.is_force_update,
                "status": r.status,
                "created_at": r.created_at.isoformat(),
            }
            for r in rows
        ]
    }


@router.post("/app/releases", status_code=201)
async def create_app_release(
    body: AppReleaseCreateReq,
    admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    rel = AppRelease(**body.model_dump())
    db.add(rel)
    await db.flush()
    await _audit(
        db,
        admin,
        action="app_release.create",
        target_type="app_release",
        target_id=str(rel.id),
        reason=f"发布 {body.platform} {body.version_name} ({body.rollout_mode})",
        after={
            "platform": body.platform,
            "version_name": body.version_name,
            "rollout_mode": body.rollout_mode,
            "gray_percent": body.gray_percent,
        },
    )
    await db.commit()
    return {"id": str(rel.id), "platform": rel.platform, "version_name": rel.version_name}


@router.patch("/app/releases/{release_id}")
async def update_app_release(
    release_id: uuid.UUID,
    body: AppReleaseUpdateReq,
    admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    rel = await db.get(AppRelease, release_id)
    if rel is None:
        raise not_found("发版记录不存在")
    before = {
        "rollout_mode": rel.rollout_mode,
        "gray_percent": rel.gray_percent,
        "status": rel.status,
        "is_force_update": rel.is_force_update,
    }
    for k, v in body.model_dump(exclude_unset=True, exclude={"reason"}).items():
        setattr(rel, k, v)
    after = {
        "platform": rel.platform,
        "version_name": rel.version_name,
        "rollout_mode": rel.rollout_mode,
        "gray_percent": rel.gray_percent,
        "status": rel.status,
        "is_force_update": rel.is_force_update,
    }
    await _audit(
        db,
        admin,
        action="app_release.update",
        target_type="app_release",
        target_id=str(rel.id),
        reason=body.reason,
        before=before,
        after=after,
    )
    await db.commit()
    return {"id": str(rel.id), **after}


@public_app_router.get("/app/check-update")
async def public_check_app_update(
    platform: str = Query(pattern="^(android|ios|web)$"),
    version_code: int = Query(ge=0),
    device_id: str = Query(default=""),
    username: str = Query(default=""),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Public client endpoint for Android/iOS/Web: checks maintenance mode + full/gray rollout."""
    maintenance = await _get_maintenance_config(db)
    releases = (
        await db.scalars(
            select(AppRelease)
            .where(AppRelease.platform == platform, AppRelease.status == "published")
            .order_by(desc(AppRelease.version_code))
        )
    ).all()

    matched: AppRelease | None = None
    for rel in releases:
        if rel.rollout_mode == "paused":
            continue
        if rel.rollout_mode == "full":
            matched = rel
            break
        if rel.rollout_mode == "gray":
            if username and username in (rel.gray_whitelist or []):
                matched = rel
                break
            seed = f"{platform}:{rel.version_code}:{device_id or username or 'anon'}"
            bucket = int(hashlib.sha256(seed.encode("utf-8")).hexdigest()[:8], 16) % 100
            if bucket < rel.gray_percent:
                matched = rel
                break

    if matched is None or matched.version_code <= version_code:
        return {
            "maintenance": maintenance,
            "has_update": False,
            "force_update": False,
        }

    force = bool(matched.is_force_update or version_code < matched.min_supported_version_code)
    return {
        "maintenance": maintenance,
        "has_update": True,
        "force_update": force,
        "rollout_mode": matched.rollout_mode,
        "latest_version_name": matched.version_name,
        "latest_version_code": matched.version_code,
        "download_url": matched.download_url,
        "sha256": matched.sha256,
        "release_notes": matched.release_notes,
    }


# ============================================================
# Analytics & Data Operations Panel
# ============================================================


@router.get("/analytics/summary")
async def get_analytics_summary(
    _admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Comprehensive business analytics + PostgreSQL data-ops health inspection."""
    total_users = int((await db.scalar(select(func.count()).select_from(User))) or 0)
    pro_users = int(
        (await db.scalar(select(func.count()).select_from(User).where(User.pro_tier != "free"))) or 0
    )
    total_sessions = int((await db.scalar(select(func.count()).select_from(StorySession))) or 0)
    total_turns = int((await db.scalar(select(func.count()).select_from(StoryTurn))) or 0)
    deleted_turns = int(
        (await db.scalar(select(func.count()).select_from(StoryTurn).where(StoryTurn.is_deleted.is_(True))))
        or 0
    )
    active_facts = int(
        (await db.scalar(select(func.count()).select_from(MemoryFact).where(MemoryFact.status == "active")))
        or 0
    )
    stale_facts = int(
        (await db.scalar(select(func.count()).select_from(MemoryFact).where(MemoryFact.status != "active")))
        or 0
    )
    open_threads = int(
        (
            await db.scalar(
                select(func.count())
                .select_from(MemoryThread)
                .where(MemoryThread.status.in_(["open", "hinted", "due"]))
            )
        )
        or 0
    )
    ledger_count = int((await db.scalar(select(func.count()).select_from(WalletLedger))) or 0)
    expired_sessions = int(
        (
            await db.scalar(
                select(func.count())
                .select_from(UserSession)
                .where((UserSession.revoked_at.is_not(None)) | (UserSession.expires_at < utcnow()))
            )
        )
        or 0
    )

    # Model usage breakdown
    model_rows = (
        await db.execute(
            select(
                TurnUsageRecord.model_key,
                func.count(TurnUsageRecord.id),
                func.coalesce(func.sum(TurnUsageRecord.input_tokens), 0),
                func.coalesce(func.sum(TurnUsageRecord.cached_input_tokens), 0),
                func.coalesce(func.sum(TurnUsageRecord.output_tokens), 0),
                func.coalesce(func.sum(TurnUsageRecord.stardust_cost), 0),
                func.coalesce(func.avg(TurnUsageRecord.latency_ms), 0),
            ).group_by(TurnUsageRecord.model_key)
        )
    ).all()

    by_model = [
        {
            "model_key": str(r[0]),
            "calls": int(r[1]),
            "input_tokens": int(r[2]),
            "cached_input_tokens": int(r[3]),
            "output_tokens": int(r[4]),
            "stardust_revenue": round(float(r[5]), 4),
            "avg_latency_ms": int(r[6]),
        }
        for r in model_rows
    ]

    # Top cards
    top_cards_rows = (
        await db.scalars(select(Card).order_by(desc(Card.stats_plays), desc(Card.stats_likes)).limit(8))
    ).all()
    top_cards = [
        {
            "id": str(c.id),
            "title": c.title,
            "card_mode": c.card_mode,
            "memory_policy": c.memory_policy,
            "plays": c.stats_plays,
            "likes": c.stats_likes,
        }
        for c in top_cards_rows
    ]

    total_stardust_rev = round(sum(m["stardust_revenue"] for m in by_model), 4)
    return {
        "kpis": {
            "total_users": total_users,
            "pro_users": pro_users,
            "total_sessions": total_sessions,
            "total_turns": total_turns,
            "total_stardust_revenue": total_stardust_rev,
        },
        "by_model": by_model,
        "top_cards": top_cards,
        "data_ops": {
            "table_rows": {
                "users": total_users,
                "story_sessions": total_sessions,
                "story_turns_total": total_turns,
                "story_turns_soft_deleted": deleted_turns,
                "memory_facts_active": active_facts,
                "memory_facts_retracted_or_superseded": stale_facts,
                "memory_threads_open": open_threads,
                "wallet_ledger_entries": ledger_count,
                "user_sessions_expired_or_revoked": expired_sessions,
            }
        },
    }


@router.post("/ops/cleanup-expired-sessions")
async def cleanup_expired_sessions(
    admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> dict[str, int]:
    """Data-ops maintenance: purge revoked or expired refresh sessions."""
    stmt = delete(UserSession).where(
        (UserSession.revoked_at.is_not(None)) | (UserSession.expires_at < utcnow())
    )
    res = await db.execute(stmt)
    purged = int(res.rowcount or 0)  # type: ignore[attr-defined]
    await _audit(
        db,
        admin,
        action="ops.cleanup_sessions",
        target_type="system",
        target_id="user_sessions",
        reason="数据运维清理过期/已吊销登录态",
        after={"purged_sessions": purged},
    )
    await db.commit()
    return {"purged_sessions": purged}
