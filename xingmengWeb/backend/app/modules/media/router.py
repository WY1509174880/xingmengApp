from __future__ import annotations

import uuid
from decimal import Decimal
from typing import Any

import httpx
from fastapi import APIRouter, Depends, File, Query, Request, UploadFile
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db.base import get_db, utcnow
from app.db.models import (
    AiCardProject,
    Card,
    CardAsset,
    ImageJob,
    ImageProvider,
    ImageWorkflow,
    StorySession,
    StoryTurn,
    SystemConfig,
    User,
    WalletLedger,
)
from app.modules.ai.core_v2.protocol import require_write_access
from app.modules.auth.deps import get_current_user
from app.modules.billing.service import capture_hold, credit_or_debit, hold_stardust, release_hold
from app.modules.media.providers import dispatch_image_with_fallback
from app.shared.arq_pool import enqueue_arq_job
from app.shared.errors import AppError, forbidden, not_found
from app.shared.moderation import check_rate_limit, check_text_safety
from app.shared.storage import read_upload_bounded, save_image_bytes, sign_oss_get_url

router = APIRouter(prefix="/api/v1", tags=["media"])


@router.get("/media/oss/{object_key:path}")
async def redirect_oss_media(object_key: str) -> RedirectResponse:
    """Redirect private Aliyun OSS objects to a short-lived signed HTTPS URL (zero proxy bandwidth)."""
    clean = object_key.lstrip("/")
    prefix = get_settings().oss_prefix.strip("/")
    if not clean or ".." in clean or (prefix and not clean.startswith(prefix + "/")):
        raise AppError("VALIDATION_ERROR", "非法的对象存储路径", 400)
    signed = sign_oss_get_url(clean, expires_sec=3600)
    return RedirectResponse(url=signed, status_code=302, headers={"Cache-Control": "private, max-age=1800"})

STUDIO_12_SLOTS: list[tuple[str, str, str]] = [
    ("sprite", "neutral", "常态立绘"),
    ("sprite", "smile", "微笑立绘"),
    ("sprite", "surprise", "惊讶立绘"),
    ("sprite", "shy", "微红脸立绘"),
    ("sprite", "sad", "低落立绘"),
    ("sprite", "serious", "认真立绘"),
    ("background", "bg_day", "白昼主场景"),
    ("background", "bg_dusk", "黄昏主场景"),
    ("background", "bg_night", "夜雨主场景"),
    ("cg", "cg_meet", "初次重逢 CG"),
    ("cg", "cg_key", "关键转折 CG"),
    ("cg", "cg_finale", "终幕定格 CG"),
]


class FreezeCgReq(BaseModel):
    prompt_override: str | None = None
    idempotency_key: str | None = None
    execute_inline: bool = True  # Dev/test inline dispatch; production ARQ worker sets False


class StudioProjectReq(BaseModel):
    draft_json: dict[str, Any] = Field(default_factory=dict)
    pack_tier: str = Field(default="standard_12", pattern="^(standard_12|pro_12)$")


class StudioProjectPatchReq(BaseModel):
    current_step: int | None = Field(default=None, ge=1, le=5)
    draft_json: dict[str, Any] | None = None
    anchor_image_url: str | None = None
    target_card_id: uuid.UUID | None = None


class AssetToggleReq(BaseModel):
    is_enabled: bool


async def run_image_job(
    db: AsyncSession,
    job: ImageJob,
    http_client: httpx.AsyncClient | None = None,
) -> ImageJob:
    """Execute an ImageJob with Qwen-Image2 -> ComfyUI fallback and automatic hold capture/release."""
    providers = list(
        (
            await db.scalars(
                select(ImageProvider)
                .where(ImageProvider.is_enabled.is_(True))
                .order_by(ImageProvider.priority)
            )
        ).all()
    )
    if get_settings().app_env != "test":
        providers=[p for p in providers if p.protocol!="mock"]
    if not providers and get_settings().app_env != "test":
        job.status="failed"
        job.error_code="IMAGE_UNAVAILABLE"
        if job.hold_id:
            await release_hold(db,hold_id=job.hold_id,reason="image_unavailable")
        return
    if not providers:
        # Offline dev/test mock provider
        providers = [
            ImageProvider(
                id=uuid.uuid4(),
                code="mock-local",
                protocol="mock",
                endpoint="mock://image",
                priority=99,
                is_enabled=True,
                health_status="healthy",
            )
        ]

    workflows = list((await db.scalars(select(ImageWorkflow).where(ImageWorkflow.is_enabled.is_(True)))).all())
    wf_by_prov = {w.provider_id: w for w in workflows}

    job.status = "running"
    await db.flush()

    own_client = http_client is None
    client = http_client or httpx.AsyncClient()
    try:
        res = await dispatch_image_with_fallback(providers, wf_by_prov, job, client)
        job.status = "succeeded"
        job.result_image_url = res.image_url
        job.thumb_url = res.thumb_url
        job.upstream_job_id = res.upstream_job_id
        job.finished_at = utcnow()

        if job.hold_id is not None:
            await capture_hold(
                db,
                hold_id=job.hold_id,
                entry_type="cg_deduct" if job.job_kind == "stage_freeze_cg" else "studio_deduct",
                ref_type="image_job",
                ref_id=str(job.id),
                meta={"provider_code": res.provider_code},
            )

        # Attach CG directly to turn stage_state_json
        if job.job_kind == "stage_freeze_cg" and job.turn_id is not None:
            turn = await db.get(StoryTurn, job.turn_id)
            if turn is not None:
                st = dict(turn.stage_state_json or {})
                st["cg_url"] = res.image_url
                turn.stage_state_json = st
    except Exception as exc:
        job.status = "failed"
        job.error_code = exc.code if isinstance(exc, AppError) else "IMAGE_JOB_FAILED"
        job.error_message = str(exc)
        job.finished_at = utcnow()
        if job.hold_id is not None:
            await release_hold(db, hold_id=job.hold_id, reason=job.error_code or "IMAGE_JOB_FAILED")
    finally:
        if own_client:
            await client.aclose()

    await db.flush()
    return job


