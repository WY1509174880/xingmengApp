"""Commercial Ops, Taxonomies, Banners, Moderation, Billing Orders, User Detail & Trends Router."""
from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db.base import get_db, utcnow
from app.db.models import (
    AdminAuditLog,
    BillingPlan,
    Card,
    CardComment,
    CardMod,
    CardTaxonomy,
    CommunityPost,
    ContentReport,
    ImageJob,
    ImageWorkflow,
    LlmModel,
    LlmProvider,
    OpsBanner,
    PaymentOrder,
    SensitiveWord,
    StoryBook,
    StoryTurn,
    SystemConfig,
    TurnUsageRecord,
    User,
    UserSession,
    WalletHold,
    WalletLedger,
)
from app.modules.auth.deps import require_admin
from app.modules.billing.service import credit_or_debit
from app.modules.media.router import run_image_job
from app.shared.errors import AppError, forbidden, not_found

public_ops_router = APIRouter(prefix="/api/v1", tags=["public-ops"])
admin_ops_router = APIRouter(prefix="/api/admin/v1", tags=["admin-ops"])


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


def _require_super_admin(admin: User = Depends(require_admin)) -> User:
    if admin.role != "super_admin":
        raise forbidden("该高危操作仅限超级管理员 (super_admin) 执行")
    return admin


# ============================================================
# Public Discovery & Dynamic Config Endpoints (Web + Android/iOS)
# ============================================================


@public_ops_router.get("/models")
async def list_public_models(db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    """Return enabled chat models with pricing & Pro flags for Web/APP model pickers."""
    rows = (
        await db.execute(
            select(LlmModel, LlmProvider.name, LlmProvider.is_enabled)
            .join(LlmProvider, LlmProvider.id == LlmModel.provider_id)
            .where(LlmModel.is_enabled.is_(True), LlmModel.purpose == "chat")
            .order_by(
                LlmModel.is_pro_only,
                (LlmModel.model_key == get_settings().default_llm_model).desc(),
                LlmModel.price_output_per_1k,
                LlmModel.model_key,
            )
        )
    ).all()
    return {
        "items": [
            {
                "id": str(m.id),
                "model_key": m.model_key,
                "display_name": m.display_name,
                "provider_name": pname,
                "provider_enabled": bool(penabled),
                "context_window": m.context_window,
                "supports_prefix_cache": m.supports_prefix_cache,
                "supports_reasoning": m.supports_reasoning,
                "price_input_per_1k": float(m.price_input_per_1k),
                "price_cached_input_per_1k": float(m.price_cached_input_per_1k),
                "price_output_per_1k": float(m.price_output_per_1k),
                "is_pro_only": m.is_pro_only,
            }
            for m, pname, penabled in rows
        ]
    }


@public_ops_router.get("/ops/banners")
async def list_public_banners(
    platform: str = Query(default="web"),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    rows = (
        await db.scalars(
            select(OpsBanner)
            .where(OpsBanner.is_enabled.is_(True), OpsBanner.platform.in_(["all", platform]))
            .order_by(OpsBanner.sort_order, desc(OpsBanner.created_at))
        )
    ).all()
    return {
        "items": [
            {
                "id": str(b.id),
                "title": b.title,
                "subtitle": b.subtitle,
                "badge_text": b.badge_text,
                "image_url": b.image_url,
                "target_type": b.target_type,
                "target_value": b.target_value,
                "platform": b.platform,
            }
            for b in rows
        ]
    }


@public_ops_router.get("/taxonomies")
async def list_public_taxonomies(
    kind: str | None = Query(default=None),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    stmt = select(CardTaxonomy).where(CardTaxonomy.is_enabled.is_(True))
    if kind:
        stmt = stmt.where(CardTaxonomy.kind == kind)
    rows = (await db.scalars(stmt.order_by(CardTaxonomy.sort_order, CardTaxonomy.name))).all()
    return {
        "items": [
            {
                "id": str(t.id),
                "kind": t.kind,
                "name": t.name,
                "slug": t.slug,
                "is_featured": t.is_featured,
                "sort_order": t.sort_order,
            }
            for t in rows
        ]
    }


@public_ops_router.get("/ops/public-config")
async def get_public_economy_config(db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    settings = get_settings()
    row = await db.get(SystemConfig, "economy_settings")
    defaults = {
        "welcome_bonus_stardust": settings.welcome_bonus_stardust,
        "checkin_reward_stardust": 120,
        "freeze_cg_stardust_cost": settings.freeze_cg_stardust_cost,
        "studio_pack_stardust_cost": settings.studio_pack_stardust_cost,
        "creator_rebate_min_plays": 1,
        "pro_discount_rate": 0.8,
    }
    if row and isinstance(row.value_json, dict):
        defaults.update(row.value_json)
    return defaults


# ============================================================
# Admin: Taxonomies (Tags / Genres / Theater Moods) & Banners
# ============================================================


class TaxonomyCreateReq(BaseModel):
    kind: str = Field(pattern="^(genre|tag|theater_mood)$")
    name: str = Field(min_length=1, max_length=48)
    slug: str = ""
    sort_order: int = 0
    is_featured: bool = False
    is_enabled: bool = True


class TaxonomyPatchReq(BaseModel):
    name: str | None = None
    sort_order: int | None = None
    is_featured: bool | None = None
    is_enabled: bool | None = None


class BannerCreateReq(BaseModel):
    title: str = Field(min_length=1, max_length=120)
    subtitle: str = ""
    badge_text: str = ""
    image_url: str = ""
    target_type: str = Field(default="card", pattern="^(card|url|theater|studio)$")
    target_value: str = ""
    platform: str = Field(default="all", pattern="^(all|web|android|ios)$")
    sort_order: int = 0
    is_enabled: bool = True


class BannerPatchReq(BaseModel):
    title: str | None = None
    subtitle: str | None = None
    badge_text: str | None = None
    image_url: str | None = None
    target_type: str | None = None
    target_value: str | None = None
    platform: str | None = None
    sort_order: int | None = None
    is_enabled: bool | None = None


@admin_ops_router.get("/taxonomies")
async def admin_list_taxonomies(
    kind: str | None = Query(default=None),
    _admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    stmt = select(CardTaxonomy)
    if kind and kind != "all":
        stmt = stmt.where(CardTaxonomy.kind == kind)
    rows = (await db.scalars(stmt.order_by(CardTaxonomy.kind, CardTaxonomy.sort_order, CardTaxonomy.name))).all()
    return {
        "items": [
            {
                "id": str(t.id),
                "kind": t.kind,
                "name": t.name,
                "slug": t.slug,
                "sort_order": t.sort_order,
                "is_featured": t.is_featured,
                "is_enabled": t.is_enabled,
            }
            for t in rows
        ]
    }


@admin_ops_router.post("/taxonomies", status_code=201)
async def admin_create_taxonomy(
    body: TaxonomyCreateReq,
    admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    row = CardTaxonomy(**body.model_dump())
    db.add(row)
    await db.flush()
    await _audit(
        db,
        admin,
        action="taxonomy.create",
        target_type="taxonomy",
        target_id=str(row.id),
        reason=f"新增分类/标签 {body.kind}:{body.name}",
        after=body.model_dump(),
    )
    await db.commit()
    return {"id": str(row.id), "kind": row.kind, "name": row.name}


@admin_ops_router.patch("/taxonomies/{tax_id}")
async def admin_patch_taxonomy(
    tax_id: uuid.UUID,
    body: TaxonomyPatchReq,
    admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    row = await db.get(CardTaxonomy, tax_id)
    if row is None:
        raise not_found("标签/分类不存在")
    for k, v in body.model_dump(exclude_unset=True).items():
        setattr(row, k, v)
    await _audit(
        db,
        admin,
        action="taxonomy.update",
        target_type="taxonomy",
        target_id=str(row.id),
        reason=f"更新标签 {row.name}",
        after={"name": row.name, "is_enabled": row.is_enabled, "is_featured": row.is_featured},
    )
    await db.commit()
    return {"id": str(row.id), "name": row.name, "is_enabled": row.is_enabled}


@admin_ops_router.delete("/taxonomies/{tax_id}")
async def admin_delete_taxonomy(
    tax_id: uuid.UUID,
    admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> dict[str, bool]:
    row = await db.get(CardTaxonomy, tax_id)
    if row is None:
        raise not_found("标签/分类不存在")
    name = row.name
    await db.delete(row)
    await _audit(
        db, admin, action="taxonomy.delete", target_type="taxonomy", target_id=str(tax_id), reason=f"删除标签 {name}"
    )
    await db.commit()
    return {"deleted": True}


@admin_ops_router.get("/banners")
async def admin_list_banners(
    _admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    rows = (await db.scalars(select(OpsBanner).order_by(OpsBanner.sort_order, desc(OpsBanner.created_at)))).all()
    return {
        "items": [
            {
                "id": str(b.id),
                "title": b.title,
                "subtitle": b.subtitle,
                "badge_text": b.badge_text,
                "image_url": b.image_url,
                "target_type": b.target_type,
                "target_value": b.target_value,
                "platform": b.platform,
                "sort_order": b.sort_order,
                "is_enabled": b.is_enabled,
            }
            for b in rows
        ]
    }


@admin_ops_router.post("/banners", status_code=201)
async def admin_create_banner(
    body: BannerCreateReq,
    admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    row = OpsBanner(**body.model_dump())
    db.add(row)
    await db.flush()
    await _audit(
        db, admin, action="banner.create", target_type="banner", target_id=str(row.id), reason=f"新增运营位 {body.title}"
    )
    await db.commit()
    return {"id": str(row.id), "title": row.title}


@admin_ops_router.patch("/banners/{banner_id}")
async def admin_patch_banner(
    banner_id: uuid.UUID,
    body: BannerPatchReq,
    admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    row = await db.get(OpsBanner, banner_id)
    if row is None:
        raise not_found("Banner 不存在")
    for k, v in body.model_dump(exclude_unset=True).items():
        setattr(row, k, v)
    await _audit(
        db, admin, action="banner.update", target_type="banner", target_id=str(row.id), reason=f"更新运营位 {row.title}"
    )
    await db.commit()
    return {"id": str(row.id), "is_enabled": row.is_enabled}


@admin_ops_router.delete("/banners/{banner_id}")
async def admin_delete_banner(
    banner_id: uuid.UUID,
    admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> dict[str, bool]:
    row = await db.get(OpsBanner, banner_id)
    if row is None:
        raise not_found("Banner 不存在")
    await db.delete(row)
    await _audit(db, admin, action="banner.delete", target_type="banner", target_id=str(banner_id), reason="删除运营位")
    await db.commit()
    return {"deleted": True}


# ============================================================
# Admin: Moderation (Reports, Sensitive Words, Comments, MODs)
# ============================================================


class SensitiveWordReq(BaseModel):
    word: str = Field(min_length=1, max_length=80)
    level: str = Field(default="block", pattern="^(block|mask|review)$")
    category: str = Field(default="general", max_length=32)


class ReportHandleReq(BaseModel):
    status: str = Field(pattern="^(resolved|dismissed)$")
    resolution_note: str = Field(default="已核查处理", max_length=300)
    hide_target: bool = False


@admin_ops_router.get("/sensitive-words")
async def admin_list_sensitive_words(
    _admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    rows = (await db.scalars(select(SensitiveWord).order_by(desc(SensitiveWord.created_at)).limit(200))).all()
    return {
        "items": [
            {"id": str(w.id), "word": w.word, "level": w.level, "category": w.category, "is_enabled": w.is_enabled}
            for w in rows
        ]
    }


@admin_ops_router.post("/sensitive-words", status_code=201)
async def admin_add_sensitive_word(
    body: SensitiveWordReq,
    admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    row = SensitiveWord(**body.model_dump())
    db.add(row)
    await db.flush()
    await _audit(
        db, admin, action="sensitive_word.create", target_type="sensitive_word", target_id=str(row.id), reason=body.word
    )
    await db.commit()
    return {"id": str(row.id), "word": row.word, "level": row.level}


@admin_ops_router.delete("/sensitive-words/{word_id}")
async def admin_delete_sensitive_word(
    word_id: uuid.UUID,
    admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> dict[str, bool]:
    row = await db.get(SensitiveWord, word_id)
    if row is None:
        raise not_found("敏感词不存在")
    await db.delete(row)
    await _audit(
        db, admin, action="sensitive_word.delete", target_type="sensitive_word", target_id=str(word_id), reason="移除敏感词"
    )
    await db.commit()
    return {"deleted": True}


@admin_ops_router.get("/reports")
async def admin_list_reports(
    status: str | None = Query(default=None),
    _admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    stmt = select(ContentReport)
    if status and status != "all":
        stmt = stmt.where(ContentReport.status == status)
    rows = (await db.scalars(stmt.order_by(desc(ContentReport.created_at)).limit(100))).all()
    return {
        "items": [
            {
                "id": str(r.id),
                "reporter_id": str(r.reporter_id),
                "target_type": r.target_type,
                "target_id": r.target_id,
                "reason_code": r.reason_code,
                "detail": r.detail,
                "status": r.status,
                "resolution_note": r.resolution_note,
                "created_at": r.created_at.isoformat(),
            }
            for r in rows
        ]
    }


@admin_ops_router.patch("/reports/{report_id}")
async def admin_handle_report(
    report_id: uuid.UUID,
    body: ReportHandleReq,
    admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    rep = await db.get(ContentReport, report_id)
    if rep is None:
        raise not_found("举报工单不存在")
    rep.status = body.status
    rep.resolution_note = body.resolution_note
    rep.handled_by = admin.id

    if body.hide_target:
        try:
            tid = uuid.UUID(rep.target_id)
            if rep.target_type == "card":
                c = await db.get(Card, tid)
                if c:
                    c.visibility = "rejected"
            elif rep.target_type == "comment":
                cm = await db.get(CardComment, tid)
                if cm:
                    cm.status = "hidden"
            elif rep.target_type == "post":
                p = await db.get(CommunityPost, tid)
                if p:
                    p.status = "hidden"
            elif rep.target_type == "book":
                b = await db.get(StoryBook, tid)
                if b:
                    b.visibility = "private"
        except ValueError:
            pass

    await _audit(
        db,
        admin,
        action="report.handle",
        target_type=rep.target_type,
        target_id=rep.target_id,
        reason=body.resolution_note,
        after={"status": rep.status, "hide_target": body.hide_target},
    )
    await db.commit()
    return {"id": str(rep.id), "status": rep.status}


@admin_ops_router.get("/mods")
async def admin_list_mods(
    _admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    rows = (await db.scalars(select(CardMod).order_by(desc(CardMod.is_official), desc(CardMod.created_at)).limit(100))).all()
    return {
        "items": [
            {
                "id": str(m.id),
                "card_id": str(m.card_id) if m.card_id else None,
                "mod_type": m.mod_type,
                "name": m.name,
                "is_official": m.is_official,
                "is_default_enabled": m.is_default_enabled,
            }
            for m in rows
        ]
    }


@admin_ops_router.delete("/mods/{mod_id}")
async def admin_delete_mod(
    mod_id: uuid.UUID,
    admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> dict[str, bool]:
    m = await db.get(CardMod, mod_id)
    if m is None:
        raise not_found("MOD 不存在")
    await db.delete(m)
    await _audit(db, admin, action="mod.delete", target_type="mod", target_id=str(mod_id), reason=f"下架 MOD {m.name}")
    await db.commit()
    return {"deleted": True}


# ============================================================
# Admin: Billing Plans, Orders, Refunds & Economy Config
# ============================================================


class BillingPlanCreateReq(BaseModel):
    code: str = Field(min_length=2, max_length=64)
    name: str = Field(min_length=1, max_length=100)
    plan_kind: str = Field(default="stardust_pack", pattern="^(stardust_pack|pro_sub)$")
    price_cny: Decimal = Field(gt=0)
    stardust_amount: Decimal = Decimal("0.0000")
    pro_tier: str | None = None
    pro_days: int = 0
    iap_product_id: str = ""
    badge_text: str = ""
    sort_order: int = 0
    is_enabled: bool = True


class EconomyConfigReq(BaseModel):
    welcome_bonus_stardust: float = Field(default=200.0, ge=0)
    checkin_reward_stardust: float = Field(default=120.0, ge=0)
    freeze_cg_stardust_cost: float = Field(default=12.0, ge=0)
    studio_pack_stardust_cost: float = Field(default=48.0, ge=0)
    creator_rebate_min_plays: int = Field(default=1, ge=1)
    pro_discount_rate: float = Field(default=0.8, ge=0.1, le=1.0)
    reason: str = Field(default="运营调整经济参数", min_length=2, max_length=300)


@admin_ops_router.get("/billing/plans")
async def admin_list_plans(
    _admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    rows = (await db.scalars(select(BillingPlan).order_by(BillingPlan.sort_order))).all()
    return {
        "items": [
            {
                "id": str(p.id),
                "code": p.code,
                "name": p.name,
                "plan_kind": p.plan_kind,
                "price_cny": float(p.price_cny),
                "stardust_amount": float(p.stardust_amount),
                "pro_tier": p.pro_tier,
                "pro_days": p.pro_days,
                "iap_product_id": p.iap_product_id,
                "badge_text": p.badge_text,
                "is_enabled": p.is_enabled,
            }
            for p in rows
        ]
    }


@admin_ops_router.post("/billing/plans", status_code=201)
async def admin_create_plan(
    body: BillingPlanCreateReq,
    admin: User = Depends(_require_super_admin),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    p = BillingPlan(**body.model_dump())
    db.add(p)
    await db.flush()
    await _audit(db, admin, action="billing_plan.create", target_type="billing_plan", target_id=str(p.id), reason=p.name)
    await db.commit()
    return {"id": str(p.id), "code": p.code}


@admin_ops_router.get("/billing/orders")
async def admin_list_orders(
    status: str | None = Query(default=None),
    _admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    stmt = select(PaymentOrder)
    if status and status != "all":
        stmt = stmt.where(PaymentOrder.status == status)
    rows = (await db.scalars(stmt.order_by(desc(PaymentOrder.created_at)).limit(100))).all()
    return {
        "items": [
            {
                "id": str(o.id),
                "order_no": o.order_no,
                "user_id": str(o.user_id),
                "channel": o.channel,
                "amount_cny": float(o.amount_cny),
                "stardust_granted": float(o.stardust_granted),
                "pro_tier_granted": o.pro_tier_granted,
                "status": o.status,
                "created_at": o.created_at.isoformat(),
            }
            for o in rows
        ]
    }


@admin_ops_router.post("/billing/orders/{order_id}/refund")
async def admin_refund_order(
    order_id: uuid.UUID,
    reason: str = Query(default="运营人工退款回收星尘"),
    admin: User = Depends(_require_super_admin),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    o = await db.get(PaymentOrder, order_id)
    if o is None:
        raise not_found("订单不存在")
    if o.status != "paid":
        raise AppError("ORDER_NOT_REFUNDABLE", "仅已支付订单支持退款", 409)
    o.status = "refunded"
    o.refunded_at = utcnow()
    if o.stardust_granted > 0:
        await credit_or_debit(
            db,
            user_id=o.user_id,
            idempotency_key=f"order_refund:{o.order_no}",
            entry_type="refund_clawback",
            delta=-o.stardust_granted,
            ref_type="payment_order",
            ref_id=o.order_no,
            meta={"reason": reason},
            allow_negative=True,
        )
    if o.pro_days_granted > 0:
        buyer = await db.get(User, o.user_id)
        if buyer is not None and buyer.pro_expires_at is not None:
            new_exp = buyer.pro_expires_at - timedelta(days=o.pro_days_granted)
            if new_exp.tzinfo is None:
                new_exp = new_exp.replace(tzinfo=UTC)
            if new_exp <= utcnow():
                buyer.pro_tier = "free"
                buyer.pro_expires_at = None
            else:
                buyer.pro_expires_at = new_exp
    await _audit(
        db, admin, action="order.refund", target_type="payment_order", target_id=o.order_no, reason=reason
    )
    await db.commit()
    return {"order_no": o.order_no, "status": o.status}


@admin_ops_router.get("/system/economy-config")
async def admin_get_economy_config(
    _admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    return await get_public_economy_config(db)


@admin_ops_router.put("/system/economy-config")
async def admin_set_economy_config(
    body: EconomyConfigReq,
    admin: User = Depends(_require_super_admin),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    val = body.model_dump(exclude={"reason"})
    row = await db.get(SystemConfig, "economy_settings")
    if row is None:
        db.add(SystemConfig(config_key="economy_settings", value_json=val))
    else:
        row.value_json = val
    await _audit(
        db,
        admin,
        action="system.economy_config",
        target_type="system",
        target_id="economy_settings",
        reason=body.reason,
        after=val,
    )
    await db.commit()
    return val


# ============================================================
# Admin: Image Workflows Patch/Delete, Job Retry, User Detail & Trends
# ============================================================


class WorkflowPatchReq(BaseModel):
    size: str | None = None
    is_enabled: bool | None = None
    spec_json: dict[str, Any] | None = None


@admin_ops_router.patch("/images/workflows/{workflow_id}")
async def admin_patch_workflow(
    workflow_id: uuid.UUID,
    body: WorkflowPatchReq,
    admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    wf = await db.get(ImageWorkflow, workflow_id)
    if wf is None:
        raise not_found("生图工作流不存在")
    for k, v in body.model_dump(exclude_unset=True).items():
        setattr(wf, k, v)
    await _audit(
        db, admin, action="image_workflow.update", target_type="image_workflow", target_id=str(wf.id), reason=wf.workflow_key
    )
    await db.commit()
    return {"id": str(wf.id), "workflow_key": wf.workflow_key, "is_enabled": wf.is_enabled}


@admin_ops_router.post("/images/jobs/{job_id}/retry")
async def admin_retry_image_job(
    job_id: uuid.UUID,
    admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    job = await db.get(ImageJob, job_id)
    if job is None:
        raise not_found("生图任务不存在")
    job.status = "queued"
    job.error_code = None
    job.error_message = None
    await run_image_job(db, job)
    await _audit(
        db, admin, action="image_job.retry", target_type="image_job", target_id=str(job.id), reason="后台手动重跑失败生图任务"
    )
    await db.commit()
    return {"id": str(job.id), "status": job.status, "result_image_url": job.result_image_url}


@admin_ops_router.get("/users/{user_id}/detail")
async def admin_user_detail(
    user_id: uuid.UUID,
    _admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    u = await db.get(User, user_id)
    if u is None:
        raise not_found("用户不存在")
    ledger = (
        await db.scalars(
            select(WalletLedger).where(WalletLedger.user_id == u.id).order_by(desc(WalletLedger.created_at)).limit(20)
        )
    ).all()
    holds = (
        await db.scalars(
            select(WalletHold).where(WalletHold.user_id == u.id, WalletHold.status == "held").limit(10)
        )
    ).all()
    jobs = (
        await db.scalars(select(ImageJob).where(ImageJob.user_id == u.id).order_by(desc(ImageJob.created_at)).limit(10))
    ).all()
    sessions = (
        await db.scalars(
            select(UserSession).where(UserSession.user_id == u.id, UserSession.revoked_at.is_(None)).limit(10)
        )
    ).all()
    return {
        "user": {
            "id": str(u.id),
            "username": u.username,
            "nickname": u.nickname,
            "bio": u.bio,
            "role": u.role,
            "status": u.status,
            "pro_tier": u.pro_tier,
            "created_at": u.created_at.isoformat(),
        },
        "recent_ledger": [
            {
                "entry_type": e.entry_type,
                "delta": float(e.delta_stardust),
                "balance_after": float(e.balance_after),
                "created_at": e.created_at.isoformat(),
            }
            for e in ledger
        ],
        "open_holds": [{"id": str(h.id), "amount": float(h.amount), "reason": h.reason} for h in holds],
        "recent_image_jobs": [
            {"id": str(j.id), "kind": j.job_kind, "status": j.status, "error_code": j.error_code} for j in jobs
        ],
        "active_devices": [
            {"id": str(s.id), "device_type": s.device_type, "ip": s.ip_address, "created_at": s.created_at.isoformat()}
            for s in sessions
        ],
    }


@admin_ops_router.get("/analytics/timeseries")
async def admin_analytics_timeseries(
    days: int = Query(default=14, ge=1, le=90),
    _admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Daily business trends for users, story turns, and stardust revenue."""
    since = datetime.now(UTC) - timedelta(days=days)
    users_rows = (await db.scalars(select(User.created_at).where(User.created_at >= since))).all()
    turns_rows = (await db.scalars(select(StoryTurn.created_at).where(StoryTurn.created_at >= since))).all()
    usage_rows = (
        await db.execute(
            select(TurnUsageRecord.created_at, TurnUsageRecord.stardust_cost).where(TurnUsageRecord.created_at >= since)
        )
    ).all()

    buckets: dict[str, dict[str, Any]] = {}
    for i in range(days):
        d = (datetime.now(UTC) - timedelta(days=days - 1 - i)).strftime("%Y-%m-%d")
        buckets[d] = {"date": d, "new_users": 0, "turns": 0, "stardust_revenue": 0.0}

    for dt in users_rows:
        k = dt.strftime("%Y-%m-%d")
        if k in buckets:
            buckets[k]["new_users"] += 1
    for dt in turns_rows:
        k = dt.strftime("%Y-%m-%d")
        if k in buckets:
            buckets[k]["turns"] += 1
    for dt, cost in usage_rows:
        k = dt.strftime("%Y-%m-%d")
        if k in buckets:
            buckets[k]["stardust_revenue"] = round(buckets[k]["stardust_revenue"] + float(cost or 0), 4)

    return {"days": days, "series": list(buckets.values())}