@router.post("/uploads/image", status_code=201)
async def upload_image(
    file: UploadFile = File(...),
    category: str = Query(default="misc", max_length=32),
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """Unified image upload endpoint (avatars, card covers, AI studio anchor art)."""
    await check_rate_limit(f"upload:{user.id}", max_hits=30, window_sec=60)
    raw = await read_upload_bounded(file)
    saved = save_image_bytes(raw, category=category)
    return saved


@router.get("/sessions/{session_id}/cg")
async def list_session_cg(session_id: uuid.UUID, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    sess = await db.get(StorySession,session_id)
    if not sess or sess.user_id!=user.id:
        raise not_found("找不到存档")
    rows=(await db.scalars(select(ImageJob).where(ImageJob.user_id==user.id,ImageJob.session_id==session_id).order_by(ImageJob.created_at.desc()))).all()
    return {"items":[{"id":j.id,"turn_id":j.turn_id,"status":j.status,"image_url":j.result_image_url,"error":j.error_code} for j in rows]}


@router.post("/sessions/{session_id}/turns/{turn_id}/freeze-cg", status_code=201)
async def freeze_turn_cg(
    request: Request,
    session_id: uuid.UUID,
    turn_id: uuid.UUID,
    body: FreezeCgReq,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Player-triggered '✦ 定格此幕 CG': pre-freeze stardust -> Qwen-Image2/ComfyUI -> auto refund on failure."""
    await check_rate_limit(f"freeze_cg:{user.id}", max_hits=10, window_sec=60)
    sess = await db.get(StorySession, session_id)
    if sess is None or sess.user_id != user.id:
        raise not_found("会话不存在")
    require_write_access(sess, request)
    turn = await db.get(StoryTurn, turn_id)
    if turn is None or turn.session_id != sess.id:
        raise not_found("回合不存在")

    cost = Decimal(str(get_settings().freeze_cg_stardust_cost))
    idem = body.idempotency_key or f"freeze_cg:{turn.id}:{uuid.uuid4().hex[:8]}"
    hold = await hold_stardust(
        db,
        user_id=user.id,
        idempotency_key=idem,
        amount=cost,
        reason="freeze_cg",
    )
    prompt = body.prompt_override or f"电影感互动剧场定格CG：{turn.narrative_text[:200]}"
    prompt = await check_text_safety(db, prompt, field_name="生图提示词")
    job = ImageJob(
        user_id=user.id,
        job_kind="stage_freeze_cg",
        session_id=sess.id,
        turn_id=turn.id,
        prompt_text=prompt,
        status="queued",
        hold_id=hold.id,
    )
    db.add(job)
    await db.flush()

    enqueued = False
    if body.execute_inline:
        await run_image_job(db, job)
    else:
        await db.commit()
        enqueued = await enqueue_arq_job("process_image_job_task", job_id=str(job.id))
        return {
            "job_id": str(job.id),
            "status": job.status,
            "result_image_url": job.result_image_url,
            "fallback_history": job.fallback_history_json,
            "hold_id": str(hold.id),
            "enqueued": enqueued,
        }

    await db.commit()
    return {
        "job_id": str(job.id),
        "status": job.status,
        "result_image_url": job.result_image_url,
        "fallback_history": job.fallback_history_json,
        "hold_id": str(hold.id),
    }


@router.get("/image-jobs/{job_id}")
async def get_image_job(
    job_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    job = await db.get(ImageJob, job_id)
    if job is None or (job.user_id != user.id and user.role not in {"operator", "super_admin"}):
        raise not_found("生图任务不存在")
    return {
        "id": str(job.id),
        "job_kind": job.job_kind,
        "status": job.status,
        "upstream_job_id": job.upstream_job_id,
        "result_image_url": job.result_image_url,
        "thumb_url": job.thumb_url,
        "error_code": job.error_code,
        "fallback_history": job.fallback_history_json,
    }


# ============================================================
# AI 5-Step Card Creation Studio (M3.1)
# ============================================================


@router.get("/ai-studio/options")
async def studio_options(user: User=Depends(get_current_user), db: AsyncSession=Depends(get_db)):
    config=await db.get(SystemConfig,"economy_settings")
    cost=((config.value_json if config else None) or {}).get("studio_pack_stardust_cost",get_settings().studio_pack_stardust_cost)
    available=await db.scalar(select(ImageProvider.id).where(ImageProvider.is_enabled.is_(True),ImageProvider.protocol!="mock").limit(1))
    return {"cost":float(cost),"enabled":available is not None,"cg_cost":get_settings().freeze_cg_stardust_cost}


@router.get("/ai-studio/projects/{project_id}")
async def studio_detail(project_id:uuid.UUID,user:User=Depends(get_current_user),db:AsyncSession=Depends(get_db)):
    proj=await db.get(AiCardProject,project_id)
    if not proj or proj.author_id!=user.id:
        raise not_found("项目不存在")
    jobs=(await db.scalars(select(ImageJob).where(ImageJob.project_id==proj.id,ImageJob.user_id==user.id))).all()
    return {"draft":proj.draft_json,"step":proj.current_step,"target":proj.target_card_id,
            "jobs":[{"slot":j.asset_slot,"status":j.status,"image_url":j.result_image_url} for j in jobs]}


@router.post("/ai-studio/projects", status_code=201)
async def create_studio_project(
    body: StudioProjectReq,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    proj = AiCardProject(
        author_id=user.id,
        current_step=1,
        draft_json=body.draft_json,
        pack_tier=body.pack_tier,
        rebate_status="tracking" if body.pack_tier == "pro_12" else "ineligible",
    )
    db.add(proj)
    await db.commit()
    return {"id": str(proj.id), "current_step": proj.current_step, "pack_tier": proj.pack_tier}


@router.patch("/ai-studio/projects/{project_id}")
async def update_studio_project(
    project_id: uuid.UUID,
    body: StudioProjectPatchReq,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    proj = await db.get(AiCardProject, project_id)
    if proj is None or proj.author_id != user.id:
        raise not_found("制卡项目不存在")
    if body.target_card_id is not None:
        card = await db.get(Card, body.target_card_id)
        if card is None or card.author_id != user.id:
            raise forbidden("只能绑定自己创作的角色卡")
    for k, v in body.model_dump(exclude_unset=True).items():
        setattr(proj, k, v)
    await db.commit()
    return {"id": str(proj.id), "current_step": proj.current_step}


@router.post("/ai-studio/projects/{project_id}/generate-pack", status_code=201)
async def generate_studio_12_pack(
    project_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Generate a pack once per project. Retry only slots that never succeeded."""
    await check_rate_limit(f"studio_pack:{user.id}", max_hits=5, window_sec=60)
    proj = await db.get(AiCardProject, project_id)
    if proj is None or proj.author_id != user.id:
        raise not_found("制卡项目不存在")
    proj=await db.scalar(select(AiCardProject).where(AiCardProject.id==project_id).with_for_update())
    if proj.target_card_id is not None:
        card = await db.get(Card, proj.target_card_id)
        if card is None or card.author_id != user.id:
            raise forbidden("目标角色卡不属于当前创作者")

    eco = await db.get(SystemConfig, "economy_settings")
    cost_val = ((eco.value_json if eco else None) or {}).get(
        "studio_pack_stardust_cost", get_settings().studio_pack_stardust_cost
    )
    cost = Decimal(str(cost_val))
    existing=(await db.scalars(select(ImageJob).where(ImageJob.project_id==proj.id))).all()
    done={j.asset_slot for j in existing if j.status=="succeeded"}
    if len(done)>=len(STUDIO_12_SLOTS):
        raise AppError("PACK_DONE","已完成，请刷新素材",409)
    hold = None if done else await hold_stardust(
        db,
        user_id=user.id,
        idempotency_key=f"studio_pack:{proj.id}:{len(existing)}",
        amount=cost,
        reason="studio_pack",
    )
    anchor_refs = [proj.anchor_image_url] if proj.anchor_image_url else []
    raw_prompt = str((proj.draft_json or {}).get("visual_prompt") or "精致二次元角色立绘")
    base_prompt = await check_text_safety(db, raw_prompt, field_name="制卡生图提示词")

    created_assets: list[dict[str, Any]] = []
    succeeded_count = 0
    for idx, (asset_type, slot_key, label) in enumerate(STUDIO_12_SLOTS):
        if slot_key in done:
            continue
        job = ImageJob(
            user_id=user.id,
            job_kind="studio_batch_asset",
            project_id=proj.id,
            asset_slot=slot_key,
            prompt_text=f"{base_prompt}，{label}",
            reference_urls=anchor_refs,
            status="queued",
        )
        db.add(job)
        await db.flush()
        await run_image_job(db, job)

        if job.result_image_url:
            succeeded_count += 1
        if proj.target_card_id and job.result_image_url:
            asset = CardAsset(
                card_id=proj.target_card_id,
                asset_type=asset_type,
                asset_key=slot_key,
                label=label,
                image_url=job.result_image_url,
                thumb_url=job.thumb_url,
                source_job_id=job.id,
                is_enabled=True,
                sort_order=idx,
            )
            db.add(asset)
        created_assets.append(
            {
                "slot": slot_key,
                "asset_type": asset_type,
                "label": label,
                "status": job.status,
                "image_url": job.result_image_url,
            }
        )

    if succeeded_count == 0:
        if hold:
            await release_hold(db, hold_id=hold.id, reason="studio_pack_all_failed")
        await db.commit()
        raise AppError("STUDIO_PACK_FAILED", "素材包生成全部失败，已全额退还星尘", 502)

    if hold:
        await capture_hold(
            db,
            hold_id=hold.id,
            entry_type="studio_deduct",
            ref_type="ai_card_project",
            ref_id=str(proj.id),
        )
    proj.current_step = 3
    await db.commit()
    return {"project_id": str(proj.id), "asset_count": len(created_assets), "assets": created_assets}


@router.post("/ai-studio/projects/{project_id}/claim-rebate")
async def claim_creator_rebate(
    project_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Creator 100% stardust popularity rebate once card reaches play milestone (strictly verified)."""
    proj = await db.get(AiCardProject, project_id)
    if proj is None or proj.author_id != user.id:
        raise not_found("制卡项目不存在")
    if proj.rebate_status == "rebated":
        return {"rebated": True, "already_claimed": True}
    if proj.rebate_status != "tracking":
        raise AppError("REBATE_INELIGIBLE", "当前制卡档位不符合热度返还资格", 400)
    if not proj.target_card_id:
        raise AppError("CARD_NOT_PUBLISHED", "请先发布角色卡后再申请返还", 400)

    card = await db.get(Card, proj.target_card_id)
    if card is None or card.author_id != user.id:
        raise forbidden("仅角色卡原创作者可申请返还")

    paid_ledger = await db.scalar(
        select(WalletLedger).where(
            WalletLedger.user_id == user.id,
            WalletLedger.entry_type == "studio_deduct",
            WalletLedger.ref_type == "ai_card_project",
            WalletLedger.ref_id == str(proj.id),
        )
    )
    if paid_ledger is None:
        raise AppError("STUDIO_NOT_PAID", "请先完成制卡素材包生成扣费后再申请返还", 400)

    eco = await db.get(SystemConfig, "economy_settings")
    min_plays = int(((eco.value_json if eco else None) or {}).get("creator_rebate_min_plays", 1))
    if card.stats_plays < min_plays:
        raise AppError("MILESTONE_NOT_MET", f"尚未达到热度返还门槛（需至少 {min_plays} 次游玩）", 400)

    # Global per-card deduplication so one card can never be rebated multiple times
    rebate_amt = abs(Decimal(paid_ledger.delta_stardust))
    await credit_or_debit(
        db,
        user_id=user.id,
        idempotency_key=f"creator_rebate_card:{card.id}",
        entry_type="creator_rebate",
        delta=rebate_amt,
        ref_type="ai_card_project",
        ref_id=str(proj.id),
        meta={"card_id": str(card.id)},
    )
    proj.rebate_status = "rebated"
    await db.commit()
    return {"rebated": True, "amount": float(rebate_amt)}


@router.patch("/cards/{card_id}/assets/{asset_id}")
async def toggle_card_asset(
    card_id: uuid.UUID,
    asset_id: uuid.UUID,
    body: AssetToggleReq,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    card = await db.get(Card, card_id)
    if card is None or card.author_id != user.id:
        raise forbidden("仅创作者可审核素材启用状态")
    asset = await db.get(CardAsset, asset_id)
    if asset is None or asset.card_id != card.id:
        raise not_found("素材不存在")
    asset.is_enabled = body.is_enabled
    await db.commit()
    return {"id": str(asset.id), "is_enabled": asset.is_enabled}
